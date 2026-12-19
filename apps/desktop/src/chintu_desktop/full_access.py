"""The per-computer Full access switch: the `desktop` execution profile in gateway.local.json.

A computer offers Full access (`bypassPermissions`, no folder confinement) only when its
operator config lists "desktop" in `runtimes["claude-agent"]["profiles"]` and in a
project's `execution_profiles`. The switch lives on the computer
itself (tray menu and `chintu-desktop full-access on|off|status`), never on the phone.

`status` and `apply` are pure; `update_file` is the only function that touches disk.
"""

import copy
import json
import os
import tempfile
from pathlib import Path

PROFILE = "desktop"
AGENT_RUNTIME = "claude-agent"
ORDER = ("inspect", "develop", "desktop")
FALLBACK = "inspect"  # what a list holding only "desktop" becomes when Full access is turned off

WARNING = ("Full access lets Claude run any command as you anywhere on this computer, "
           "with no approval.")


def _agent(config):
    runtimes = config.get("runtimes") if isinstance(config, dict) else None
    agent = runtimes.get(AGENT_RUNTIME) if isinstance(runtimes, dict) else None
    return agent if isinstance(agent, dict) else None


def _profile_lists(config):
    """Every project's `execution_profiles` list."""
    entries = config.get("projects")
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("execution_profiles"), list):
                yield entry


def status(config):
    """True when the claude-agent runtime and every project list "desktop"."""
    agent = _agent(config)
    if agent is None or PROFILE not in (agent.get("profiles") or []):
        return False
    entries = list(_profile_lists(config))
    return bool(entries) and all(PROFILE in entry["execution_profiles"] for entry in entries)


def _with(profiles, enabled):
    present = set(profiles)
    if enabled:
        present.add(PROFILE)
    else:
        present.discard(PROFILE)
        if not present:
            present.add(FALLBACK)  # never leave an empty list: the gateway rejects it
    known = [name for name in ORDER if name in present]
    return known + [name for name in profiles if name not in ORDER and name in present]


def apply(config, enabled):
    """Return a copy of `config` with "desktop" added to (or removed from) every profile list.

    Order stays inspect, develop, desktop; all other keys are left as they are. Raises
    ValueError when the config has no claude-agent runtime to switch.
    """
    if _agent(config) is None:
        raise ValueError("The config has no %s runtime, so Full access cannot be switched." % AGENT_RUNTIME)
    result = copy.deepcopy(config)
    agent = _agent(result)
    agent["profiles"] = _with(list(agent.get("profiles") or []), enabled)
    for entry in _profile_lists(result):
        entry["execution_profiles"] = _with(entry["execution_profiles"], enabled)
    return result


def read(path):
    """Parse the config; ValueError (with the path) when it is not a JSON object."""
    path = Path(path)
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ValueError("%s is not valid JSON (%s); fix it before switching Full access." % (path, error)) from None
    if not isinstance(config, dict):
        raise ValueError("%s does not hold a JSON object; fix it before switching Full access." % path)
    return config


def read_status(path):
    """Full access on/off for the file at `path`; False when it is missing or unreadable."""
    try:
        return status(read(path))
    except (OSError, ValueError):
        return False


def update_file(path, enabled):
    """Switch Full access in the config at `path`, writing atomically (0600). Returns True when it changed."""
    path = Path(path)
    config = read(path)
    updated = apply(config, enabled)
    if updated == config:
        return False
    text = json.dumps(updated, indent=2) + "\n"
    fd, temporary = tempfile.mkstemp(prefix=".%s." % path.name, suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return True
