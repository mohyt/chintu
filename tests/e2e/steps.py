"""What a scenario's steps mean. Each step is an object with exactly one of the names in STEPS (docs/21-end-to-end-tests.md)."""

import json
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from world import ROOT, Failed

SPEC = json.loads((ROOT / "contracts/openapi.json").read_text())
ENDED = ("succeeded", "failed", "cancelled", "interrupted")
MISSING = object()


def route_of(method, path):
    """The contract's path for a request, such as /api/v1/tasks/{task_id}, or None."""
    path = path.split("?", 1)[0]
    matches = [route for route, methods in SPEC["paths"].items() if method.lower() in methods
               and re.fullmatch(re.sub(r"\\\{[^}]+\\\}|\{[^}]+\}", "[^/]+", route), path)]
    return min(matches, key=lambda route: route.count("{"), default=None)


def keeps_contract(method, path, status, value):
    route = route_of(method, path)
    if route is None:
        if path.startswith("/api/"):
            raise Failed("%s %s is not in contracts/openapi.json" % (method, path))
        return
    answers = SPEC["paths"][route][method.lower()]["responses"]
    if str(status) not in answers:
        raise Failed("the contract has no %d for %s %s" % (status, method, route))
    schema = answers[str(status)].get("content", {}).get("application/json", {}).get("schema")
    if schema is None:
        return
    found = next(Draft202012Validator({**schema, "components": SPEC["components"]}, format_checker=FormatChecker()).iter_errors(value), None)
    if found is not None:
        raise Failed("the answer breaks the contract at %s: %s" % ("/".join(map(str, found.absolute_path)) or "the top", found.message[:300]))


def look(value, path):
    """`task.state`, `cards.0.title`, or `cards.*.title` for all of them; `.` is the whole answer."""
    parts = [p for p in str(path).split(".") if p]
    for n, part in enumerate(parts):
        if part == "*":
            if not isinstance(value, list):
                return MISSING
            return [look(item, ".".join(parts[n + 1:])) for item in value]
        if isinstance(value, list) and re.fullmatch(r"-?\d+", part):
            value = value[int(part)] if -len(value) <= int(part) < len(value) else MISSING
        else:
            value = value.get(part, MISSING) if isinstance(value, dict) else MISSING
        if value is MISSING:
            return MISSING
    return value


RULES = {
    "contains": lambda got, want: got is not MISSING and got is not None and want in got,
    "lacks": lambda got, want: got is not MISSING and (got is None or want not in got),
    "matches": lambda got, want: isinstance(got, str) and re.search(want, got) is not None,
    "length": lambda got, want: got is not MISSING and len(got) == want,
    "at_least": lambda got, want: got is not MISSING and got is not None and got >= want,
    "not": lambda got, want: got is not MISSING and got != want,
    "one_of": lambda got, want: got in want,
    "there": lambda got, want: (got is not MISSING) == want,
    "same_items": lambda got, want: isinstance(got, list) and sorted(map(str, got)) == sorted(map(str, want)),
}


def compare(value, wanted):
    for path, want in wanted.items():
        got = look(value, path)
        rules = want if isinstance(want, dict) and want and set(want) <= set(RULES) else None
        good = all(RULES[name](got, arg) for name, arg in rules.items()) if rules else got == want
        if not good:
            shown = "nothing" if got is MISSING else json.dumps(got, ensure_ascii=False)[:400]
            raise Failed("%s should be %s, but is %s" % (path, json.dumps(want, ensure_ascii=False)[:300], shown))


def keep(world, step, value):
    for name, path in (step.get("save") or {}).items():
        got = look(value, path)
        if got is MISSING:
            raise Failed("cannot save %s: the answer has no %s" % (name, path))
        world.values[name] = got


def call(world, step):
    method, _, path = step["call"].partition(" ")

    def once():
        status, headers, value = world.request(method, path, step.get("as", "phone"), step.get("body"), step.get("headers"), step.get("raw"))
        want = step.get("status", 200)
        if status not in (want if isinstance(want, list) else [want]):
            raise Failed("%s %s answered %d, not %s: %s" % (method, path, status, want, str(value)[:400]))
        keeps_contract(method, path, status, value)
        if "error" in step:
            compare(value, {"error.code": step["error"]})
        compare(headers, step.get("answer_headers") or {})
        return value

    if "until" not in step:
        value = once()
    else:
        deadline = time.monotonic() + step.get("within", 15)
        while True:
            value = once()
            try:
                compare(value, step["until"])
                break
            except Failed as error:
                if time.monotonic() > deadline:
                    raise Failed("after %s s, %s" % (step.get("within", 15), error)) from None
                time.sleep(.05)
    compare(value, step.get("check") or {})
    keep(world, step, value)


def ask(world, step):
    """Send an instruction as the phone does, and wait for how it ends (`ends`), or for a state (`until: running`)."""
    who = step.get("as", "phone")
    provider = "claude-agent" if "claude" in world.needs else "scripted"
    body = {"submission_key": str(uuid.uuid4()), "project_id": "work", "provider": provider, "instruction": step["ask"],
            "execution_profile": step.get("profile", "inspect"), **({"conversation_id": step["chat"]} if "chat" in step else {})}
    status, _, value = world.request("POST", "/api/v1/tasks", who, body)
    if status != 202:
        raise Failed("the task was not accepted: %d %s" % (status, str(value)[:400]))
    keeps_contract("POST", "/api/v1/tasks", status, value)
    task, wanted = value["task"], step.get("until", step.get("ends", "succeeded"))
    deadline = time.monotonic() + step.get("within", 100 if "claude" in world.needs else 15)
    while task["state"] != wanted:
        if task["state"] in ENDED or time.monotonic() > deadline:
            raise Failed("the task is %s, not %s: %s" % (task["state"], wanted, json.dumps(task.get("result"))[:400]))
        time.sleep(.05)
        status, _, task = world.request("GET", "/api/v1/tasks/" + task["task_id"], who)
        keeps_contract("GET", "/api/v1/tasks/" + value["task"]["task_id"], status, task)
    compare(task, step.get("check") or {})
    keep(world, step, task)


def at_once(world, step):
    """The same request many times at the same moment; `statuses` counts the answers."""
    request = step["at_once"]
    method, _, path = request["call"].partition(" ")
    times = request.get("times", 5)
    with ThreadPoolExecutor(times) as pool:
        answers = list(pool.map(lambda _: world.request(method, path, request.get("as", "phone"), request.get("body"))[0], range(times)))
    counted = {status: answers.count(status) for status in set(answers)}
    if counted != step["statuses"]:
        raise Failed("the answers were %s, not %s" % (counted, step["statuses"]))


def stream(world, step):
    found = world.events(step["stream"], step.get("as", "phone"), step["until_event"], step.get("within", 15))
    compare({"events": found}, step.get("check") or {})
    keep(world, step, {"events": found})


def pair(world, step):
    name = step["pair"]
    answer = world.pair(name, world.tokens[name] if step.get("again") else None)
    compare(answer, step.get("check") or {})
    keep(world, step, answer)


def file(world, step):
    path = Path(step["file"])
    if step.get("missing"):
        if path.exists():
            raise Failed("%s exists, and should not" % path.name)
        return
    if not path.exists():
        raise Failed("%s does not exist" % path)
    if "mode" in step and oct(path.stat().st_mode & 0o777)[2:] != step["mode"]:
        raise Failed("%s has mode %s, not %s" % (path.name, oct(path.stat().st_mode & 0o777)[2:], step["mode"]))
    if {"contains", "lacks", "matches"} & set(step):
        compare({"text": path.read_text()}, {"text": {k: step[k] for k in ("contains", "lacks", "matches") if k in step}})


def write(world, step):
    path = Path(step["write"]).resolve()
    if not path.is_relative_to(world.temp):
        raise Failed("a scenario writes only in its own home folder")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(step["text"])


def command(world, step):
    done = world.gateway(*map(str, step["command"]))
    if done.returncode != step.get("exit", 0):
        raise Failed("it ended with %d, not %d: %s" % (done.returncode, step.get("exit", 0), (done.stderr or done.stdout)[-400:]))
    compare({"output": done.stdout + done.stderr}, {"output": step["output"]} if "output" in step else {})
    if "save" in step:
        keep(world, step, json.loads(done.stdout) if done.stdout.lstrip().startswith("{") else {"text": done.stdout.strip()})


def gateway(world, step):
    action = step["gateway"]
    if action in ("stop", "restart"):
        world.stop()
    if action in ("crash", "crash and start"):
        world.stop(kill=True)
    if action in ("start", "restart", "crash and start"):
        world.start()
    if action == "start a second":
        world.start_second()


def engine(world, step):
    world.stop_engine() if step["engine"] == "stop" else world.start_engine()


# The step's own name, what runs it, and the other names it may have.
COMMON = {"check", "save"}
STEPS = {
    "call": (call, COMMON | {"as", "body", "raw", "headers", "status", "error", "until", "within", "answer_headers"}),
    "ask": (ask, COMMON | {"as", "profile", "chat", "ends", "until", "within"}),
    "at_once": (at_once, {"statuses"}),
    "stream": (stream, COMMON | {"as", "until_event", "within"}),
    "pair": (pair, COMMON | {"again"}),
    "file": (file, {"contains", "lacks", "matches", "missing", "mode"}),
    "write": (write, {"text"}),
    "command": (command, {"exit", "output", "save"}),
    "gateway": (gateway, set()),
    "engine": (engine, set()),
}
ACTIONS = {"gateway": ("stop", "start", "restart", "crash", "crash and start", "start a second"), "engine": ("stop", "start")}


def kind_of(step):
    found = [name for name in STEPS if name in step] if isinstance(step, dict) else []
    if len(found) != 1:
        raise ValueError("a step needs exactly one of: " + ", ".join(STEPS))
    unknown = set(step) - {found[0], "why"} - STEPS[found[0]][1]
    if unknown:
        raise ValueError("%s does not know %s" % (found[0], ", ".join(sorted(unknown))))
    if found[0] in ACTIONS and step[found[0]] not in ACTIONS[found[0]]:
        raise ValueError("%s can be: %s" % (found[0], ", ".join(ACTIONS[found[0]])))
    return found[0]


def run(world, step):
    STEPS[kind_of(step)][0](world, world.fill(step))
