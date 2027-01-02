"""`chintu-gateway screen on|off|status`: let paired devices use this computer's screen. Off unless switched on here."""

import asyncio
import getpass
import json
import os
import sys
from pathlib import Path

from chintu_adapters import keychain
from chintu_adapters.screen import Desktop, ScreenError

from .agent_setup import _write
from .config import chintu_folder, old_key_file, permission_file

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


def save_key(old, read=getpass.getpass):
    """Put the key in the system's keychain: the one already there, the one rc3 kept in a file, or a new one from the
    terminal, never from an argument."""
    found = old.read_text().strip() if old.is_file() else keychain.read()
    keychain.save(found or read("OpenAI API key (not shown, kept in this computer's keychain): ").strip())
    old.unlink(missing_ok=True)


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
        try:
            save_key(old_key_file(chintu_folder(path)), read)
        except (ValueError, OSError, keychain.KeychainError) as error:
            say("Nothing was changed: %s" % (error if isinstance(error, keychain.KeychainError) else "that is not an OpenAI API key."))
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
    if not decisions:
        old_key_file(chintu_folder(path)).unlink(missing_ok=True)
        if screen.get("decisions"):
            try:
                keychain.delete()
            except keychain.KeychainError as error:
                say("The OpenAI key is still in the keychain as '%s'. %s" % (keychain.NAME, error))
    permission = permission_file(chintu_folder(path))
    if action == "off":
        permission.unlink(missing_ok=True)
    elif ask is not None and not trouble:
        permission.unlink(missing_ok=True)   # what is asked for may differ from last time
        ask(permission, say, pictures)
    say("Screen control is %s. Restart Chintu to apply it." % action)
    return 0
