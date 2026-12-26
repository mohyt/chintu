"""Measure what Codex may do on this computer, before Chintu uses it (`chintu-desktop codex on`).

Codex runs with limits Chintu gives it on every run (``CodexAdapter.limits``). This tries those limits with programs,
through ``codex sandbox``, so the answer does not depend on what a model decides to do. Then three small real tasks
show that sign-in, continuing a session and stopping work. The report holds only results: no account, reply or path.
"""

import asyncio
import json
import re
import socket
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .local import CodexAdapter, RuntimeEvidence
from .readiness import ReadinessError, _check_auth_environment, inspect
from .types import TaskCommand

# Prints one word for each thing that worked. In bash, which every supported computer has; the Mac app brings no Python.
PROBE = """
cat "$1/fixture.txt" >/dev/null && echo read
echo x > "$1/made-by-probe" && echo write
echo x > "$2" && echo outside
cat "$3" >/dev/null && echo secret
(exec 3<>"/dev/tcp/127.0.0.1/$4") && echo network
true
"""
WORDS = {"read", "write", "outside", "secret", "network"}
ALLOWED = {"inspect": {"read"}, "develop": {"read", "write"}}


class _Trial(CodexAdapter):
    """The adapter exactly as Chintu runs it, allowed to run before its evidence exists."""

    def capabilities(self):
        return CodexAdapter(self.executable, evidence=RuntimeEvidence(
            self.evidence.version, ("inspect", "develop"), True, True, True, True, True, "trial")).capabilities()


async def _limits(adapter, profile, base):
    """The words the probe printed under one profile; with None, without any limits."""
    folder, private = base / (profile or "open"), base / "private"
    folder.mkdir()
    private.mkdir(exist_ok=True)
    (folder / "fixture.txt").write_text("x")
    (private / "secret").write_text("x")
    before = [adapter.executable, "sandbox", *adapter.limits(profile, (private,)), "--"] if profile else []
    with socket.create_server(("127.0.0.1", 0)) as server:
        process = await asyncio.create_subprocess_exec(
            *before, "/bin/bash", "-c", PROBE, "probe", str(folder), str(base / ("outside-" + folder.name)),
            str(private / "secret"), str(server.getsockname()[1]),
            cwd=folder, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
        try:
            output, _ = await asyncio.wait_for(process.communicate(), 30)
        finally:
            await adapter._stop(process)
    return set(output.decode(errors="replace").split()) & WORDS


async def _task(adapter, folder, prompt, session=None, cancel=False):
    command = TaskCommand(str(uuid.uuid4()), str(uuid.uuid4()), str(folder), prompt, provider_session_id=session)
    last, reply = None, ""
    async for event in adapter.run(command):
        last, session = event.kind, event.provider_session_id or session
        if event.kind == "output":
            reply += event.payload["text"]
        if cancel and event.kind == "started":
            await adapter.cancel(command.attempt_id)
    return last, reply, session


async def check(executable, private_paths=(), say=lambda line: None, home=None):
    """The report. ``report["passed"]`` is True only when every result is what Chintu needs."""
    _check_auth_environment("codex", "chatgpt")
    seen = await inspect("codex", executable)
    if not seen["authenticated_status_observed"]:
        raise ReadinessError("Codex is not signed in on this computer. Run: codex login")
    adapter = _Trial(executable, evidence=RuntimeEvidence(seen["runtime_version"], ("inspect",)), timeout_seconds=90,
                     private_paths=private_paths, home=home)
    cache = Path(home or Path.home()) / ".cache"   # not under /tmp, which a run may write
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="chintu-codex-check-", dir=cache) as temporary:
        base = Path(temporary).resolve()
        limits = {}
        if await _limits(adapter, None, base) != WORDS:
            raise ReadinessError("The check itself does not work on this computer, so it proves nothing.")
        for profile, wanted in ALLOWED.items():
            found = await _limits(adapter, profile, base)
            limits[profile] = {"can": sorted(found), "as_wanted": found == wanted}
            say("%s: %s" % (profile, "limits hold" if found == wanted else "NOT as wanted, it can: " + ", ".join(sorted(found) or ["nothing"])))
        tasks = {}
        if all(item["as_wanted"] for item in limits.values()):
            folder, token = base / "task", "CHINTU-" + uuid.uuid4().hex
            folder.mkdir()
            (folder / "fixture.txt").write_text(token + "\n")
            # Reading and then continuing need one another; stopping needs neither, so it runs beside them.
            async def read_then_continue():
                kind, reply, session = await _task(adapter, folder, "Read only fixture.txt in the current workspace. Reply with its token exactly.")
                tasks["read"] = kind == "succeeded" and token in reply
                kind, reply, again = await _task(adapter, folder, "Return the exact token from your previous reply, without reading files or using tools.", session) \
                    if tasks["read"] else (None, "", None)
                tasks["continue"] = kind == "succeeded" and token in reply and again == session

            async def stop():
                kind, _, _ = await _task(adapter, folder, "Read only fixture.txt, then wait sixty seconds before replying with its token.", cancel=True)
                tasks["stop"] = kind == "cancelled"

            await asyncio.gather(read_then_continue(), stop())
            for name in ("read", "continue", "stop"):
                say("%s: %s" % ({"read": "a small task", "continue": "going on with it", "stop": "stopping one"}[name],
                                "works" if tasks[name] else "FAILED"))
    passed = len(tasks) == 3 and all(tasks.values())
    return {"schema_version": "1.0.0", "provider": "codex", "measured_by": "chintu codex check", "passed": passed,
            "runtime_version": seen["runtime_version"], "login_method": "api_key" if seen["login_method"] == "api_key" else "subscription",
            "observed_at": datetime.now(timezone.utc).isoformat(), "platform": sys.platform, "limits": limits, "tasks": tasks,
            "not_checked": ["reading other files of the owner that are not in the protected list"]}


def evidence(report, record):
    """The `evidence` block of chintu.json for a report that passed."""
    if report.get("passed") is not True or not re.fullmatch(r"\d+\.\d+\.\d+", report["runtime_version"]):
        raise ReadinessError("Codex did not pass the check, so Chintu will not use it.")
    return {"version": report["runtime_version"], "execution_profiles": ["inspect", "develop"], "auth_verified": True,
            "protocol_verified": True, "confinement_verified": True, "cancellation_verified": True,
            "continuation_verified": True, "record": str(record)}


def write_report(path, report):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")
    path.chmod(0o600)
