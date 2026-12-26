"""Terminal sessions handed to the phone (`/chintu-control`, D47).

Two programs that resume one Claude Code session write to the same transcript and lose messages. So a
session is handed over: the terminal registers it with its own process, and the phone may use it only
once that process has ended. `claude --resume <id>` takes it back, which is seen in the process list.
"""

import os
import subprocess


def process_table():
    """`[(pid, parent, started, arguments)]` of this computer, or None when it cannot be read."""
    try:
        done = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,lstart=,args="], capture_output=True, text=True, timeout=5,
                              errors="replace", env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode:
        return None
    rows = []
    for line in done.stdout.splitlines():
        # lstart is always five words: Thu Dec 24 10:52:37 2026
        parts = line.split(None, 7)
        if len(parts) == 8 and parts[0].isdigit() and parts[1].isdigit():
            rows.append((int(parts[0]), int(parts[1]), " ".join(parts[2:7]), parts[7]))
    return rows


def started(pid, table):
    """When `pid` started, or None if it is not running. With the PID it names one process for good."""
    return next((row[2] for row in table if row[0] == pid), None)


def background_service(pid, table):
    """Whether `pid` is Codex's shared service. It runs a terminal's commands and outlives that terminal."""
    return any(row[0] == pid and "app-server" in row[3].split() for row in table)


def in_use(session_id, pid, start, table, own=None):
    """Whether a terminal still holds the session: the process that handed it over, or a later `--resume` of it.

    The gateway's own agent also runs `--resume`, as its child, and does not count. An unreadable process
    list counts as in use: refusing a turn is recoverable, a damaged transcript is not. `pid` is None for a
    session nobody handed over; then only a program that names it counts, and an unreadable list does not.
    """
    if table is None:
        return pid is not None
    if pid is not None and started(pid, table) == start:
        return True
    own = os.getpid() if own is None else own
    for _, parent, _, arguments in table:
        words = arguments.split()
        if parent != own and session_id in words and any(word in ("--resume", "-r") for word in words) \
                and os.path.basename(words[0]) in ("claude", "node"):
            return True
        if parent != own and f"--resume={session_id}" in words:
            return True
        # Codex's terminal is `codex resume <id>`; the gateway's own runs are `codex exec … resume <id>`, and Codex
        # starts them through a launcher, so they are not always its direct children.
        if parent != own and session_id in words and "resume" in words and "exec" not in words \
                and any(os.path.basename(word) == "codex" for word in words[:2]):
            return True
    return False
