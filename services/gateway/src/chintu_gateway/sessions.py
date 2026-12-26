"""Claude Code and Codex sessions saved on this computer for a folder, read-only.

A conversation can start by forking one of them: the history is copied into a new session, so the
original file is only ever read here, never written. Session files can be large, so each one is read
up to `MAX_BYTES` and parsed for its first `MAX_LINES` lines.
"""

import fcntl
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

LIMIT = 30
MAX_LINES = 200
MAX_BYTES = 2 * 1024 * 1024
MAX_FILES = 2000
SESSION_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
CODEX_OFF = "Codex isn't enabled on this computer."
CODEX_NO_FORK = "This computer's Codex cannot fork sessions."
CLAUDE_OFF = "Claude Code isn't enabled on this computer."


def encode_folder(folder):
    """Claude Code's project directory name for an absolute folder: every character but a letter or digit becomes '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def _stamp(mtime):
    return datetime.fromtimestamp(mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _title(text):
    return " ".join(str(text).split())[:120]


def _lines(path, max_bytes=MAX_BYTES):
    """Complete lines from the first `max_bytes` of a regular, non-link file; [] if unreadable."""
    try:
        if path.is_symlink() or not path.is_file():
            return []
        with open(path, "rb") as handle:
            data = handle.read(max_bytes)
    except OSError:
        return []
    lines = data.split(b"\n")
    if len(data) == max_bytes:
        lines = lines[:-1]  # The last line may be cut short.
    return lines


def _record(line):
    try:
        value = json.loads(line)
    except (ValueError, UnicodeError):
        return None
    return value if isinstance(value, dict) else None


def _user_text(content):
    """The owner's words in a user message, or None for tool results and command/system wrappers."""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        if any(isinstance(block, dict) and block.get("type") == "tool_result" for block in content):
            return None
        text = " ".join(block.get("text", "") for block in content
                        if isinstance(block, dict) and block.get("type") in ("text", "input_text")
                        and isinstance(block.get("text"), str))
    else:
        return None
    text = text.strip()
    if not text or text.startswith("<") or text.startswith("# AGENTS.md"):
        return None
    return text


def claude_session(path):
    """`{session_id, title, messages}` for one Claude Code session file, or None to skip it."""
    if not SESSION_ID.match(path.stem):
        return None
    title, messages, main_thread = None, 0, False
    for index, line in enumerate(_lines(path)):
        if index >= MAX_LINES:
            # Past the parsed head, only count entries.
            if b'"type":"user"' in line or b'"type":"assistant"' in line:
                messages += 1
            continue
        record = _record(line)
        if record is None or record.get("type") not in ("user", "assistant"):
            continue
        messages += 1
        if record.get("isSidechain") is True:
            continue
        main_thread = True
        message = record.get("message")
        if title is None and record["type"] == "user" and not record.get("isMeta") and isinstance(message, dict):
            title = _user_text(message.get("content"))
    if not main_thread or title is None:
        return None
    return {"session_id": path.stem, "title": _title(title), "messages": messages}


def codex_session(path, folder):
    """`{session_id, title, messages}` for a Codex rollout whose working folder is `folder`, else None."""
    lines = _lines(path)
    meta = _record(lines[0]) if lines else None
    payload = meta.get("payload") if meta and meta.get("type") == "session_meta" else None
    if not isinstance(payload, dict) or not isinstance(payload.get("id"), str) or not isinstance(payload.get("cwd"), str):
        return None
    if not SESSION_ID.match(payload["id"]) or os.path.realpath(payload["cwd"]) != str(folder):
        return None
    title, messages = None, 0
    for line in lines[1:MAX_LINES]:
        record = _record(line)
        item = record.get("payload") if record else None
        if not isinstance(item, dict):
            continue
        text = None
        if record.get("type") == "event_msg" and item.get("type") == "user_message":
            messages += 1
            text = _user_text(item.get("message"))
        elif record.get("type") == "event_msg" and item.get("type") == "agent_message":
            messages += 1
        elif record.get("type") == "response_item" and item.get("type") == "message" and item.get("role") in ("user", "assistant"):
            if item["role"] == "user":
                text = _user_text(item.get("content"))
                messages += text is not None
            else:
                messages += 1
        if title is None and text:
            title = text
    return {"session_id": payload["id"], "title": _title(title or ""), "messages": messages}


def _newest(paths):
    dated = []
    for path in paths:
        try:
            dated.append((path.stat().st_mtime, path))
        except OSError:
            continue
    dated.sort(key=lambda item: item[0], reverse=True)
    return dated[:MAX_FILES]


def claude_sessions(home, folder, limit=LIMIT):
    directory = Path(home) / ".claude" / "projects" / encode_folder(folder)
    try:
        candidates = [path for path in directory.iterdir() if path.suffix == ".jsonl"]
    except OSError:
        return []
    found = []
    for mtime, path in _newest(candidates):
        if len(found) >= limit:
            break
        value = claude_session(path)
        if value is not None:
            found.append({"provider": "claude-agent", **value, "updated_at": _stamp(mtime)})
    return found


def codex_sessions(home, folder, limit=LIMIT):
    root = Path(home) / ".codex" / "sessions"
    candidates = []
    if root.is_dir() and not root.is_symlink():
        for directory, subdirectories, files in os.walk(root):  # Does not follow links.
            candidates += [Path(directory) / name for name in files
                           if name.startswith("rollout-") and name.endswith(".jsonl")]
    found = []
    for mtime, path in _newest(candidates):
        if len(found) >= limit:
            break
        value = codex_session(path, folder)
        if value is not None:
            found.append({"provider": "codex", **value, "updated_at": _stamp(mtime)})
    return found


def list_sessions(home, folder, unavailable, limit=LIMIT):
    """Both providers' sessions for a resolved folder, newest first. `unavailable[provider]` is why
    sessions of that provider can't be forked here, or None when they can."""
    folder = Path(os.path.realpath(folder))
    found = claude_sessions(home, folder, limit) + codex_sessions(home, folder, limit)
    found.sort(key=lambda item: item["updated_at"], reverse=True)
    return [{**item, "available": unavailable.get(item["provider"]) is None,
             "reason": unavailable.get(item["provider"])} for item in found[:limit]]


def availability(capabilities):
    """`provider -> reason or None` for the agents this computer runs."""
    enabled = {found.provider: found for found in capabilities if found.available}
    codex = enabled.get("codex")
    return {"claude-agent": None if "claude-agent" in enabled else CLAUDE_OFF,
            "codex": CODEX_OFF if codex is None else None if codex.fork else CODEX_NO_FORK}


def claude_session_file(home, folder, session_id):
    """Where Claude Code keeps a session of `folder`; the file may not exist."""
    return Path(home) / ".claude" / "projects" / encode_folder(os.path.realpath(folder)) / (session_id + ".jsonl")


def claude_session_folder(home, session_id):
    """The folder a saved Claude Code session belongs to, from the session itself, or None if it is not saved."""
    if not SESSION_ID.match(session_id):
        return None
    try:
        directories = sorted(path for path in (Path(home) / ".claude" / "projects").iterdir() if path.is_dir())
    except OSError:
        return None
    for directory in directories:
        for line in _lines(directory / (session_id + ".jsonl"))[:MAX_LINES]:
            record = _record(line)
            folder = record.get("cwd") if record else None
            # The agent may have changed folder since: only the one the file is kept under counts.
            if isinstance(folder, str) and encode_folder(folder) == directory.name:
                return folder
    return None


def codex_session_file(home, session_id, max_files=MAX_FILES):
    """The Codex rollout holding `session_id` (its name ends with the ID), else None."""
    root = Path(home) / ".codex" / "sessions"
    if not root.is_dir() or root.is_symlink():
        return None
    seen = 0
    for directory, subdirectories, files in os.walk(root):  # Does not follow links.
        for name in files:
            seen += 1
            if name.startswith("rollout-") and name.endswith(session_id + ".jsonl"):
                return Path(directory) / name
            if seen >= max_files * 10:
                return None
    return None


def codex_locked(home, session_id):
    """Whether Codex's background service has the session open. It holds a lock on each open session, for a while
    also after its terminal has ended, and refuses every other writer until then."""
    if not SESSION_ID.match(session_id):
        return False
    try:
        with open(Path(home) / ".codex" / "thread-writer-locks" / (session_id + ".lock"), "rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)   # let go again when the file closes
    except BlockingIOError:
        return True
    except OSError:
        pass
    return False


def codex_session_folder(home, session_id):
    """The folder a saved Codex session belongs to, or None if it is not saved."""
    path = codex_session_file(home, session_id) if SESSION_ID.match(session_id) else None
    record = _record((_lines(path) or [b""])[0]) if path else None
    payload = record.get("payload") if record and record.get("type") == "session_meta" else None
    folder = payload.get("cwd") if isinstance(payload, dict) and payload.get("id") == session_id else None
    return folder if isinstance(folder, str) else None


def session_saved(home, provider, folder, session_id):
    """Whether the provider still has `session_id` on disk, so a turn can resume it.

    Only the providers that keep session files are checked; any other provider (the scripted
    fixture, the Claude CLI runtime) is assumed to keep its sessions.
    """
    if not session_id or not SESSION_ID.match(session_id):
        return False
    if provider == "claude-agent":
        path = claude_session_file(home, folder, session_id)
        return path.is_file() and not path.is_symlink()
    if provider == "codex":
        return codex_session_file(home, session_id) is not None
    return True
