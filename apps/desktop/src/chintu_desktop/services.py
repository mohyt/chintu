"""`services/` in the Chintu folder: one JSON file for every program that runs for Chintu on this computer.

The tray writes the files and nobody needs to edit them: its own, the gateway's and the Ataria
engine's, and one for each program the owner named under `services` in `config/chintu.json`, such as a
vault syncer or the WhatsApp bridge. Chintu only reports on those; it never starts or stops them.
"""

import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from .daemon import port_is_listening
from .layout import write_private

STALE_SECONDS = 180          # the tray rewrites its files at least every REFRESH_SECONDS
REFRESH_SECONDS = 60
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
OWN = ("tray", "gateway", "ataria")


def stamp(seconds=None):
    return datetime.fromtimestamp(time.time() if seconds is None else seconds).astimezone().isoformat(timespec="seconds")


def named(config):
    """The programs the owner named, skipping entries the gateway would refuse."""
    entries = config.get("services") if isinstance(config, dict) else None
    return [e for e in entries if isinstance(e, dict) and NAME.fullmatch(str(e.get("name"))) and e["name"] not in OWN] \
        if isinstance(entries, list) else []


def _run(command):
    return subprocess.run(command, capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)


def check(entry, run=_run, listening=port_is_listening):
    """What one named program is doing: `status` is running, stopped, failed, not installed or unknown."""
    found = {"name": entry["name"], "title": entry.get("title") or entry["name"], "managed_by": "you", "status": "unknown"}
    try:
        if entry.get("systemd"):
            found["systemd"] = entry["systemd"]
            found.update(_systemd(entry["systemd"], run))
        elif entry.get("launchd"):
            found["launchd"] = entry["launchd"]
            found.update(_launchd(entry["launchd"], run))
        if entry.get("port"):
            found["port"] = entry["port"]
            answers = listening(entry["port"])
            if not (entry.get("systemd") or entry.get("launchd")):
                found["status"] = "running" if answers else "stopped"
            elif found["status"] == "running" and not answers:
                found["last_error"] = "nothing answers on port %d" % entry["port"]
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        found["last_error"] = "could not be checked: %s" % type(error).__name__
    return found


def _systemd(unit, run):
    keys = "LoadState,ActiveState,Result,MainPID,ActiveEnterTimestamp,LastTriggerUSec"
    result = run(["systemctl", "--user", "show", unit, "--property=" + keys, "--timestamp=unix"])
    if result.returncode:
        return {"last_error": "systemctl could not be asked"}
    value = dict(line.partition("=")[::2] for line in result.stdout.splitlines())
    if value.get("LoadState") != "loaded":
        return {"status": "not installed"}
    active = value.get("ActiveState")
    found = {"status": "running" if active in ("active", "activating", "reloading") else "failed" if active == "failed" else "stopped"}
    if value.get("MainPID", "0") not in ("", "0"):
        found["pid"] = int(value["MainPID"])
    for key, name in (("ActiveEnterTimestamp", "started_at"), ("LastTriggerUSec", "last_run")):
        if re.fullmatch(r"@[0-9]+", value.get(key, "")) and (name != "started_at" or found["status"] == "running"):
            found[name] = stamp(int(value[key][1:]))
    if found["status"] == "failed":
        found["last_error"] = value.get("Result") or "failed"
    return found


def _launchd(label, run):
    result = run(["launchctl", "list", label])
    if result.returncode:
        return {"status": "not installed"}
    pid = re.search(r'"PID" = ([0-9]+);', result.stdout)
    code = re.search(r'"LastExitStatus" = (-?[0-9]+);', result.stdout)
    if pid:
        return {"status": "running", "pid": int(pid.group(1))}
    if code and code.group(1) != "0":
        return {"status": "failed", "last_error": "exit status " + code.group(1)}
    return {"status": "stopped"}


class Register:
    """Writes `services/` from the tray: when something changed, else once a minute."""

    def __init__(self, folder, clock=time.time):
        self.folder, self.clock = Path(folder), clock
        self._written, self._at, self._seen = {}, 0, {}

    def due(self):
        return self.clock() - self._at >= REFRESH_SECONDS

    def started(self, name, pid):
        """When this process was first seen."""
        if self._seen.get(name, (None,))[0] != pid:
            self._seen[name] = (pid, stamp(self.clock()))
        return self._seen[name][1]

    def write(self, rows):
        now = self.clock()
        refresh = now - self._at >= REFRESH_SECONDS
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        for row in rows:
            row = {key: value for key, value in row.items() if value is not None}
            if refresh or self._written.get(row["name"]) != row:
                write_private(self.folder / (row["name"] + ".json"),
                              json.dumps(dict(row, checked_at=stamp(now)), indent=2, ensure_ascii=False) + "\n")
                self._written[row["name"]] = row
        if refresh:
            names = {row["name"] for row in rows}
            for path in self.folder.glob("*.json"):
                if path.stem not in names:
                    path.unlink(missing_ok=True)
                    self._written.pop(path.stem, None)
            self._at = now


def read(folder, now=None):
    """The files as written; an old one says so, because then the tray is not running to check."""
    now = time.time() if now is None else now
    rows = []
    for path in sorted(Path(folder).glob("*.json"), key=lambda p: (OWN.index(p.stem) if p.stem in OWN else len(OWN), p.stem)):
        try:
            row = json.loads(path.read_text())
            age = now - datetime.fromisoformat(row["checked_at"]).timestamp()
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if age > STALE_SECONDS and row.get("status") != "stopped":
            row = dict(row, status="unknown", last_error="not checked since %s; the Chintu tray is not running" % row["checked_at"])
            row.pop("pid", None)
        rows.append(row)
    return rows


def table(rows):
    if not rows:
        return "Nothing recorded yet; start Chintu first."
    lines, width = [], max(len(row.get("title", row["name"])) for row in rows)
    for row in rows:
        where = [text % row[key] for key, text in (("pid", "pid %d"), ("port", "port %d"), ("schedule", "jobs %s"),
                                                   ("last_run", "last run %s"), ("last_error", "%s")) if row.get(key)]
        lines.append("%-*s  %-14s %s" % (width, row.get("title", row["name"]), row["status"], ", ".join(where)))
    return "\n".join(line.rstrip() for line in lines)


def main(layout, as_json=False, out=None):
    rows = read(layout.services)
    print(json.dumps(rows, indent=2, ensure_ascii=False) if as_json else table(rows), file=out or sys.stdout)
    return 0
