"""Read the three project files and prepare display values for the shared page."""
import json
import os
import re
import stat
from collections import Counter
from datetime import date

from .core.model import LONG_DAYS, WAITS, Item, Page, group_finished, make_topic, moment

STATUS = "status.json"
ACTIVITY = "activity.json"
SESSIONS = "sessions.json"
JOB_STATES = {
    "running": ("running", "진행 중", "active"),
    "queued": ("turn", "차례 대기", "idle"),
    "scheduled": ("turn", "시작 예약", "idle"),
    "stopped": ("problem", "확인 필요", "critical"),
    "finished": ("done", "완료", "good"),
}
SECRET = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|\Z)"
    r"|[\w.%+-]+@[\w.-]+\.\w+"
    r"""|(?:proxy-)?authorization["']?\s*[:=]\s*[^\r\n]+"""
    r"|\b(?:bearer|basic)\s+\S{16,}"
    r"|(?:password|passwd|비밀번호|secret|token|api[-_ ]?key|access[-_ ]?key|private[-_ ]?key)"
    r"""["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|\S+)"""
    r"|\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|eyJ)[\w.-]+",
    re.I | re.S,
)


def clean(text):
    return " ".join(SECRET.sub("[가림]", text).split()).encode("utf-8", "replace").decode()


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]+", value) and clean(value) == value


class Record(dict):
    def __init__(self, pairs):
        super().__init__(pairs)
        self.duplicate = len(self) != len(pairs)


def read(folder, name, required, errors):
    try:
        if any(path.is_symlink() for path in (folder, *folder.parents)):
            raise OSError
        fd = os.open(folder / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError
            data = json.load(stream, object_pairs_hook=Record)
    except FileNotFoundError:
        if name == STATUS:
            errors.append(f"{name} 파일이 없습니다.")
        return {}
    except json.JSONDecodeError as error:
        errors.append(f"{name} {error.lineno}줄 {error.colno}열 JSON 문법 오류")
        return {}
    except (OSError, ValueError, RecursionError):
        errors.append(f"{name} 일반 UTF-8 파일을 읽을 수 없습니다. 링크는 허용하지 않습니다.")
        return {}
    if not isinstance(data, Record) or data.duplicate:
        errors.append(f"{name} 객체가 아니거나 키가 중복되었습니다.")
        return {}
    fields = required + (["stories"] if name == SESSIONS and "stories" in data else [])
    if data.keys() - set(fields):
        errors.append(f"{name} 알 수 없는 필드")
    for key in fields:
        if not isinstance(data.get(key), list):
            errors.append(f"{name} {key} 배열이 필요합니다.")
            data[key] = []
    return data


def validate(raw, fields, required, links=()):
    if not isinstance(raw, Record) or raw.duplicate:
        raise ValueError("객체가 아니거나 키가 중복되었습니다.")
    if raw.keys() - set(fields):
        raise ValueError("알 수 없는 필드")
    if "id" in fields and not identifier(raw.get("id")):
        raise ValueError("id는 영문자, 숫자, 밑줄, 하이픈으로 적어 주세요.")
    if "nodes" in fields and (not isinstance(raw.get("nodes"), list) or not raw["nodes"]):
        raise ValueError("nodes에 한 단계 이상 필요합니다.")
    result = dict(raw)
    for field in fields:
        if field in links:
            keys = raw.get(field, [])
            if not isinstance(keys, list) or not all(map(identifier, keys)) or len(keys) != len(set(keys)):
                raise ValueError(f"{field}에 서로 다른 ID의 배열이 필요합니다.")
            result[field] = keys
        elif field in raw and field not in ("id", "nodes"):
            if not isinstance(raw[field], str) or not raw[field].strip():
                raise ValueError(f"{field}에 글을 적어 주세요.")
            if field in ("title", "why", "note", "source", "result", "when", "none"):
                result[field] = clean(raw[field])
    for field in required:
        if field not in result:
            raise ValueError(f"{field}이 필요합니다.")
    return result


def check_state(step, today, job=False):
    choices = JOB_STATES if job else ("todo", "done") if step["kind"] == "decision" else ("todo", "doing", "done")
    if step["state"] not in choices:
        raise ValueError("state가 올바르지 않습니다.")
    if step["state"] == "scheduled" and not step.get("when"):
        raise ValueError("예약에는 when이 필요합니다.")
    if step["state"] in ("done", "finished"):
        ended = step.get("ended_on", "")
        try:
            day = date.fromisoformat(ended)
        except ValueError:
            raise ValueError("ended_on에 YYYY-MM-DD가 필요합니다.") from None
        if day.isoformat() != ended or day > today:
            raise ValueError("ended_on은 오늘까지의 YYYY-MM-DD여야 합니다.")
    elif "ended_on" in step or "result" in step:
        raise ValueError("ended_on과 result는 완료할 때만 적습니다.")


def step_data(raw, today, session=False):
    fields = "id title state ended_on result note when source after".split()
    fields += ["topic", "none", "before"] if session else ["kind"]
    step = validate(raw, fields, ["title"], ("after", "before"))
    step.setdefault("kind", "decision" if session else "work")
    if step["kind"] not in ("work", "data", "decision"):
        raise ValueError("kind가 올바르지 않습니다.")
    step.setdefault("state", "todo")
    check_state(step, today)
    return step


def insert(step, topics):
    if ("topic" in step) == ("none" in step):
        raise ValueError("topic 또는 none 중 하나가 필요합니다.")
    if "none" in step:
        if step["after"] or step["before"]:
            raise ValueError("단독 결정에는 after나 before를 쓸 수 없습니다.")
        return
    if not identifier(step["topic"]) or step["topic"] not in topics or not topics[step["topic"]]["nodes"]:
        raise ValueError("topic이 없습니다.")
    nodes = topics[step["topic"]]["nodes"]
    positions = {node["id"]: index for index, node in enumerate(nodes)}
    for field in ("before", "after"):
        if any(key not in positions for key in step[field]):
            raise ValueError(f"{field}에 없는 단계가 있습니다.")
    index = min((positions[key] for key in step["before"]), default=len(nodes))
    if any(positions[key] >= index for key in step["after"]):
        raise ValueError("after는 before보다 앞서야 합니다.")
    for key in step["before"]:
        nodes[positions[key]]["after"].append(step["id"])
    nodes.insert(index, step)


def display(step, job, today):
    title, kind = step["title"], step["kind"]
    note, source = step.get("note", ""), step.get("source", "")
    state = step["state"]
    when = step.get("when", "")
    outcome = step
    if job:
        status, line, tone = JOB_STATES[job["state"]]
        when = job.get("when", when)
        outcome = job
    elif state == "done":
        status, line, tone = "done", "완료", "good"
    elif kind == "decision":
        status, line, tone = "decision", "내가 정하면 이어짐", "decision"
    elif kind == "data":
        status, line, tone = "data", "자료 모으는 중" if state == "doing" else "자료 필요", "idle"
    elif state == "doing":
        status, line, tone = "running", "진행 중", "active"
    else:
        status, line, tone = "todo", "아직 시작 안 함", "idle"
    ended = outcome.get("ended_on", "")
    item = Item(step["id"], title, "기타", line, tone, source,
                background=note, lines=[when], ended_on=ended,
                age_days=(today - date.fromisoformat(ended)).days if ended else 0,
                results=[outcome["result"]] if "result" in outcome else [])
    if kind == "decision" and status != "done":
        item.question = title
        item.decision_hint = "결정한 뒤 등록 파일에서 state와 ended_on을 갱신하세요."
    return dict(id=item.key, title=title, status=status, line="끝남" if ended else line,
                after=step.get("after", []), note="", item=item, when=when)


def key_of(raw):
    return raw.get("id") if isinstance(raw, dict) and identifier(raw.get("id")) else ""


def build(project_dir, now):
    today = now.date()
    errors = {"running": [], "waiting": [], "finished": []}
    issues = errors["waiting"]
    status = read(project_dir, STATUS, ["topics"], issues)
    activity = read(project_dir, ACTIVITY, ["jobs"], errors["running"])
    sessions = read(project_dir, SESSIONS, ["decisions"], issues)
    entries = status.get("topics", [])
    decisions = sessions.get("decisions", [])
    jobs = activity.get("jobs", [])
    records = entries + decisions
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("nodes"), list):
            records.extend(entry["nodes"])
    counts = Counter(map(key_of, records))
    job_counts = Counter(map(key_of, jobs))
    topics, steps, live = {}, {}, {}
    singles, loose, stories = [], [], []
    running, waiting, finished = [], [], []

    def register(raw, name, index, ids, parse, section="waiting"):
        key = key_of(raw)
        try:
            if key and ids[key] > 1:
                raise ValueError("id 중복")
            return parse(raw)
        except ValueError as error:
            errors[section].append(f"{name} {key or index} · {error}")
            return None

    for index, raw in enumerate(entries, 1):
        entry = register(raw, STATUS, index, counts,
                         lambda value: validate(value, "id title why nodes".split(), ["title"]))
        if not entry:
            continue
        topics[entry["id"]] = entry
        nodes = entry["nodes"]
        entry["nodes"] = []
        seen = set()
        for number, value in enumerate(nodes, 1):
            step = register(value, STATUS, number, counts, lambda data: step_data(data, today))
            if not step:
                continue
            if any(key not in seen for key in step["after"]):
                issues.append(f"{STATUS} {step['id']} · after는 같은 주제의 앞 단계여야 합니다.")
                continue
            seen.add(step["id"])
            steps[step["id"]] = step
            entry["nodes"].append(step)

    for index, raw in enumerate(decisions, 1):
        step = register(raw, SESSIONS, index, counts, lambda data: step_data(data, today, session=True))
        if not step:
            continue
        try:
            insert(step, topics)
        except ValueError as error:
            issues.append(f"{SESSIONS} {step['id']} · {error}")
            step["none"] = "연결을 확인해 주세요."
        if "none" in step:
            step["note"] = " · ".join(filter(None, (step["none"], step.get("note"))))
            item = display(step, None, today)["item"]
            if item.ended_on:
                finished.append(item)
            else:
                singles.append(item)
                waiting.append(item)

    for index, raw in enumerate(sessions.get("stories", []), 1):
        story = register(raw, SESSIONS, index, counts,
                         lambda value: validate(value, ["title", "note", "source"], ["title"]))
        if story:
            stories.append(Item(f"story-{index}", story["title"], "", "", "", story.get("source", ""),
                                background=story.get("note", "")))

    def parse_job(raw):
        job = validate(raw, "id title state when ended_on result".split(), ["state"])
        check_state(job, today, job=True)
        key = job["id"]
        if key in steps:
            if steps[key]["kind"] != "work":
                raise ValueError("id는 작업 단계에만 연결할 수 있습니다.")
        elif counts[key]:
            raise ValueError("id가 유효한 작업 단계가 아닙니다.")
        elif "title" not in job:
            raise ValueError("미연결 작업에는 title이 필요합니다.")
        return job

    for index, raw in enumerate(jobs, 1):
        job = register(raw, ACTIVITY, index, job_counts, parse_job, "running")
        if job:
            live[job["id"]] = job

    def collect(node):
        item = node["item"]
        if item.ended_on:
            finished.append(item)
        elif node["status"] == "running":
            running.append(item)
        else:
            waiting.append(item)
        return item

    for key, job in live.items():
        if key not in steps:
            item = collect(display({"id": key, "title": job["title"], "kind": "work", "state": "todo"}, job, today))
            if not item.ended_on:
                loose.append(item)

    made = {}
    for number, entry in enumerate(topics.values(), 1):
        nodes = []
        for step in entry["nodes"]:
            key = step["id"]
            job = live.get(key)
            if key in steps and key in job_counts and job is None:
                job = {"state": "stopped"}
            nodes.append(display(step, job, today))
        if not nodes:
            continue
        entry["nodes"] = nodes
        entry["finished"] = []
        for node in nodes:
            item = collect(node)
            if item.ended_on:
                entry["finished"].append(item.key)
        topic = make_topic(number, entry)
        if topic.status != "done":
            made[id(entry)] = topic
    finished = sorted((item for item in finished if item.age_days < LONG_DAYS), key=lambda item: item.age_days)
    done = group_finished(finished, made, topics.values(), [])
    ordered = sorted(made.values(), key=lambda topic: list(WAITS).index(topic.status))
    return Page(moment(now.isoformat()), running, waiting, finished, ordered, singles, loose, stories,
                done, errors, {"running"} if errors["running"] else set())
