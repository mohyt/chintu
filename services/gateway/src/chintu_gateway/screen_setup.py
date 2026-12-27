"""`chintu-gateway screen on|off|status`: let paired devices use this computer's screen. Off unless switched on here."""

import asyncio
import json
import sys
from pathlib import Path

from chintu_adapters.screen import Desktop, ScreenError

from .codex_setup import _write
from .config import chintu_folder, permission_file

ABOUT = """Screen control lets a chat on your paired devices see the windows on this computer and press and fill what is in them.
  - Sending, deleting, paying, changing settings and anything unclear waits for your tap, every time.
  - It cannot use terminals, fill in passwords, or see password managers or Chintu itself.
  - The text of the windows it looks at goes to Claude, like the files in a chat. No pictures are taken.
  - It works while you are signed in and the screen is not locked."""


MAC = """When Chintu starts again, macOS asks whether it may control this computer: turn on Chintu in System Settings,
Privacy & Security, Accessibility. After an update of Chintu macOS may want this again: remove Chintu from that list, then add it."""
UBUNTU = """A question appears on this computer's screen now. To let chats press keys too, turn on "Allow Remote Interaction",
tick "Remember This Selection" and press Share. Without it everything else still works."""


def ask_permission(path, say=print):
    """The system's own question to whoever sits at the computer. Chintu cannot answer it."""
    if sys.platform == "darwin":
        say(MAC)
        return
    say(UBUNTU)

    async def ask():
        desktop = Desktop(permission=path)
        try:
            return (await desktop.ask("permission", ask=True, seconds=130))["granted"]
        except ScreenError:
            return False
        finally:
            desktop.stop()
    say("Keys are allowed." if asyncio.run(ask()) else "Keys are not allowed. Run this command again to be asked again.")


def main(action, path, say=print, problem=Desktop.problem, check=None, ask=None):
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
    permission = permission_file(chintu_folder(path))
    if action == "off":
        permission.unlink(missing_ok=True)
    elif ask is not None and not trouble:
        ask(permission, say)
    say("Screen control is %s. Restart Chintu to apply it." % action)
    return 0
