"""The owner's OpenAI key in the system's own keychain: Keychain on the Mac, the login keyring on Ubuntu.

The key goes in through standard input, because other programs can see a program's arguments. Encrypted at rest, it opens
with the owner's login; a program that runs as the signed-in owner can still ask for it.
"""

import re
import shutil
import subprocess
import sys

NAME = "chintu-openai"
KEY = re.compile(r"sk-[A-Za-z0-9_-]{8,400}")
SECONDS = 5


class KeychainError(Exception):
    """The keychain cannot be used; the message is for the owner."""


def _run(args, text=""):
    try:
        done = subprocess.run(args, input=text, capture_output=True, text=True, timeout=SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        raise KeychainError("The keychain did not answer. Unlock it and try again.") from None
    return done.returncode, done.stdout.strip()


def _tool():
    found = shutil.which("security" if sys.platform == "darwin" else "secret-tool")
    if found is None:
        raise KeychainError("The keychain's own program is missing. Install it: sudo apt install libsecret-tools")
    return found


def read():
    """The key, or None when there is none."""
    tool = _tool()
    code, out = _run([tool, "find-generic-password", "-s", NAME, "-a", NAME, "-w"] if sys.platform == "darwin" else
                     [tool, "lookup", "service", NAME])
    return out if code == 0 and KEY.fullmatch(out) else None


def save(key):
    if not KEY.fullmatch(key):
        raise ValueError("not an OpenAI API key")
    tool = _tool()
    if sys.platform == "darwin":
        _run([tool, "-i"], "add-generic-password -U -s %s -a %s -w %s\n" % (NAME, NAME, key))
    else:
        _run([tool, "store", "--label=Chintu: OpenAI key", "service", NAME], key)
    if read() != key:
        raise KeychainError("The keychain did not keep the key. Unlock it and try again.")


def delete():
    tool = _tool()
    _run([tool, "delete-generic-password", "-s", NAME, "-a", NAME] if sys.platform == "darwin" else [tool, "clear", "service", NAME])
