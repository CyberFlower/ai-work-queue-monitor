from html import escape
from pathlib import Path

from .model import LONG_DAYS, SHORT_DAYS, WAITS, day

TEMPLATE = (Path(__file__).parent / "status_page.html").read_text(encoding="utf-8")


def tag(name, text, css=""):
    return f'<{name} class="{css}">{escape(text)}</{name}>' if text else ""


ICONS = {"done": "✓", "decision": "?", "data": "↓", "turn": "◷", "running": "▶", "todo": "!", "problem": "×", "later": "", "ask": "?", "next": "→"}
CHIPS = {"decision": "결정", "data": "자료", "turn": "예약", "running": "진행", "todo": "할 일", "problem": "확인"}


def older(item):
    return " older" if item.age_days >= SHORT_DAYS else ""


def icon(status):
    return f'<i class="icon {status}" aria-hidden="true">{ICONS[status]}</i>'


def render_errors(errors):
    return "".join(tag("p", error, "error") for error in errors)


def render_row(topic):
    """One topic in one line: its name, how far it is, and what it waits for."""
    track = "".join(f'<i class="{node.status}"></i>' for node in sorted(topic.nodes, key=lambda node: node.level))
    chips = "".join(tag("span", f"{CHIPS[status]} {count}", f"chip {status}") for status, count in topic.counts.items())
    return (f'<a class="row" href="#topic-{topic.number}">{tag("strong", topic.title)}<span class="chips">{chips}</span>'
            f'<span class="track" aria-hidden="true">{track}</span></a>')


def render_info(key, title, texts, origin=""):
    return (f'<div class="info" data-info="{escape(key)}" hidden>{tag("h3", title)}'
            f'{"".join(tag("p", text) for text in texts)}{tag("p", origin, "origin")}</div>')


def how_to_decide(item):
    return item.decision_hint if item.question else ""


def flow_levels(topic):
    """Rows of (key, keys above it, node). A line that skips a row gets a slot of its own there (node is None),
    so that it does not run behind a step it has nothing to do with."""
    nodes = {node.key: node for node in topic.nodes}
    rows = [[] for _ in range(max(node.level for node in topic.nodes) + 1)]
    for node in topic.nodes:
        above = []
        for parent in node.after:
            key = parent
            for level in range(nodes[parent].level + 1, node.level):
                slot = f"{parent}>{level}"
                if all(slot != other for other, _, _ in rows[level]):
                    rows[level].append((slot, [key], None))
                key = slot
            above.append(key)
        rows[node.level].append((node.key, above, node))
    for upper, row in zip(rows, rows[1:]):
        place = {key: number for number, (key, _, _) in enumerate(upper)}
        row.sort(key=lambda cell: (sum(place[key] for key in cell[1]) / len(cell[1]), cell[2] is not None))
    return rows


def render_done_row(number, group):
    """A background in one line: how much of it finished, and what it waits for now."""
    chips = f'<span class="chip done short">완료 {sum(item.age_days < SHORT_DAYS for item in group.items)}</span>' \
            f'<span class="chip done long">완료 {len(group.items)}</span>'
    if group.topic:
        chips += "".join(tag("span", f"{CHIPS[status]} {count}", f"chip {status}") for status, count in group.topic.counts.items())
    track = "".join(f'<i class="done{older(item)}"></i>' for item in group.items)
    if group.topic:
        track += "".join(f'<i class="{node.status}"></i>' for node in group.topic.nodes if node.status != "done")
    return (f'<a class="row{older(group.items[-1])}" href="#done-{number}">{tag("strong", group.title)}'
            f'<span class="chips">{chips}</span><span class="track" aria-hidden="true">{track}</span></a>')


def render_done(number, group):
    """The finished work of one background in order of time, ending in what it goes on as."""
    name = lambda place: f"done-{number}-{place}"
    steps = "".join(
        f'<div class="level{older(item)}"><button type="button" class="node wide done" '
        f'data-node="{name(place)}" data-after="{name(place - 1) if place else ""}">{icon("done")}'
        f'{tag("strong", item.title)}{tag("small", day(item.ended_on) + (" · 일부 단계 실패" if item.tone == "critical" else ""))}</button></div>'
        for place, item in enumerate(group.items))
    if topic := group.topic:
        waits = " · ".join(f"{WAITS[status]} {count}" for status, count in topic.counts.items())
        status = next(iter(topic.counts), "done")
        current = f"지금: {waits or '끝남'}"
        steps += (f'<div class="level"><a class="node wide {status}" href="#topic-{topic.number}" data-node="{name("now")}" '
                  f'data-after="{name(len(group.items) - 1)}">{icon(status)}{tag("strong", current)}'
                  f'<small>흐름 보기 ›</small></a></div>')
    infos = "".join(render_info(name(place), item.title, [" ".join(item.results), f"배경: {item.background}" if item.background else ""],
                                item.origin) for place, item in enumerate(group.items))
    return (f'<section class="topic" data-view="done-{number}" hidden><a class="back" href="#done">‹ 목록</a>'
            f'{tag("h2", group.title)}{tag("p", group.why, "because")}<div class="dag"><svg aria-hidden="true"></svg>{steps}</div>'
            f'<div class="sheet" hidden><button type="button" class="close" aria-label="닫기">×</button>{infos}</div></section>')


def render_topic(topic):
    number, done = topic.number, {node.key for node in topic.nodes if node.status == "done"}

    def cell(key, above, node):
        links = (f'data-node="{escape(f"{number}-{key}")}" '
                 f'data-after="{escape(" ".join(f"{number}-{parent}" for parent in above))}"')
        if node is None:
            return f'<span class="via{" done" if key.split(">")[0] in done else ""}" {links}></span>'
        asks_later = node.status == "later" and node.item and node.item.question
        return (f'<button type="button" class="node {node.status}" {links}>{icon("ask" if asks_later else node.status)}'
                f'{tag("strong", node.title)}{tag("small", node.line)}</button>')

    name = lambda node: f"{number}-{node.key}"
    flow = "".join(f'<div class="level">{"".join(cell(*entry) for entry in row)}</div>' for row in flow_levels(topic))
    infos = "".join(render_info(
        name(node), node.item.title if node.item else node.title,
        [node.note, *([node.item.background, " ".join(node.item.results), how_to_decide(node.item)] if node.item else [])],
        node.item.origin if node.item else "") for node in topic.nodes)
    waits = " · ".join(f"{WAITS[status]} {count}" for status, count in topic.counts.items()) or "끝남"
    return (f'<section class="topic" data-view="topic-{number}" hidden><a class="back" href="#flow">‹ 목록</a>'
            f'{tag("h2", topic.title)}{tag("p", waits, f"state {topic.status}")}'
            f'<div class="dag"><svg aria-hidden="true"></svg>{flow}</div>'
            f'<div class="sheet" hidden><button type="button" class="close" aria-label="닫기">×</button>{infos}</div></section>')


def render_entry(item, side, texts):
    """A closed line that opens to its background."""
    if item.untitled:
        side, texts = "제목 없음", [item.question, *texts]
    return (f'<details class="entry" data-key="{escape(item.key)}">'
            f'<summary>{tag("strong", item.title)}{tag("span", side, "side")}</summary>'
            f'{"".join(tag("p", text) for text in texts)}{tag("p", item.origin, "origin")}</details>')


def render(page):
    groups = "".join(
        f'<h2 class="group">{icon(status)}{label}<b>{len(found)}</b></h2>'
        + "".join(map(render_row, found))
        for status, label in WAITS.items()
        if (found := [topic for topic in page.topics if topic.status == status]))
    loose = "".join(render_entry(item, item.badge, [item.background, *item.lines, item.condition]) for item in page.loose)
    stories = "".join(render_entry(item, "", [item.background]) for item in page.stories)
    running = [item.title for item in page.running]
    now = "지금 도는 작업을 확인하지 못함" if "running" in page.failed else f"지금: {', '.join(running)}" if running else "지금 도는 작업 없음"
    singles = "".join(render_entry(item, "", [item.background, how_to_decide(item)]) for item in page.singles)
    finished = [item for group in page.done for item in group.items]
    recent = sum(item.age_days < SHORT_DAYS for item in finished)
    numbered = list(enumerate(page.done, 1))
    done_rows = "".join(
        f'<div class="{"older" if all(older(group.items[-1]) for _, group in found) else ""}"><h2 class="group">{icon(mark)}{label}</h2>'
        + "".join(render_done_row(*entry) for entry in found) + "</div>"
        for mark, label, found in (("next", "이어지는 일", [entry for entry in numbered if entry[1].topic]),
                                   ("done", "마무리된 일", [entry for entry in numbered if not entry[1].topic])) if found)
    story_heading = f'<h2 class="group">세션에서 남은 이야기<b>{len(page.stories)}</b></h2>' if stories else ""
    loose_heading = f'<h2 class="group">흐름에 넣지 않은 일<b>{len(page.loose)}</b></h2>' if loose else ""
    body = f"""<p class="now">{tag("span", now)}<time>{escape(page.read_at)}</time></p>
<p class="offline error" hidden>새로 읽지 못했습니다. 위 시각의 내용입니다.</p>
<nav><a href="#flow">흐름 <b>{len(page.topics)}</b></a><a href="#single">단독 결정 <b>{len(page.singles)}</b></a>\
<a href="#done">완료 <b><span class="short">{recent}</span><span class="long">{len(finished)}</span></b></a></nav>
<div class="panes" data-pane="flow"><section class="pane">{render_errors(page.errors["running"] + page.errors["waiting"])}{groups}\
{story_heading}{stories}\
{loose_heading}{loose}</section>
<div class="topics">{"".join(map(render_topic, page.topics))}</div></div>
<div class="panes" data-pane="single" hidden><section class="pane"><p class="note">정하지 않아도 멈추는 일이 없습니다. 시간 날 때 정하면 됩니다.</p>{singles}</section></div>
<div class="panes" data-pane="done" hidden><section class="pane"><div class="period"><button type="button" data-week="0" aria-pressed="true">{SHORT_DAYS}일</button>\
<button type="button" data-week="1" aria-pressed="false">{LONG_DAYS}일</button></div>{render_errors(page.errors["finished"])}{done_rows}</section>
<div class="topics">{"".join(render_done(*entry) for entry in numbered)}</div></div>"""
    return TEMPLATE.replace("<!--content-->", body)
