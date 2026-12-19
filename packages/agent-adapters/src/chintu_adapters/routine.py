"""One unattended agent run for a scheduled job: the `routine` profile (docs/13-ataria.md).

A routine has no owner watching, and it reads mail, chat and web pages written by other people,
so what it can do is decided here and never by the prompt:

- it writes Markdown files inside the job's own folders only;
- it reads those folders and the ones the job names;
- connector (MCP) tools are limited to the job's connectors, and to tools that only read;
- it searches the web only when the job allows it, never in a job that has connectors;
- there is no shell for Claude, and Codex's shell runs in its sandbox without network.

Claude Code is held to this by a PreToolUse hook, which decides every tool call. Codex has no such
hook here: its sandbox limits writes to the job's folders, and its own settings switch off connector
tools marked as destructive or open-world. `--strict-config` makes Codex refuse to start when it does
not know one of those settings. Two limits remain for Codex: its sandbox does not restrict which
files it can *read*, and the connector switch depends on how each connector labels its tools.
"""

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
import importlib
import json
from pathlib import Path
import re
import shutil

READ_FILE_TOOLS = {"Read": ("file_path",), "Glob": ("path",), "Grep": ("path",)}
WRITE_FILE_TOOLS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path"}
READ_WORDS = {"get", "list", "search", "read", "fetch", "find", "query", "lookup", "view", "info", "describe"}
WRITE_WORDS = {
    "accept", "add", "append", "apply", "approve", "archive", "assign", "authenticate", "batch", "cancel", "clear",
    "close", "comment", "complete", "copy", "create", "decline", "delete", "draft", "edit", "execute", "forward",
    "import", "insert", "invite", "join", "label", "leave", "link", "mark", "merge", "modify", "move", "mute", "patch",
    "pin", "post", "publish", "put", "react", "rename", "remove", "reopen", "reply", "request", "resolve", "respond",
    "restore", "rsvp", "run", "save", "schedule", "send", "set", "share", "snooze", "star", "submit", "subscribe",
    "transition", "trash", "unlabel", "unarchive", "unstar", "update", "upload", "write",
}
_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
MAX_OUTPUT_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class RoutineSpec:
    agent: str                              # "claude" | "codex"
    prompt: str
    cwd: Path                               # the job's folder; always writable
    write: tuple[Path, ...] = ()
    read: tuple[Path, ...] = ()
    connectors: tuple[str, ...] = ()        # words an MCP server's name must contain, such as "gmail"
    web_search: bool = False
    model: str | None = None
    timeout_seconds: float = 1800
    executable: str | None = None

    def __post_init__(self):
        if self.agent not in ("claude", "codex"):
            raise ValueError(f"Unknown agent: {self.agent}")
        if self.web_search and self.connectors:
            raise ValueError("A job with connectors cannot also search the web.")

    def writable(self):
        return (self.cwd, *self.write)

    def readable(self):
        return (*self.writable(), *self.read)


@dataclass
class RoutineOutcome:
    text: str = ""
    error: str | None = None
    refused: list[str] = field(default_factory=list)


def _words(name):
    return {word.lower() for word in _WORDS.findall(name)}


def connector_allowed(name: str, connectors) -> bool:
    """`mcp__<server>__<tool>`: the server is one of the job's, and the tool's name says it only reads."""
    parts = name.split("__", 2)
    if len(parts) != 3 or parts[0] != "mcp":
        return False
    server = re.sub(r"[^a-z0-9]", "", parts[1].lower())
    if not any(re.sub(r"[^a-z0-9]", "", c.lower()) in server for c in connectors):
        return False
    words = _words(parts[2])
    return bool(words & READ_WORDS) and not words & WRITE_WORDS


def _within(value, cwd, roots):
    if not isinstance(value, str) or not value.strip() or "\x00" in value or value.startswith("~"):
        return False
    path = Path(value)
    try:
        resolved = (path if path.is_absolute() else Path(cwd) / path).resolve()
        return any(resolved == root or resolved.is_relative_to(root) for root in (Path(r).resolve() for r in roots))
    except (OSError, RuntimeError, ValueError):
        return False


def decide(spec: RoutineSpec, tool: str, tool_input) -> tuple[bool, str]:
    """(allowed, reason) for one Claude Code tool call."""
    if not isinstance(tool_input, dict):
        return False, "Malformed tool call."
    if tool in READ_FILE_TOOLS:
        for key in READ_FILE_TOOLS[tool]:
            value = tool_input.get(key)
            if value is None and key == "path":
                continue
            if not _within(value, spec.cwd, spec.readable()):
                return False, "This job may not read outside its folders."
        pattern = tool_input.get("pattern")
        if tool == "Glob" and isinstance(pattern, str) and (pattern.startswith(("/", "~")) or ".." in Path(pattern).parts):
            return False, "Use a pattern relative to `path`."
        return True, "Inside the job's folders."
    if tool in WRITE_FILE_TOOLS:
        value = tool_input.get(WRITE_FILE_TOOLS[tool])
        if _within(value, spec.cwd, spec.writable()) and str(value).endswith(".md"):
            return True, "A Markdown file in the job's folder."
        return False, "This job may only write Markdown files in its own folder."
    if tool == "WebSearch" and spec.web_search:
        return True, "The job may search the web."
    if tool.startswith("mcp__") and connector_allowed(tool, spec.connectors):
        return True, "A read-only connector tool."
    return False, "Scheduled jobs do not have this tool."


def _hook(spec, refused):
    async def pre_tool_use(input_data, tool_use_id, context):
        data = input_data if isinstance(input_data, dict) else {}
        name = str(data.get("tool_name", ""))
        allowed, reason = decide(spec, name, data.get("tool_input", {}))
        if not allowed and len(refused) < 20:
            refused.append(name[:100] or "tool")
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                       "permissionDecision": "allow" if allowed else "deny",
                                       "permissionDecisionReason": reason}}
    return pre_tool_use


def claude_options(spec, sdk, refused):
    """Connectors come from the owner's Claude login and settings, loaded only for jobs that use them."""
    tools = [*READ_FILE_TOOLS, *WRITE_FILE_TOOLS] + (["WebSearch"] if spec.web_search else [])

    async def deny(tool_name, tool_input, context):
        return sdk.PermissionResultDeny(message="Scheduled jobs run without approvals.")

    options = dict(
        cwd=str(spec.cwd), add_dirs=[str(p) for p in spec.readable()[1:]], tools=tools, allowed_tools=[],
        permission_mode="dontAsk", setting_sources=["user"] if spec.connectors else [],
        hooks={"PreToolUse": [sdk.HookMatcher(hooks=[_hook(spec, refused)])]}, can_use_tool=deny,
    )
    if not spec.connectors:
        options["strict_mcp_config"] = True
    if spec.model:
        options["model"] = spec.model
    if spec.executable or shutil.which("claude"):
        options["cli_path"] = spec.executable or shutil.which("claude")
    return sdk.ClaudeAgentOptions(**options)


async def _claude(spec, sdk):
    sdk = sdk or importlib.import_module("claude_agent_sdk")
    outcome = RoutineOutcome()
    client = sdk.ClaudeSDKClient(options=claude_options(spec, sdk, outcome.refused))
    try:
        await client.connect()
        await client.query(spec.prompt)
        async for message in client.receive_response():
            if isinstance(message, sdk.ResultMessage):
                outcome.text = message.result if isinstance(message.result, str) else ""
                if message.is_error or message.subtype != "success":
                    outcome.error = f"Claude reported {message.subtype}"
                return outcome
        outcome.error = "Claude ended without a result"
    finally:
        with suppress(Exception):
            await asyncio.wait_for(client.disconnect(), 10)
    return outcome


def codex_argv(spec: RoutineSpec) -> list[str]:
    argv = [spec.executable or "codex", "exec", "--strict-config", "--ignore-user-config", "--ignore-rules",
            "--skip-git-repo-check", "--ephemeral", "--json", "--sandbox", "workspace-write", "--cd", str(spec.cwd),
            "-c", 'approval_policy="never"',
            "-c", "sandbox_workspace_write.network_access=false",
            "-c", 'web_search="%s"' % ("cached" if spec.web_search else "disabled"),
            "-c", "apps._default.destructive_enabled=false", "-c", "apps._default.open_world_enabled=false"]
    if not spec.connectors:
        argv += ["--disable", "apps"]
    for path in spec.write:
        argv += ["--add-dir", str(path)]
    if spec.model:
        argv += ["--model", spec.model]
    return argv + ["-"]


async def _codex(spec):
    outcome = RoutineOutcome()
    process = await asyncio.create_subprocess_exec(
        *codex_argv(spec), cwd=str(spec.cwd), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=MAX_OUTPUT_BYTES)
    try:
        process.stdin.write(spec.prompt.encode("utf-8"))
        await process.stdin.drain()
        process.stdin.close()
        finished, total = False, 0
        while line := await process.stdout.readline():
            total += len(line)
            if total > MAX_OUTPUT_BYTES:
                outcome.error = "Codex wrote too much output"
                return outcome
            try:
                record = json.loads(line)
            except ValueError:
                continue
            kind = record.get("type") if isinstance(record, dict) else None
            item = record.get("item") if kind == "item.completed" else None
            if isinstance(item, dict) and item.get("type") == "agent_message":
                outcome.text = str(item.get("text") or "")
            elif kind == "turn.completed":
                finished = True
            elif kind in ("turn.failed", "error"):
                outcome.error = "Codex reported a failure"
        await process.wait()
        if not finished and outcome.error is None:
            outcome.error = f"Codex stopped with exit code {process.returncode}"
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
    return outcome


async def run_async(spec: RoutineSpec, sdk=None) -> RoutineOutcome:
    try:
        return await asyncio.wait_for(_claude(spec, sdk) if spec.agent == "claude" else _codex(spec), spec.timeout_seconds)
    except asyncio.TimeoutError:
        return RoutineOutcome(error=f"Stopped after {int(spec.timeout_seconds // 60)} minutes")
    except ImportError:
        return RoutineOutcome(error="The claude-agent-sdk package is not installed")
    except Exception as error:
        # Provider messages can quote mail or file content, so only the kind of failure is kept.
        return RoutineOutcome(error=f"Could not run {spec.agent} ({type(error).__name__})")


def run(spec: RoutineSpec) -> RoutineOutcome:
    return asyncio.run(run_async(spec))
