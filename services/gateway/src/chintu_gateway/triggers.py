"""Rules that turn what Ataria found into cards (docs/15-board.md, "Triggers").

The owner writes the rules in ``config/labels.json``, beside the labels' own values. An item's words come from
mail, chats and documents other people wrote, so they are quoted on the card and never decide anything: only the
item's job, priority and the owner's words choose a rule. An agent may be ticked only for a label that writes a
draft from quoted text; every other card is the owner's own to-do.
"""

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("chintu.board")

MAX_RULES = 20
MAX_PER_DAY = 10          # new cards from one rule in one day, so a noisy source cannot flood the board
FILE_LIMIT = 64 * 1024
RULE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
LANE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
PRIORITIES = ("P0", "P1", "P2", "P3")
# label -> the field that takes the quoted text
LABELS = {"task": "details", "reply": "message", "bill": "details"}
AGENT_LABELS = {"reply"}
KEYS = {"id", "label", "lanes", "priorities", "words", "assign_to_agent"}


@dataclass(frozen=True)
class Rule:
    id: str
    label: str
    lanes: tuple
    priorities: tuple = PRIORITIES
    words: tuple = ()
    assign_to_agent: bool = False

    def matches(self, item):
        if item["group"] != "open" or item["done"] or item["kind"] != "item":
            return False
        if item["lane"] not in self.lanes or item["priority"] not in self.priorities:
            return False
        text = " ".join(str(item.get(k) or "") for k in ("title", "why", "next", "area")).casefold()
        return not self.words or any(re.search(r"(?<!\w)" + re.escape(w.casefold()) + r"(?!\w)", text) for w in self.words)


def parse(value):
    """The ``triggers`` list of labels.json. Raises ValueError on anything it does not know."""
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > MAX_RULES:
        raise ValueError("triggers must be a list of at most %d rules" % MAX_RULES)
    rules = []
    for entry in value:
        if not isinstance(entry, dict) or set(entry) - KEYS or not {"id", "label", "lanes"} <= set(entry):
            raise ValueError("a trigger needs id, label and lanes, and may have priorities, words and assign_to_agent")
        lists = {k: entry.get(k, default) for k, default in (("lanes", None), ("priorities", list(PRIORITIES)), ("words", []))}
        if (not isinstance(entry["id"], str) or not RULE_ID.fullmatch(entry["id"]) or entry["label"] not in LABELS
                or not all(isinstance(v, list) and len(v) <= 50 and all(isinstance(x, str) and 0 < len(x.strip()) <= 100 for x in v)
                           for v in lists.values())
                or not lists["lanes"] or not all(LANE.fullmatch(x) for x in lists["lanes"])
                or not lists["priorities"] or set(lists["priorities"]) - set(PRIORITIES)
                or type(entry.get("assign_to_agent", False)) is not bool):
            raise ValueError("a trigger has a value that is not allowed")
        if entry.get("assign_to_agent") and entry["label"] not in AGENT_LABELS:
            raise ValueError("a trigger may tick an agent only for: " + ", ".join(sorted(AGENT_LABELS)))
        rules.append(Rule(entry["id"], entry["label"], tuple(lists["lanes"]), tuple(lists["priorities"]),
                          tuple(w.strip() for w in lists["words"]), entry.get("assign_to_agent", False)))
    if len({r.id for r in rules}) != len(rules):
        raise ValueError("trigger ids must be different")
    return tuple(rules)


def read(path):
    """The owner's rules; a missing or broken file means none, and a broken one is logged."""
    try:
        if path is None or not Path(path).is_file():
            return ()
        if Path(path).stat().st_size > FILE_LIMIT:
            raise ValueError("labels.json exceeds 64 KiB")
        value = json.loads(Path(path).read_text())
        return parse(value.get("triggers") if isinstance(value, dict) else None)
    except (OSError, ValueError, TypeError) as error:
        log.warning("ignoring the owner's triggers: %s", "unreadable" if isinstance(error, OSError) else error)
        return ()


def card(rule, item):
    """(title, fields, due) of the card a rule makes from an Ataria item."""
    lines = [item["title"]] + ["%s: %s" % (name, item[key]) for name, key in (("Why", "why"), ("Next", "next")) if item.get(key)]
    lines += ["%s: %s" % (link.get("title") or "Link", link["url"]) for link in (item.get("links") or [])[:3]]
    title = " ".join((item.get("short_title") or item["title"]).split())
    return title[:300], {LABELS[rule.label]: "\n".join(lines)[:4000]}, item.get("due")
