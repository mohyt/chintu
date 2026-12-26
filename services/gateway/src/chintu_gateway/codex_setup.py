"""`chintu-gateway codex on|off|status`: let Chintu use Codex, after measuring what it may do on this computer."""

import asyncio
import json
import os
import shutil
import tempfile
from pathlib import Path

from chintu_adapters import codex_check
from chintu_adapters.readiness import ReadinessError

RECORD = "state/codex-check.json"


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


def main(action, config, path, models=(), executable=None, say=print, check=codex_check.check):
    """Exit code 0 when done. `config` is the loaded configuration at `path`."""
    path = Path(path).resolve()
    value = json.loads(path.read_text())
    runtime = value["runtimes"].get("codex") or {"enabled": False, "executable": "codex", "login_method": None, "evidence": None}
    if action == "status":
        pinned = (runtime.get("evidence") or {}).get("version")
        say("Codex is %s." % ("on for Chintu, checked with version %s" % pinned if runtime["enabled"] else "off for Chintu"))
        return 0
    if action == "off":
        value["runtimes"]["codex"] = {**runtime, "enabled": False}
        _write(path, value)
        say("Codex is off. Restart Chintu to apply it.")
        return 0
    # The background service has a shorter PATH than a terminal, so the full path is kept.
    found = shutil.which(executable or "codex")
    if found is None:
        say("Codex was not found. Install it, sign in with `codex login`, then run this again.")
        return 1
    say("Checking what Codex may do here. This takes about a minute and uses a little of your Codex plan.")
    try:
        report = asyncio.run(check(found, config.private_paths(runtime), lambda line: say("  " + line)))
        record = config.directory / RECORD
        codex_check.write_report(record, report)
        evidence = codex_check.evidence(report, RECORD)
    except (ReadinessError, OSError, ValueError, asyncio.TimeoutError) as error:
        say("Codex stays as it was. %s" % (error if isinstance(error, ReadinessError) else "The check could not finish."))
        return 1
    chosen = list(models) or runtime.get("models")
    value["runtimes"]["codex"] = {"enabled": True, "executable": found, "login_method": report["login_method"], "evidence": evidence,
                                  **({"models": chosen} if chosen else {})}
    before = path.read_text()
    _write(path, value)
    try:
        type(config).check(path)
    except (OSError, ValueError) as error:
        _write(path, json.loads(before))
        say("Nothing was changed: %s" % error)
        return 1
    say("Codex is on. Restart Chintu to apply it. After a Codex update, run this again.")
    return 0
