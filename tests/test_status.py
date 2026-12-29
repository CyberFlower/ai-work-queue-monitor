import http.client
import io
import json
import socket
import tempfile
import unittest
from contextlib import closing, redirect_stderr
from datetime import datetime
from pathlib import Path

from ai_work_queue_monitor.__main__ import allowed, allowed_host
from ai_work_queue_monitor.core.http import Server
from ai_work_queue_monitor.core.model import Finished, Item, group_finished
from ai_work_queue_monitor.core.render import render
from ai_work_queue_monitor.sources import build

NOW = datetime(2025, 5, 8, 10, 30)


class StatusTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.entries = [
            {"id": "tour", "title": "전시 안내", "nodes": [
                {"id": "map", "title": "지도", "state": "doing"},
                {"id": "print", "title": "인쇄", "after": ["map"]},
            ]},
            {"id": "club", "title": "모임", "nodes": [{"id": "book", "title": "책 고르기"}]},
        ]
        self.write("status", topics=self.entries)
        self.choice = {"id": "size", "title": "판형", "topic": "tour", "after": ["map"], "before": ["print"]}

    def write(self, name, **data):
        (self.root / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")

    def page(self):
        return build(self.root, NOW)

    def flow(self):
        topic = next(topic for topic in self.page().topics if topic.title == "전시 안내")
        return {node.key: node for node in topic.nodes}

    def test_manual(self):
        page = self.page()
        self.assertFalse(any(page.errors.values()))
        self.assertEqual(self.flow()["print"].status, "later")
        self.assertEqual(page.running[0].title, "지도")
        self.entries[0]["nodes"][0].update(state="done", ended_on="2025-05-07")
        self.write("status", topics=self.entries)
        self.assertEqual(self.flow()["print"].status, "todo")
        self.assertEqual(self.page().done[0].topic.title, "전시 안내")

    def test_execution_and_session(self):
        self.entries[0]["nodes"][0].update(state="done", ended_on="2025-05-07")
        self.write("status", topics=self.entries)
        self.write("activity", jobs=[dict(id="map", state="running", title="다른 제목")])
        self.write("sessions", decisions=[self.choice, dict(id="name", title="이름", none="독립")],
                   stories=[dict(title="이야기")])
        flow = self.flow()
        self.assertEqual(list(flow), ["map", "size", "print"])
        self.assertEqual(flow["print"].after, ["map", "size"])
        self.assertEqual(flow["map"].title, "지도")
        self.assertEqual(flow["size"].status, "later")
        self.assertIn("icon ask", render(self.page()))
        self.assertEqual(self.page().singles[0].title, "이름")
        self.assertEqual(self.page().stories[0].title, "이야기")
        self.write("activity", jobs=[dict(id="map", state="finished", ended_on="2025-05-08")])
        self.assertEqual(self.flow()["size"].status, "decision")
        self.assertEqual(self.flow()["print"].status, "later")
        self.choice.update(state="done", ended_on="2025-05-08", result="작은 종이")
        self.write("sessions", decisions=[self.choice])
        self.assertEqual(self.flow()["print"].status, "todo")
        self.assertEqual(len(self.page().done[0].items), 2)
        self.entries[0]["nodes"][1].update(state="done", ended_on="2025-05-08")
        self.write("status", topics=self.entries)
        self.assertIsNone(self.page().done[0].topic)
        self.assertEqual(len(self.page().topics), 1)

    def test_multiple_predecessors(self):
        self.entries[0]["nodes"].insert(1, {"id": "ink", "title": "잉크", "kind": "data"})
        self.choice["after"].append("ink")
        self.write("status", topics=self.entries)
        self.write("sessions", decisions=[self.choice])
        self.write("activity", jobs=[dict(id="map", state="finished", ended_on="2025-05-08")])
        self.assertEqual(self.flow()["size"].status, "later")
        self.assertEqual(self.flow()["print"].level, 2)
        self.assertIn('class="via done"', render(self.page()))

    def test_job_keeps_inserted_dependency(self):
        self.write("sessions", decisions=[self.choice])
        self.write("activity", jobs=[dict(id="print", state="queued")])
        self.assertEqual(self.flow()["print"].after, ["map", "size"])
        self.assertEqual(self.flow()["print"].status, "later")

    def test_job_states_and_dates(self):
        for state, expected in [("queued", "turn"), ("scheduled", "turn"), ("stopped", "problem")]:
            with self.subTest(state=state):
                self.write("activity", jobs=[dict(id="map", state=state, when="내일")])
                self.assertEqual(self.flow()["map"].status, expected)
        self.write("activity", jobs=[dict(id="extra", title="새 일", state="running"),
                                    dict(id="old", title="지난 일", state="finished", ended_on="2025-05-01"),
                                    dict(id="week", title="지난주", state="finished", ended_on="2025-05-05")])
        page = self.page()
        self.assertEqual(page.loose[0].key, "extra")
        self.assertEqual([item.key for item in page.finished], ["week"])
        self.assertIn("row older", render(page))

    def test_bad_nodes_and_dependents(self):
        for invalid in [dict(id="bad key"), dict(kind="wrong"), dict(state="wrong"), dict(title=" "),
                        dict(state="done"), dict(state="done", ended_on="2025-02-29"),
                        dict(state="done", ended_on="2025-05-09"), dict(after=["print"]),
                        dict(after=["map"]), dict(after=["missing"]), dict(id="book"), dict(title=[])]:
            with self.subTest(invalid=invalid):
                self.entries[0]["nodes"][0] = {"id": "map", "title": "지도", **invalid}
                self.write("status", topics=self.entries)
                page = self.page()
                self.assertTrue(page.errors["waiting"])
                self.assertNotIn("전시 안내", [topic.title for topic in page.topics])
        self.write("status", topics=[dict(id="empty", title="빈 주제", nodes=[]), self.entries[1]])
        self.assertIn("nodes", self.page().errors["waiting"][0])

    def test_broken_decision_stays_visible(self):
        for invalid in [dict(topic="missing"), dict(after=["print"]), dict(before=["missing"]),
                        dict(before=["map"]), dict(topic="club"), dict(none="독립")]:
            with self.subTest(invalid=invalid):
                self.write("sessions", decisions=[{**self.choice, **invalid}])
                page = self.page()
                self.assertTrue(page.errors["waiting"])
                self.assertEqual(page.singles[0].key, "size")
                self.assertEqual(self.flow()["print"].after, ["map"])

    def test_bad_job_does_not_restore_manual_state(self):
        self.write("sessions", decisions=[self.choice])
        for jobs in [[dict(id="map", state="scheduled")], [dict(id="map", state="running")] * 2,
                     [dict(id="map", state="finished")], [dict(id="map", state=[])]]:
            self.write("activity", jobs=jobs)
            self.assertTrue(self.page().errors["running"])
            self.assertFalse(self.page().running)
            flow = self.flow()
            self.assertEqual(flow["map"].status, "problem")
            self.assertEqual(flow["map"].line, "확인 필요")
            self.assertEqual(flow["size"].status, "later")
            self.assertEqual(flow["print"].status, "later")
            self.assertFalse(self.page().singles)

    def test_bad_final_job_keeps_topic_open(self):
        self.entries[0]["nodes"][0].update(state="done", ended_on="2025-05-07")
        self.write("status", topics=self.entries)
        self.write("activity", jobs=[dict(id="print", state="finished")])
        page = self.page()
        self.assertEqual(page.done[0].topic.status, "problem")
        self.assertEqual(self.flow()["print"].status, "problem")
        self.assertNotIn("마무리된 일", render(page))

    def test_file_errors(self):
        path = self.root / "sessions.json"
        for text in ['{\n"decisions":', '{"decisions":[],"decisions":[]}', '{"decisions":{}}',
                     '{"decisions":[{"id":"x","id":"y","title":"질문"}]}']:
            path.write_text(text, encoding="utf-8")
            self.assertIn("sessions.json", self.page().errors["waiting"][0])
            self.assertEqual(len(self.page().topics), 2)
        path.unlink()
        path.symlink_to(self.root / "status.json")
        self.assertIn("링크", self.page().errors["waiting"][0])
        (self.root / "status.json").unlink()
        self.assertIn("status.json", self.page().errors["waiting"][0])

    def test_mask_and_escape(self):
        samples = ["guest" + chr(64) + "example.invalid", "Authorization: Bearer hidden",
                   "token=hidden", "password: hidden", "-----BEGIN PRIVATE KEY-----\nhidden\n"
                   "-----END PRIVATE KEY-----", "api_key='hidden'"]
        self.write("sessions", decisions=[dict(id="answer", title="<script> &", none="독립",
                                                 note="\n".join(samples))])
        html = render(self.page())
        self.assertIn("&lt;script&gt; &amp;", html)
        self.assertNotIn("hidden\n", html)
        self.assertNotIn("example.invalid", html)
        self.assertNotIn("Bearer", html)
        self.assertNotIn("PRIVATE KEY", html)
        self.assertNotIn("password:", html)
        self.assertEqual(html.count("[가림]"), len(samples))

    def test_mask_auth_schemes_only_with_long_values(self):
        for scheme in ("basic", "Bearer"):
            title = f"{scheme} 문법 익히기"
            self.write("sessions", decisions=[dict(id="answer", title=title, none="독립",
                                                  note=f"{scheme} 1234567890123456\nAuthorization: {scheme} short")])
            item = self.page().singles[0]
            self.assertEqual(item.title, title)
            self.assertEqual(item.background, "독립 · [가림] [가림]")

    def test_alias_and_identity(self):
        entry = {"title": "개관", "finished": ["opening"]}
        item = Item("event", "준비", "", "완료", "good", "", aliases=("opening",))
        topic = self.page().topics[0]
        group = group_finished([item], {id(entry): topic}, [entry], [])[0]
        self.assertIsInstance(group, Finished)
        self.assertIs(group.topic, topic)
        self.assertEqual(group.items, [item])

    def test_http(self):
        def request(method="GET", path="/", host="localhost"):
            with socket.create_connection(server.server_address, timeout=3) as client:
                client.sendall(f"{method} {path} HTTP/1.0\r\nHost: {host}\r\n\r\n".encode())
                server.handle_request()
                response = http.client.HTTPResponse(client, method=method)
                response.begin()
                return response, response.read()

        with Server(("127.0.0.1", 0), self.root, build, lambda: NOW, allowed, allowed_host) as server:
            response, body = request()
            self.assertEqual(response.status, 200)
            self.assertIn("지도", body.decode())
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(response.headers["Content-Security-Policy"].count("sha256-"), 2)
            self.assertEqual(request("HEAD")[1], b"")
            self.assertEqual(request("POST")[0].status, 501)
            self.assertEqual(request(path="/status.json")[0].status, 404)
            for host in ("localhost:0", "localhost:65536", "127.0.0.1:abc", "example.invalid",
                         "localhost\r\nHost: localhost", "example.invalid\r\nX-Forwarded-Host: localhost"):
                self.assertEqual(request(host=host)[0].status, 403)
            self.entries[0]["title"] = "새 제목"
            self.write("status", topics=self.entries)
            self.assertIn("새 제목", request(host="127.0.0.1:8000")[1].decode())
            self.assertFalse(allowed_host("localhost", "203.0.113.1"))

    def test_http_page_failure_logs_only_error_type(self):
        def fail(folder, now):
            raise ValueError("private details")

        log = io.StringIO()
        with redirect_stderr(log), Server(("127.0.0.1", 0), self.root, fail, lambda: NOW, allowed, allowed_host) as server:
            with closing(http.client.HTTPConnection(*server.server_address, timeout=3)) as client:
                client.request("GET", "/?private-address")
                server.handle_request()
                response = client.getresponse()
                self.assertEqual(response.status, 500)
                response.read()
        self.assertEqual(log.getvalue(), "ValueError\n")


if __name__ == "__main__":
    unittest.main()
