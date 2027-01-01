"""`chintu-gateway codex|grok on|off|status`: let Chintu use another agent, after measuring what it may do here."""

import asyncio
import json
import os
import shutil
import tempfile
from pathlib import Path

from chintu_adapters import codex_check, grok_check
from chintu_adapters.readiness import ReadinessError

CHECKS = {"codex": codex_check, "grok": grok_check}


def _write(path, value):
    """Replace the config in one step, so a crash leaves the old one."""
    fd, temporary = tempfile.mkstemp(prefix=".%s." % path.name, suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(value, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def main(agent, action, config, path, models=(), executable=None, say=print, check=None):
    """Exit code 0 when done. `config` is the loaded configuration at `path`."""
    name, measured, place = agent.capitalize(), CHECKS[agent], "state/%s-check.json" % agent
    path = Path(path).resolve()
    value = json.loads(path.read_text())
    runtime = value["runtimes"].get(agent) or {"enabled": False, "executable": agent, "login_method": None, "evidence": None}
    if action == "status":
        pinned = (runtime.get("evidence") or {}).get("version")
        say("%s is %s." % (name, "on for Chintu, checked with version %s" % pinned if runtime["enabled"] else "off for Chintu"))
        return 0
    if action == "off":
        value["runtimes"][agent] = {**runtime, "enabled": False}
        _write(path, value)
        say("%s is off. Restart Chintu to apply it." % name)
        return 0
    # The background service has a shorter PATH than a terminal, so the full path is kept.
    found = shutil.which(executable or agent)
    if found is None:
        say("%s was not found. Install it, sign in with `%s login`, then run this again." % (name, agent))
        return 1
    say("Checking what %s may do here. This takes about a minute and uses a little of your %s plan." % (name, name))
    try:
        report = asyncio.run((check or measured.check)(found, config.private_paths(runtime), lambda line: say("  " + line)))
        record = config.directory / place
        measured.write_report(record, report)
        evidence = measured.evidence(report, place)
    except (ReadinessError, OSError, ValueError, asyncio.TimeoutError) as error:
        say("%s stays as it was. %s" % (name, error if isinstance(error, ReadinessError) else "The check could not finish."))
        return 1
    chosen = list(models) or runtime.get("models")
    value["runtimes"][agent] = {"enabled": True, "executable": found, "login_method": report["login_method"], "evidence": evidence,
                                  **({"models": chosen} if chosen else {})}
    before = path.read_text()
    _write(path, value)
    try:
        type(config).check(path)
    except (OSError, ValueError) as error:
        _write(path, json.loads(before))
        say("Nothing was changed: %s" % error)
        return 1
    say("%s is on. Restart Chintu to apply it. After a %s update, run this again." % (name, name))
    return 0
