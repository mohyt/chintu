"""Bounded JSONL subprocess integration. Real runtimes are disabled by default.

Evidence is an operator record of compatibility tests, not a sandbox switch.
The gateway must only supply evidence from a reviewed local configuration.
"""

import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import signal
from typing import AsyncIterator
import uuid

from .confinement import SECRET_PLACES
from .types import MAX_INSTRUCTION, AdapterCapabilities, AdapterEvent, TaskCommand, bounded_text, result, usage


@dataclass(frozen=True)
class RuntimeEvidence:
    version: str
    execution_profiles: tuple[str, ...]
    auth_verified: bool = False
    protocol_verified: bool = False
    confinement_verified: bool = False
    cancellation_verified: bool = False
    continuation_verified: bool = False
    record: str = ""


class ProtocolError(Exception):
    pass


class VersionChanged(ProtocolError):
    """The runtime was updated since its limits were checked."""


class LocalAdapter:
    provider = ""
    required_flags: tuple[str, ...] = ()
    # Whether `TaskCommand.fork` can start a new session from a saved one; checked by a probe before each fork.
    supports_fork = False
    line_bytes = 65536

    def __init__(self, executable: str | None = None, *, evidence: RuntimeEvidence | None = None,
                 timeout_seconds: float = 600, stop_seconds: float = 2,
                 max_output_bytes: int = 2 * 1024 * 1024, models: tuple[str, ...] = ()) -> None:
        self.executable = executable or self.provider
        self.evidence = evidence
        self.timeout_seconds = timeout_seconds
        self.stop_seconds = stop_seconds
        self.max_output_bytes = max_output_bytes
        # Models a conversation may choose, the default first; empty means the runtime's own default only.
        self.models = tuple(models)
        self._processes: dict[str, asyncio.subprocess.Process] = {}
        self._cancelled: set[str] = set()
        self._active: set[str] = set()

    def capabilities(self) -> AdapterCapabilities:
        evidence = self.evidence
        ready = bool(os.name == "posix" and shutil.which(self.executable) and evidence
                     and evidence.version and evidence.record
                     and evidence.execution_profiles
                     and set(evidence.execution_profiles) <= {"inspect", "develop"}
                     and evidence.auth_verified and evidence.protocol_verified
                     and evidence.confinement_verified and evidence.cancellation_verified)
        continuation = bool(ready and evidence.continuation_verified)
        return AdapterCapabilities(
            self.provider, ready, evidence.execution_profiles if ready else (),
            continuation, ready, False, False, False,
            None if ready else "Disabled: pinned runtime, authentication, protocol, confinement and cancellation evidence required.",
            fork=continuation and self.supports_fork, models=self.models if ready else (),
        )

    async def _capture_probe(self, *args: str) -> str:
        process = await asyncio.create_subprocess_exec(
            self.executable, *args, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
        )
        try:
            async with asyncio.timeout(5):
                output = b""
                while chunk := await process.stdout.read(65537):   # one read returns only what has arrived
                    output += chunk
                    if len(output) > 65536:
                        raise ProtocolError("Runtime probe output limit exceeded.")
                await process.wait()
                if process.returncode != 0:
                    raise ProtocolError("Runtime probe failed.")
                return output.decode("utf-8", errors="strict")
        finally:
            await self._stop(process)

    async def _validate_runtime(self) -> None:
        version = await self._capture_probe("--version")
        match = re.search(r"\b\d+\.\d+\.\d+\b", version)
        if match is None or match.group() != self.evidence.version:
            raise VersionChanged("Pinned runtime version mismatch.")
        help_text = await self._capture_probe(*self.help_args())
        if any(flag not in help_text for flag in self.required_flags):
            raise ProtocolError("Required runtime protocol flags unavailable.")
        if self.evidence.continuation_verified and self.provider == "codex":
            resume_help = await self._capture_probe("exec", "resume", "--help")
            if "SESSION_ID" not in resume_help or "--json" not in resume_help:
                raise ProtocolError("Required continuation protocol unavailable.")

    async def _validate_fork(self) -> None:
        fork_help = await self._capture_probe("exec", "fork", "--help")
        if "SESSION_ID" not in fork_help:
            raise ProtocolError("Required fork protocol unavailable.")

    def help_args(self) -> tuple[str, ...]:
        return ("--help",)

    def argv(self, command: TaskCommand) -> list[str]:
        raise NotImplementedError

    def normalize(self, record: dict) -> tuple[list[AdapterEvent], str | None]:
        raise NotImplementedError

    async def _stop(self, process: asyncio.subprocess.Process) -> None:
        # A new POSIX process group prevents signalling unrelated gateway jobs.
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            await self._wait_for_exit(process, self.stop_seconds)
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        if not await self._wait_for_exit(process, max(1, self.stop_seconds)):
            raise RuntimeError("Provider process stop could not be confirmed.")

    @staticmethod
    async def _wait_for_exit(process: asyncio.subprocess.Process, timeout: float) -> bool:
        # process.wait() can remain blocked by full PIPE buffers when the event
        # consumer is paused. The child watcher reaps and sets returncode first.
        deadline = asyncio.get_running_loop().time() + timeout
        while process.returncode is None and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.01)
        return process.returncode is not None

    async def cancel(self, attempt_id: str) -> None:
        if attempt_id not in self._active:
            return
        self._cancelled.add(attempt_id)
        process = self._processes.get(attempt_id)
        if process is not None and process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGINT)
            except ProcessLookupError:
                pass
            # Reap and escalate here even when the stream consumer is paused.
            if not await self._wait_for_exit(process, self.stop_seconds):
                await self._stop(process)

    async def run(self, command: TaskCommand) -> AsyncIterator[AdapterEvent]:
        caps = self.capabilities()
        if not caps.available or command.execution_profile not in caps.execution_profiles:
            yield AdapterEvent("failed", result("Provider or execution profile unavailable.", error="unsupported_capability"))
            return
        if command.provider_session_id and not caps.continuation:
            yield AdapterEvent("failed", result("Continuation unavailable.", error="unsupported_capability"))
            return
        if command.provider_session_id:
            try:
                uuid.UUID(command.provider_session_id)
            except (ValueError, AttributeError):
                yield AdapterEvent("failed", result("Invalid provider session identifier.", error="invalid_request"))
                return
        if command.model is not None and command.model not in self.models:
            yield AdapterEvent("failed", result("Model is not enabled for this runtime.", error="unsupported_capability"))
            return
        if command.fork and (not caps.fork or not command.provider_session_id):
            yield AdapterEvent("failed", result("Forking a saved session is unavailable.", error="unsupported_capability"))
            return
        if not command.instruction or len(command.instruction) > MAX_INSTRUCTION or "\x00" in command.instruction:
            yield AdapterEvent("failed", result("Invalid instruction.", error="invalid_request"))
            return
        if command.attempt_id in self._active:
            yield AdapterEvent("failed", result("Attempt already running.", error="invalid_state"))
            return
        self._active.add(command.attempt_id)
        process = None
        stderr_task = None
        # A fork's session is the new one the provider reports, never the saved one it copies.
        session = None if command.fork else command.provider_session_id
        terminal = None
        started = False
        summary = ""
        try:
            # A timeout context must never span a yield: it would cancel the
            # consumer while it persists an event or awaits another operation.
            async def within(awaitable):
                remaining = max(0, deadline - asyncio.get_running_loop().time())
                return await asyncio.wait_for(awaitable, remaining)

            # The probes have their own five-second limits; the run's time limit starts once they pass,
            # so it measures the task, not how long the runtime takes to print its help.
            await self._validate_runtime()
            if command.fork:
                await self._validate_fork()
            deadline = asyncio.get_running_loop().time() + self.timeout_seconds
            if command.attempt_id in self._cancelled:
                yield AdapterEvent("cancelled", result("Cancelled before provider launch."), session)
                return
            project = Path(command.project_path).resolve(strict=True)
            if not project.is_dir():
                raise ProtocolError("Registered project directory unavailable.")
            process = await within(asyncio.create_subprocess_exec(
                *self.argv(command), cwd=str(project),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, start_new_session=True, limit=self.line_bytes,
            ))
            self._processes[command.attempt_id] = process

            async def drain_stderr() -> int:
                count = 0
                while chunk := await process.stderr.read(8192):
                    count += len(chunk)
                    if count > self.max_output_bytes:
                        await self._stop(process)
                        return count
                return count

            stderr_task = asyncio.create_task(drain_stderr())
            # Prompt never appears in argv; leading '-' and shell syntax remain data.
            process.stdin.write(command.instruction.encode("utf-8"))
            await within(process.stdin.drain())
            process.stdin.close()
            total = 0
            while line := await within(process.stdout.readline()):
                total += len(line)
                if total > self.max_output_bytes:
                    raise ProtocolError("Provider output limit exceeded.")
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise ProtocolError("Malformed provider record.")
                events, reported_session = self.normalize(record)
                if reported_session:
                    uuid.UUID(reported_session)
                    if session and session != reported_session:
                        raise ProtocolError("Provider session changed unexpectedly.")
                    session = reported_session
                for event in events:
                    if event.kind == "started":
                        if started or not session:
                            raise ProtocolError("Invalid provider start event.")
                        started = True
                    elif not started:
                        raise ProtocolError("Provider event before session start.")
                    if terminal is not None:
                        raise ProtocolError("Provider event after terminal result.")
                    if event.kind in ("succeeded", "failed"):
                        terminal = event
                    else:
                        if event.kind == "output":
                            summary = (summary + event.payload["text"])[-4000:]
                        yield AdapterEvent(event.kind, event.payload, session)
            await within(process.wait())
            stderr_count = await within(stderr_task)
            await self._stop(process)
            if command.attempt_id in self._cancelled:
                yield AdapterEvent("cancelled", result("Provider execution stopped after cancellation.", partial_effects=True), session)
            elif stderr_count > self.max_output_bytes:
                raise ProtocolError("Provider stderr output limit exceeded.")
            elif terminal is None or (process.returncode != 0 and terminal.kind == "succeeded"):
                yield AdapterEvent("interrupted", result("Provider process ended without a confirmed outcome.", error="process_lost", partial_effects=True), session)
            else:
                payload = terminal.payload or result(summary or "Provider finished.")
                yield AdapterEvent(terminal.kind, payload, session, terminal.usage)
        except VersionChanged:
            yield AdapterEvent("failed", result("%s was updated on this computer, so Chintu must check its limits again. "
                                                "Run there: chintu-desktop %s on" % (self.provider.capitalize(), self.provider),
                                                error="runtime_error"), session)
        except (ProtocolError, ValueError, KeyError, TypeError, AttributeError, RecursionError, UnicodeError, OSError,
                asyncio.TimeoutError, ConnectionError):
            if process is not None:
                await self._stop(process)
            if command.attempt_id in self._cancelled:
                yield AdapterEvent("cancelled", result("Provider execution stopped after cancellation.", partial_effects=process is not None), session)
            else:
                yield AdapterEvent("interrupted" if process else "failed",
                                   result("Provider compatibility, protocol or execution check failed.", error="runtime_error", partial_effects=process is not None), session)
        finally:
            if process is not None:
                await self._stop(process)
            if stderr_task is not None:
                stderr_task.cancel()
                await asyncio.gather(stderr_task, return_exceptions=True)
            self._processes.pop(command.attempt_id, None)
            self._cancelled.discard(command.attempt_id)
            self._active.discard(command.attempt_id)


class CodexAdapter(LocalAdapter):
    provider = "codex"
    supports_fork = True
    required_flags = ("--json", "--sandbox", "--ignore-user-config", "--ignore-rules")
    # Codex loads these even when it ignores the owner's settings. The owner's connected accounts are not for a run
    # that is meant to stay in one folder, and subagents would run outside what Chintu counts.
    CLOSED = ("apps", "plugins", "remote_plugin", "hooks", "multi_agent", "browser_use", "browser_use_external",
              "in_app_browser", "image_generation", "memories")

    def __init__(self, *args, private_paths=(), home=None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        home = Path(home or Path.home())
        self.private_paths = tuple(dict.fromkeys(
            [str(home / place) for place in (*SECRET_PLACES, ".codex")] + [str(Path(p)) for p in private_paths]))

    def limits(self, profile, private=()) -> list[str]:
        """What a run may reach, as `-c` settings: the folder, no network, and none of the protected places."""
        files = {":root": "read", ":workspace_roots": {".": "write" if profile == "develop" else "read"}}
        if profile == "develop":
            files[":slash_tmp"] = "write"   # tests and compilers need a temporary folder
        # Codex cannot close a place inside one that is already closed, so only the outermost are named.
        places = {os.path.realpath(place) for place in (*self.private_paths, *private)}
        files.update({place: "deny" for place in sorted(places) if not any(str(up) in places for up in Path(place).parents)})

        def toml(value):
            return json.dumps(value, ensure_ascii=False) if isinstance(value, str) else \
                "{" + ",".join(json.dumps(k, ensure_ascii=False) + "=" + toml(v) for k, v in value.items()) + "}"
        return ["-c", 'default_permissions="chintu"', "-c", "permissions.chintu.filesystem=" + toml(files),
                "-c", "permissions.chintu.network.enabled=false"]

    def help_args(self) -> tuple[str, ...]:
        return ("exec", "--help")

    def argv(self, command: TaskCommand) -> list[str]:
        args = [self.executable, "exec", "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
                *self.limits(command.execution_profile), *(f"--disable={name}" for name in self.CLOSED),
                "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check", "--json"]
        if command.model is not None:
            args += ["--model", command.model]
        if command.provider_session_id and command.fork:
            # `codex exec fork` copies the saved session into a new one; the original rollout is not written.
            args += ["fork", command.provider_session_id, "-"]
        elif command.provider_session_id:
            args += ["resume", command.provider_session_id, "-"]
        else:
            args += ["-"]
        return args

    def normalize(self, record: dict) -> tuple[list[AdapterEvent], str | None]:
        kind = record.get("type")
        if kind == "thread.started":
            return [AdapterEvent("started", {})], record["thread_id"]
        if kind == "item.completed":
            item = record["item"]
            if item.get("type") == "agent_message":
                text = item["text"]
                if not isinstance(text, str):
                    raise ProtocolError("Invalid agent text.")
                return [AdapterEvent("output", {"text": bounded_text(text)})], None
            if item.get("type") == "command_execution" and isinstance(item.get("command"), str):
                return [AdapterEvent("progress", {"text": bounded_text("Running: " + " ".join(item["command"].split()), 200)})], None
            if item.get("type") != "reasoning":
                return [AdapterEvent("progress", {"text": "Provider completed an operation."})], None
        if kind == "turn.completed":
            used = record.get("usage") if isinstance(record.get("usage"), dict) else {}
            whole, cached = used.get("input_tokens"), used.get("cached_input_tokens")
            fresh = max(0, whole - cached) if type(whole) is int and type(cached) is int else whole
            # Codex counts the whole session so far, not this turn; the gateway takes off what it already knows.
            return [AdapterEvent("succeeded", {}, usage={
                **usage(fresh, cached, used.get("output_tokens")), "session_total": True})], None
        if kind == "turn.failed":
            return [AdapterEvent("failed", result("Provider reported task failure.", error="provider_failure", partial_effects=True))], None
        if kind == "error":
            raise ProtocolError("Provider protocol error.")
        return [], None


class ClaudeAdapter(LocalAdapter):
    provider = "claude"
    required_flags = ("--output-format", "--restricted", "--permission-prompts", "--safe-mode", "--resume", "--tools")

    def argv(self, command: TaskCommand) -> list[str]:
        tools = "Read,Glob,Grep" if command.execution_profile == "inspect" else "Read,Glob,Grep,Edit,Write,Bash"
        args = [self.executable, "--print", "--output-format", "stream-json", "--verbose",
                "--restricted", "--safe-mode", "--permission-prompts", "none",
                "--permission-mode", "dontAsk", "--tools", tools, "--disallowedTools", "mcp__*"]
        if command.provider_session_id:
            args += ["--resume", command.provider_session_id]
        return args

    def normalize(self, record: dict) -> tuple[list[AdapterEvent], str | None]:
        kind = record.get("type")
        if kind == "system" and record.get("subtype") == "init":
            return [AdapterEvent("started", {})], record["session_id"]
        if kind == "system" and record.get("subtype") == "permission_denied":
            raise ProtocolError("Provider requires unsupported approval.")
        if kind == "assistant" and not record.get("parent_tool_use_id"):
            events = []
            for block in record["message"]["content"]:
                if block.get("type") == "text":
                    if not isinstance(block.get("text"), str):
                        raise ProtocolError("Invalid assistant text.")
                    events.append(AdapterEvent("output", {"text": bounded_text(block["text"])}))
            return events, None
        if kind == "result":
            if record.get("permission_denials"):
                return [AdapterEvent("failed", result("Provider requires unsupported approval.", error="unsupported_capability", partial_effects=True))], record.get("session_id")
            if record.get("is_error") is True:
                return [AdapterEvent("failed", result("Provider reported task failure.", error="provider_failure", partial_effects=True))], record.get("session_id")
            if record.get("subtype") != "success" or record.get("is_error") is not False or not isinstance(record.get("result"), str):
                raise ProtocolError("Malformed provider result.")
            return [AdapterEvent("succeeded", result(record["result"]))], record.get("session_id")
        return [], None
