"""`chintu-desktop control`: hand the Claude Code session it runs in to the phone (`/chintu-control`, D47).

The command registers the session with the gateway and says what to do next. The phone can use the session
only once this terminal's Claude Code has ended, because two writers would damage one transcript.

`chintu-desktop resume` (`/chintu-resume` in Claude Code) goes the other way: it opens a phone chat's session
in this terminal, and the phone waits until the terminal has ended.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from . import local

# The variable that moves an agent's settings folder.
PROFILES = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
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

RESUME_SKILL = """---
name: chintu-resume
description: List the chats of the Chintu phone app, or open one of them in this terminal.
argument-hint: "[number]"
disable-model-invocation: true
allowed-tools: Bash
---

!`%s resume --in-claude $ARGUMENTS`

Repeat the message above to the owner word for word, in a code block. Do nothing else.
"""
SKILLS = {"chintu-control": SKILL, "chintu-resume": RESUME_SKILL}


def skill_path(home=None, name="chintu-control"):
    return Path(home or Path.home()) / ".claude" / "skills" / name / "SKILL.md"


def own_command():
    """How a skill starts this program: the installed command, else the one running now."""
    return shutil.which("chintu-desktop") or os.path.abspath(sys.argv[0])


def install(command, home=None):
    """Write both skills; a file somebody else wrote there is left alone."""
    paths = {name: skill_path(home, name) for name in SKILLS}
    for path in paths.values():
        if path.is_file() and "Chintu phone app" not in path.read_text(encoding="utf-8", errors="replace"):
            raise ValueError("%s exists and is not Chintu's; move it away first" % path)
    for name, path in paths.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(SKILLS[name] % shlex.quote(command), encoding="utf-8")
    return list(paths.values())


def processes():
    """`{pid: (parent, program name)}`."""
    done = subprocess.run(["ps", "-ax", "-o", "pid=,ppid=,comm="], capture_output=True, text=True, timeout=5, errors="replace")
    rows = (line.split(None, 2) for line in done.stdout.splitlines())
    return {int(row[0]): (int(row[1]), os.path.basename(row[2])) for row in rows if len(row) == 3}


def agent_ancestor(pid, table, program="claude"):
    """The agent's terminal program that `pid` runs under, or None."""
    for _ in range(32):
        if pid not in table:
            return None
        parent, name = table[pid]
        if name == program:
            return pid
        pid = parent
    return None


def other_profile(environ, home, program="claude"):
    """The agent's settings folder this terminal uses when it is not the one Chintu's agent uses."""
    value = environ.get(PROFILES[program])
    return value if value and Path(value).expanduser().resolve() != (Path(home) / ("." + program)).resolve() else None


def _message(error):
    """The gateway's own words for a refusal, else the error itself."""
    try:
        return json.loads(error.body)["error"]["message"]
    except (AttributeError, ValueError, KeyError, TypeError):
        return str(error)


def run(client, environ=None, table=None, pid=None, home=None, out=print, err=None):
    """Exit code 0 when the session was handed over."""
    environ = os.environ if environ is None else environ
    err = err or (lambda line: print(line, file=sys.stderr))
    codex = "CLAUDE_CODE_SESSION_ID" not in environ and "CODEX_THREAD_ID" in environ
    name, program = ("Codex", "codex") if codex else ("Claude Code", "claude")
    session = environ.get("CODEX_THREAD_ID" if codex else "CLAUDE_CODE_SESSION_ID", "")
    if not SESSION_ID.fullmatch(session):
        err("chintu-desktop: type /chintu-control inside a Claude Code session, or !chintu-desktop control inside "
            "Codex; there is no session here.")
        return 1
    other = other_profile(environ, home or Path.home(), program)
    if other:
        err("chintu-desktop: this session belongs to another %s profile (%s). Chintu's agent uses ~/.%s, "
            "so it can continue only sessions started there." % (name, other, program))
        return 1
    owner = agent_ancestor(os.getpid() if pid is None else pid, processes() if table is None else table, program)
    if owner is None:
        err("chintu-desktop: could not find the %s process of this session." % name)
        return 1
    try:
        value = client.post_json("/local/handover/%s?pid=%d%s" % (session, owner, "&provider=codex" if codex else ""))
    except local.HttpError as error:
        err("chintu-desktop: %s" % _message(error))
        return 1
    except local.LocalError as error:
        err("chintu-desktop: %s" % error)
        return 1
    out("Ready for your phone. Now type /exit here: Chintu waits until this session is closed.")
    if codex:
        out("Codex's background service may keep the session for a while after /exit, and until then the phone says it is "
            "still open. Codex started with --no-daemon lets go at once.")
    out("On the phone: New chat, %sfolder \"%s\" in %s, then Continue a saved session." % (
        "agent Codex, " if codex else "", value.get("working_directory") or "workspace root", value.get("project_id")))
    out("To take it back later: %s %s" % ("codex resume" if codex else "claude --resume", session))
    return 0


def is_codex(chat):
    return chat.get("provider") == "codex"


def chat_lines(chats, now=None):
    """One numbered line per chat: when, title, folder."""
    now = now or datetime.now().astimezone()
    lines = []
    for number, chat in enumerate(chats, 1):
        when = datetime.fromisoformat(chat["updated_at"].replace("Z", "+00:00")).astimezone(now.tzinfo)
        day = "today" if when.date() == now.date() else when.strftime("%d %b")
        lines.append("%3d. %-6s %s  %s  (%s)%s" % (number, day, when.strftime("%H:%M"), plain(chat["title"]) or "Untitled",
                                                  plain(chat["path"]), ("  Codex" if is_codex(chat) else "") + ("  still working" if chat["state"] == "working" else "")))
    return lines


def plain(text):
    """Text from a chat without control characters, which could drive the terminal."""
    return "".join(char if char.isprintable() else " " for char in text or "")


def choose(chats, words):
    """The chat `words` names: its number in the list, or part of exactly one title. Raises `ValueError`."""
    words = words.strip()
    if words.isdecimal():
        if not 1 <= int(words) <= len(chats):
            raise ValueError("there is no chat number %s" % words)
        return chats[int(words) - 1]
    found = [chat for chat in chats if words.casefold() in (chat["title"] or "").casefold()]
    if len(found) != 1:
        raise ValueError("%s chats have \"%s\" in the title; use the number" % (len(found) or "no", words))
    return found[0]


def resume(client, words="", copy=False, in_claude=False, environ=None, home=None, out=print, err=None,
           ask=None, launch=None, table=None, pid=None, cwd=None):
    """List the phone's chats and open one here. `launch(folder, arguments)` replaces this process.

    Inside Claude Code the open session can't be replaced from a command, so the owner types `/resume` with
    the ID this prints. There everything is printed as a message and the exit code is 0, or the skill shows nothing.
    """
    environ = os.environ if environ is None else environ
    err = err or (out if in_claude else lambda line: print(line, file=sys.stderr))
    failed = 0 if in_claude else 1
    if ask is None and not in_claude and sys.stdin.isatty() and sys.stdout.isatty():
        ask = input
    try:
        chats = client.get_json("/local/conversations")["conversations"]
        if not chats:
            out("No Chintu chats to open yet. A chat is listed once it has had a reply.")
            return failed
        if not words.strip():
            for line in chat_lines(chats):
                out(line)
            if in_claude:
                out("Type /chintu-resume and a number to open one.")
                return 0
            if ask is None:
                out("Run chintu-desktop resume and a number, in a terminal, to open one.")
                return 0
            words = ask("Number to open (Enter to leave): ")
            if not words.strip():
                return 0
        chat = choose(chats, words)
        if in_claude:
            return _resume_in_claude(client, chat, words.strip(), environ, home, out, table, pid, cwd)
        if launch is None:
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ValueError("open a chat from a terminal; Claude Code needs one")
            program = "codex" if is_codex(chat) else "claude"
            if shutil.which(program) is None:
                raise ValueError("the %s command is not on your PATH" % program)
            launch = start_agent
        folder, session = chat["path"], chat["session_id"]
        if not copy:
            # exec keeps the process number, so the gateway sees when Claude Code itself has ended.
            value = client.post_json(_resume_path(chat, os.getpid() if pid is None else pid))
            folder, session = value["path"], value["session_id"]
        out("Opening \"%s\" in %s. %s" % (plain(chat["title"]), plain(folder), "This is a copy; the phone's chat stays as it is." if copy
                                        else "Your phone can use this chat again after /exit."))
        # Without its background service, Codex lets go of the session as soon as the terminal ends.
        launch(folder, ["codex", "--no-daemon", "fork" if copy else "resume", session] if is_codex(chat) else
               ["claude", "--resume", session] + (["--fork-session"] if copy else []))
        return 0
    except (EOFError, KeyboardInterrupt):
        return 1
    except (local.LocalError, ValueError, OSError) as error:
        err("chintu-desktop: %s" % _message(error))
        return failed


def _resume_path(chat, pid):
    return "/local/conversations/%s/resume?pid=%d" % (chat["conversation_id"], pid)


def _resume_in_claude(client, chat, words, environ, home, out, table, pid, cwd):
    here = os.path.realpath(cwd or os.getcwd())
    if is_codex(chat) or other_profile(environ, home or Path.home()) or here != os.path.realpath(chat["path"]):
        out("\"%s\" belongs to another folder, profile or agent, so it can't open in this session." % plain(chat["title"]))
        out("Type /exit, then run: chintu-desktop resume %s" % shlex.quote(words))
        return 0
    owner = agent_ancestor(os.getpid() if pid is None else pid, processes() if table is None else table)
    if owner is None:
        raise ValueError("could not find the Claude Code process of this session")
    value = client.post_json(_resume_path(chat, owner))
    out("Ready: \"%s\". Now type: /resume %s" % (plain(chat["title"]), value["session_id"]))
    out("Your phone can use that chat again after you /exit Claude Code here.")
    return 0


def start_agent(folder, arguments):
    """Become the agent's terminal program in `folder`, with the profile Chintu's agent uses (~/.claude or ~/.codex)."""
    os.chdir(folder)
    environ = {key: value for key, value in os.environ.items() if key not in PROFILES.values()}
    sys.stdout.flush()
    os.execvpe(arguments[0], arguments, {**environ, "PWD": str(folder)})
