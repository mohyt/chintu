"""`chintu-desktop control`: hand the Claude Code session it runs in to the phone (`/chintu-control`, D47).

The command registers the session with the gateway and says what to do next. The phone can use the session
only once this terminal's Claude Code has ended, because two writers would damage one transcript.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from . import local

SESSION_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
SKILL = """---
name: chintu-control
description: Hand this Claude Code session to the Chintu phone app, to continue it by voice or chat.
disable-model-invocation: true
allowed-tools: Bash
---

!`%s control`

Repeat the message above to the owner word for word. Do nothing else.
"""


def skill_path(home=None):
    return Path(home or Path.home()) / ".claude" / "skills" / "chintu-control" / "SKILL.md"


def own_command():
    """How a skill starts this program: the installed command, else the one running now."""
    return shutil.which("chintu-desktop") or os.path.abspath(sys.argv[0])


def install(command, home=None):
    """Write the skill; a file somebody else wrote there is left alone."""
    path = skill_path(home)
    if path.is_file() and "Chintu phone app" not in path.read_text(encoding="utf-8", errors="replace"):
        raise ValueError("%s exists and is not Chintu's; move it away first" % path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(SKILL % shlex.quote(command), encoding="utf-8")
    return path


def processes():
    """`{pid: (parent, program name)}`."""
    done = subprocess.run(["ps", "-ax", "-o", "pid=,ppid=,comm="], capture_output=True, text=True, timeout=5, errors="replace")
    rows = (line.split(None, 2) for line in done.stdout.splitlines())
    return {int(row[0]): (int(row[1]), os.path.basename(row[2])) for row in rows if len(row) == 3}


def claude_ancestor(pid, table):
    """The Claude Code process `pid` runs under, or None."""
    for _ in range(32):
        if pid not in table:
            return None
        parent, name = table[pid]
        if name == "claude":
            return pid
        pid = parent
    return None


def other_profile(environ, home):
    """The Claude folder this terminal uses when it is not the one Chintu's agent uses."""
    value = environ.get("CLAUDE_CONFIG_DIR")
    return value if value and Path(value).expanduser().resolve() != (Path(home) / ".claude").resolve() else None


def run(client, environ=None, table=None, pid=None, home=None, out=print, err=None):
    """Exit code 0 when the session was handed over."""
    environ = os.environ if environ is None else environ
    err = err or (lambda line: print(line, file=sys.stderr))
    session = environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not SESSION_ID.fullmatch(session):
        err("chintu-desktop: type /chintu-control inside a Claude Code session; there is none here.")
        return 1
    other = other_profile(environ, home or Path.home())
    if other:
        err("chintu-desktop: this session belongs to another Claude profile (%s). Chintu's agent uses ~/.claude, "
            "so it can continue only sessions started there." % other)
        return 1
    owner = claude_ancestor(os.getpid() if pid is None else pid, processes() if table is None else table)
    if owner is None:
        err("chintu-desktop: could not find the Claude Code process of this session.")
        return 1
    try:
        value = client.post_json("/local/handover/%s?pid=%d" % (session, owner))
    except local.HttpError as error:
        try:
            message = json.loads(error.body)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = str(error)
        err("chintu-desktop: %s" % message)
        return 1
    except local.LocalError as error:
        err("chintu-desktop: %s" % error)
        return 1
    out("Ready for your phone. Now type /exit here: Chintu waits until this session is closed.")
    out("On the phone: New chat, folder \"%s\" in %s, then Continue a saved session." % (
        value.get("working_directory") or "workspace root", value.get("project_id")))
    out("To take it back later: claude --resume %s" % session)
    return 0
