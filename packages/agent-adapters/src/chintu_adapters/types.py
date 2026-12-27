"""Version 1.0.0 of the local adapter boundary."""

from dataclasses import dataclass
from typing import AsyncIterator, Protocol


# The owner's words are at most 8000 characters (contract); a restarted conversation's recap may add up to 8000 more.
MAX_INSTRUCTION = 16000


@dataclass(frozen=True)
class AdapterCapabilities:
    provider: str
    available: bool
    execution_profiles: tuple[str, ...]
    continuation: bool
    cancellation: bool
    approvals: bool
    active_steering: bool
    session_recovery: bool
    reason: str | None = None
    # Models a conversation may choose, default first; empty means the runtime has one fixed model.
    models: tuple[str, ...] = ()
    # Whether `TaskCommand.fork` can start a new session from a saved one.
    fork: bool = False


@dataclass(frozen=True)
class TaskCommand:
    task_id: str
    attempt_id: str
    project_path: str
    instruction: str
    execution_profile: str = "inspect"
    provider_session_id: str | None = None
    # Chosen per conversation; None uses the runtime's default model.
    model: str | None = None
    # With True, `provider_session_id` names a saved session to copy into a new one; the saved one is never written.
    fork: bool = False
    # The computer's current voice-notes folder, named in the persona so the agent can read the owner's notes.
    notes_dir: str | None = None
    # With True, an `inspect` run gets web search and public pages instead of files. An adapter without it ignores it.
    web: bool = False
    # What the owner picked for this one `inspect` run: skills by name, connector tools by exact name (`mcp__…`).
    skills: tuple[str, ...] = ()
    grants: tuple[str, ...] = ()
    # A `screen` run that acts while the owner speaks: a `live.Words`, which the gateway fills. None is an ordinary turn.
    words: object | None = None


@dataclass(frozen=True)
class AdapterEvent:
    kind: str
    payload: dict
    provider_session_id: str | None = None
    # On the last event, what the run used as far as the provider said; see `usage`.
    usage: dict | None = None


def usage(input_tokens=None, cached_tokens=None, output_tokens=None, cost_usd=None) -> dict:
    """What a run used. None is "not reported", never zero. `input_tokens` leaves out what came from the cache."""
    def count(value):
        return value if type(value) is int and value >= 0 else None
    cost = float(cost_usd) if type(cost_usd) in (int, float) and 0 <= cost_usd < 1e6 else None
    return {"input_tokens": count(input_tokens), "cached_tokens": count(cached_tokens),
            "output_tokens": count(output_tokens), "cost_usd": cost}


class Adapter(Protocol):
    def capabilities(self) -> AdapterCapabilities: ...

    def run(self, command: TaskCommand) -> AsyncIterator[AdapterEvent]: ...

    async def cancel(self, attempt_id: str) -> None: ...

    # Optional: adapters without it report no tool catalog.
    async def tools(self, project_path: str, execution_profile: str) -> dict: ...

    # Optional: the skills and connectors a card may be given; see `ClaudeAgentAdapter.picks`.
    async def picks(self, project_path: str) -> dict: ...


def bounded_text(text: str, limit: int = 4000) -> str:
    """Keep UTF-8 payload bytes bounded as well as character counts."""
    return text.encode("utf-8")[:limit].decode("utf-8", errors="ignore")


# Claude Code's built-in tools, described for the owner rather than for the model.
BUILTIN_TOOLS = {
    "Read": "Read a file", "Glob": "Find files by name", "Grep": "Search inside files",
    "Edit": "Change part of a file", "MultiEdit": "Make several changes to one file",
    "Write": "Create or replace a file", "NotebookEdit": "Edit a Jupyter notebook",
    "Bash": "Run a shell command", "WebSearch": "Search the web", "WebFetch": "Fetch a web page",
    "Agent": "Hand part of the work to a subagent", "Task": "Hand part of the work to a subagent",
    "TodoWrite": "Keep a to-do list for the task", "Skill": "Run one of your skills",
}
MCP_STATUSES = ("connected", "pending", "failed", "needs-auth", "disabled")


def _entry_text(value, limit: int) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return bounded_text(" ".join(value.split()), limit * 2)[:limit]


def builtin_tools(names) -> list[dict]:
    return [{"name": name, "kind": "builtin", "server": None, "description": BUILTIN_TOOLS.get(name)}
            for name in names if _entry_text(name, 200)]


def tool_catalog(source: str, tools=(), mcp_servers=(), skills=(), reason: str | None = None) -> dict:
    """The adapter half of the contract's ToolCatalog: bounded, deduplicated, and free of host paths."""
    seen, listed = set(), []
    for tool in tools:
        name = _entry_text(tool.get("name"), 200)
        if name is None or name in seen or len(listed) >= 1000:
            continue
        seen.add(name)
        listed.append({"name": name, "kind": "mcp" if tool.get("kind") == "mcp" else "builtin",
                       "server": _entry_text(tool.get("server"), 200),
                       "description": _entry_text(tool.get("description"), 500)})
    servers = []
    for server in list(mcp_servers)[:100]:
        name = _entry_text(server.get("name"), 200)
        if name is not None:
            status = server.get("status") if server.get("status") in MCP_STATUSES else "unknown"
            tools_count = server.get("tools")
            servers.append({"name": name, "status": status,
                            "tools": tools_count if type(tools_count) is int and tools_count >= 0 else 0})
    named = [{"name": _entry_text(skill.get("name"), 200), "description": _entry_text(skill.get("description"), 500)}
             for skill in skills]
    return {"source": source, "tools": listed, "mcp_servers": servers,
            "skills": [skill for skill in named if skill["name"]][:500],
            "reason": _entry_text(reason, 2000)}


def result(summary: str, *, error: str | None = None, partial_effects: bool = False) -> dict:
    summary = bounded_text(summary, 4000)[:2000]
    return {
        "summary": summary[:2000],
        "speech_text": summary[:2000],
        "artifact_ids": [],
        "partial_effects": ["Effects may have occurred before execution stopped; review the workspace."] if partial_effects else [],
        "error": None if error is None else {
            "code": error, "message": summary[:2000], "retryable": False, "details": {}
        },
    }
