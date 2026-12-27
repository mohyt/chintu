"""Short commands that need no model: "scroll down", "next tab", "open Calculator", "press Next page".

They take the same way as the agent's steps, through the same rules, and only as far as the rules allow without a question.
Everything else, also a phrase that only starts like one of these, goes to the agent as before.
"""

import json
import re

from . import screen_gate as gate

POLITE = re.compile(r"^(?:(?:please|hey|ok|okay|chintu|can you|could you)[ ,]+)+|(?:[ ,]+please)?[ .!]*$", re.I)
SCROLL = re.compile(r"(?:scroll|page|go) (up|down)(?: (a bit|a little|a page|one page|two pages|three pages))?", re.I)
KEYS = {"next tab": "next tab", "previous tab": "previous tab", "last tab": "previous tab", "new tab": "new tab", "go back": "back", "go forward": "forward",
        "reload": "reload", "refresh": "reload", "zoom in": "zoom in", "zoom out": "zoom out", "scroll to the top": "home", "scroll to the bottom": "end"}
OPEN = re.compile(r"(?:open|launch|start) (?:the )?([^\W_][\w .+&'()-]{0,59})", re.I)
PRESS = re.compile(r"(?:press|click|tap)(?: on)?(?: the)? (?:button )?[\"“]?(.{1,60}?)[\"”]?(?: button)?", re.I)
TASK = re.compile(r"\b(?:and|then|to|with|for|from|about|after|until|which|if|in|on)\b|[,;:?\n]", re.I)


def plan(words):
    """("keys", name, times), ("open", application), ("press", label) or None."""
    said = POLITE.sub("", " ".join(words.split()))
    if said.casefold() in KEYS:
        return "keys", KEYS[said.casefold()], 1
    found = SCROLL.fullmatch(said)
    if found:
        return "keys", "page " + found[1].lower(), {"two pages": 2, "three pages": 3}.get((found[2] or "").lower(), 1)
    if TASK.search(said):
        return None
    found = OPEN.fullmatch(said)
    if found:
        return "open", found[1]
    found = PRESS.fullmatch(said)
    if found:
        name = found[1].casefold()
        return ("keys", name, 1) if name in gate.KEYS else ("press", found[1])
    return None


async def run(session, steps):
    """Do it and return a sentence for the owner, or None when it takes the agent after all. Raises ScreenError likewise."""
    approve, session.approve = session.approve, None   # what the rules want asked is the agent's to explain
    try:
        kind, name = steps[:2]
        if kind == "open":
            await session.open(name)
            return "I opened %s." % name
        seen = await session.look()
        if kind == "keys":
            await session.keys(name, steps[2])
            return {"page down": "I scrolled down.", "page up": "I scrolled up."}.get(name, "Done: %s." % name)
        wanted = [int(number) for number, label in re.findall(r'^\[(\d+)\] [^"\n]*("(?:[^"\\]|\\.)*")', seen, re.M)
                  if json.loads(label).strip(" .…").casefold() == name.strip(" .…").casefold()]
        if len(wanted) != 1:
            return None
        await session.click(wanted[0])
        return "I pressed %s." % name
    finally:
        session.approve = approve
