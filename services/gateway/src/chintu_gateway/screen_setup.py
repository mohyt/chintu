"""`chintu-gateway screen on|off|status`: let paired devices use this computer's screen. Off unless switched on here."""

import json
from pathlib import Path

from chintu_adapters.screen import Desktop

from .codex_setup import _write

ABOUT = """Screen control lets a chat on your paired devices see the windows on this computer and press and fill what is in them.
  - Sending, deleting, paying, changing settings and anything unclear waits for your tap, every time.
  - It cannot use terminals, fill in passwords, or see password managers or Chintu itself.
  - The text of the windows it looks at goes to Claude, like the files in a chat. No pictures are taken.
  - It works while you are signed in and the screen is not locked."""


def main(action, path, say=print, problem=Desktop.problem, check=None):
    """Exit code 0 when done."""
    path = Path(path).resolve()
    value = json.loads(path.read_text())
    screen = value.get("screen") or {}
    trouble = problem()
    if action == "status":
        say("Screen control is %s." % ("on" if screen.get("enabled") else "off"))
        if trouble:
            say("It cannot be used right now: %s" % trouble)
        return 0
    if action == "on":
        say(ABOUT)
        if trouble and "signed in" not in trouble:   # signing in later is fine, a missing part is not
            say("Nothing was changed: %s" % trouble)
            return 1
    before = path.read_text()
    value["screen"] = {**screen, "enabled": action == "on"}
    _write(path, value)
    if check is not None:
        try:
            check(path)
        except (OSError, ValueError) as error:
            _write(path, json.loads(before))
            say("Nothing was changed: %s" % error)
            return 1
    say("Screen control is %s. Restart Chintu to apply it." % action)
    return 0
