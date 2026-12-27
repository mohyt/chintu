"""`chintu-gateway screen on|off|status`: let paired devices use this computer's screen. Off unless switched on here."""

import asyncio
import getpass
import json
import os
import sys
from pathlib import Path

from chintu_adapters.screen import Desktop, ScreenError

from .codex_setup import _write
from .config import chintu_folder, key_file, permission_file

ABOUT = """Screen control lets a chat on your paired devices see the windows on this computer and press and fill what is in them.
  - Sending, deleting, paying, changing settings and anything unclear waits for your tap, every time.
  - It cannot use terminals, fill in passwords, or see password managers or Chintu itself.
  - The text of the windows it looks at goes to Claude, like the files in a chat. %s
  - It works while you are signed in and the screen is not locked."""


NO_PICTURES = "No pictures are taken."
PICTURES = "Pictures of them go to Claude too: of one window on the Mac, of the whole screen on Ubuntu."
DECISIONS = """For a step the rules don't know, OpenAI's Decisions API is asked whether it is harmless, so that you are asked less often.
  It gets the names of the application, the window and the button; with pictures on also the picture. Never what is written in the fields.
  OpenAI bills it to your key. Sending, deleting, paying and passwords stay as they are."""
MAC = """When Chintu starts again, macOS asks whether it may control this computer: turn on Chintu in System Settings,
Privacy & Security, Accessibility; for pictures also under Screen & System Audio Recording. After an update of Chintu macOS may want this again: remove Chintu from that list, then add it."""
UBUNTU = """A question appears on this computer's screen now. To let chats press keys too, turn on "Allow Remote Interaction",
tick "Remember This Selection" and press Share. Without it everything else still works."""


def ask_permission(path, say=print, pictures=False):
    """The system's own question to whoever sits at the computer. Chintu cannot answer it."""
    if sys.platform == "darwin":
        say(MAC)
        return
    say(UBUNTU)

    async def ask():
        desktop = Desktop(permission=path, pictures=pictures)
        try:
            return (await desktop.ask("permission", ask=True, seconds=130))["granted"]
        except ScreenError:
            return False
        finally:
            desktop.stop()
    say("Keys are allowed." if asyncio.run(ask()) else "Keys are not allowed. Run this command again to be asked again.")


def save_key(file, read=getpass.getpass):
    """Take the key from the terminal, never as an argument. True when there is one."""
    if not file.is_file():
        key = read("OpenAI API key (not shown, kept only on this computer): ").strip()
        if not key.startswith("sk-") or len(key) > 400 or not key.isascii() or not key.isprintable():
            return False
        file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
            handle.write(key)
    return True


def main(action, path, say=print, problem=Desktop.problem, check=None, ask=None, pictures=False, decisions=False, read=getpass.getpass):
    """Exit code 0 when done."""
    path = Path(path).resolve()
    value = json.loads(path.read_text())
    screen = value.get("screen") or {}
    trouble = problem()
    if action == "status":
        say("Screen control is %s." % ("off" if not screen.get("enabled") else "on, with pictures" if screen.get("pictures") else "on"))
        if trouble:
            say("It cannot be used right now: %s" % trouble)
        return 0
    if action == "on":
        say(ABOUT % (PICTURES if pictures else NO_PICTURES))
        if trouble and "signed in" not in trouble:   # signing in later is fine, a missing part is not
            say("Nothing was changed: %s" % trouble)
            return 1
    if action == "on" and decisions:
        say(DECISIONS)
        if not save_key(key_file(chintu_folder(path)), read):
            say("Nothing was changed: that is not an OpenAI API key.")
            return 1
    before = path.read_text()
    value["screen"] = {**screen, "enabled": action == "on", "pictures": action == "on" and pictures, "decisions": action == "on" and decisions}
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
        key_file(chintu_folder(path)).unlink(missing_ok=True)
    elif ask is not None and not trouble:
        permission.unlink(missing_ok=True)   # what is asked for may differ from last time
        ask(permission, say, pictures)
    say("Screen control is %s. Restart Chintu to apply it." % action)
    return 0
