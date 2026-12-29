from dataclasses import dataclass, field
from datetime import datetime

SHORT_DAYS, LONG_DAYS = 3, 7
WEEKDAYS = "월화수목금토일"


@dataclass
class Item:
    key: str
    title: str
    area: str
    badge: str
    tone: str  # colour of the badge; the badge text always says the same
    origin: str  # original name and IDs, shown only when the item is opened
    background: str = ""
    condition: str = ""  # what a job that was not launched yet waits for
    lines: list = field(default_factory=list)  # why it waits, or how far it is
    question: str = ""
    results: list = field(default_factory=list)
    untitled: bool = False
    ended_on: str = ""
    age_days: int = 0
    aliases: tuple = ()
    decision_hint: str = ""


@dataclass
class Page:
    read_at: str
    running: list
    waiting: list
    finished: list
    topics: list  # Topic, the ones that need the user first
    singles: list  # open decisions that nothing else waits for
    loose: list  # jobs that belong to no topic
    stories: list
    done: list  # Finished, the latest first
    errors: dict  # section -> what could not be read
    failed: set  # sections whose main source could not be read


@dataclass
class Node:
    """One step of a topic. `status` says what it waits for, or that its turn has not come (LATER)."""
    key: str
    title: str
    status: str
    line: str  # one short line under the title
    level: int
    after: list
    item: Item | None = None  # the job or decision behind it
    note: str = ""


@dataclass
class Topic:
    number: int  # its place in the file, so that its address stays when its state changes
    title: str
    nodes: list
    status: str = ""  # what the topic as a whole waits for
    counts: dict = field(default_factory=dict)  # status -> how many steps wait for it now


@dataclass
class Finished:
    """Finished work that shares one background."""
    title: str
    why: str
    items: list = field(default_factory=list)  # oldest first
    topic: Topic | None = None  # what the work goes on as


DONE, LATER = "done", "later"
# What a step whose turn has come waits for. The first one a topic has decides its group on the page.
WAITS = {"problem": "확인 필요", "decision": "내 결정에 막힘", "running": "진행 중", "data": "자료를 모으는 중",
         "turn": "정해진 시각에 자동 시작", "todo": "아직 시작 안 함"}


def make_topic(number, entry):
    """The adapter supplies the status and display text before dependencies are applied."""
    nodes = {}
    for step in entry["nodes"]:
        after = [nodes[key] for key in step["after"]]
        status, line = step["status"], step["line"]
        if status != DONE and any(node.status != DONE for node in after):
            line = "앞 단계 뒤에 내가 정함" if status == "decision" else ""
            status = LATER
        if status != DONE and step.get("when"):
            line = f"{line} · {step['when']}" if line else step["when"]
        nodes[step["id"]] = Node(step["id"], step["title"], status, line,
                                 max((node.level + 1 for node in after), default=0),
                                 [node.key for node in after], step["item"], step["note"])
    counts = {wait: sum(node.status == wait for node in nodes.values()) for wait in WAITS}
    counts = {wait: count for wait, count in counts.items() if count}
    return Topic(number, entry["title"], list(nodes.values()), next(iter(counts), DONE), counts)


def group_finished(finished, topics, entries, closed):
    """Every finished item once, under the background it is listed with, or that its job is a step of.
    One that nobody listed yet goes under its area, so that nothing is missing."""
    groups, owner = [], {}
    for entry in (*entries, *closed):
        group = Finished(entry["title"], entry.get("why", ""), topic=topics.get(id(entry)))
        groups.append(group)
        jobs = [step["job"] for step in entry.get("nodes", ()) if "job" in step]
        for name in (*entry.get("finished", ()), *jobs):
            owner.setdefault(name, group)
    others = {}
    for item in sorted(reversed(finished), key=lambda item: item.ended_on):  # `finished` has the latest first
        names = (item.key, *item.aliases)
        group = next((owner[name] for name in names if name in owner), None)
        if group is None:
            group = others.setdefault(item.area, Finished(f"그 밖의 일 · {item.area}", ""))
        group.items.append(item)
    groups = [group for group in (*groups, *others.values()) if group.items]
    return sorted(groups, key=lambda group: group.items[-1].ended_on, reverse=True)


def moment(text):
    when = datetime.fromisoformat(text)
    return f"{when.month}월 {when.day}일({WEEKDAYS[when.weekday()]}) {when:%H:%M}"


def day(text):
    when = datetime.fromisoformat(text)
    return f"{when.month}월 {when.day}일({WEEKDAYS[when.weekday()]})"
