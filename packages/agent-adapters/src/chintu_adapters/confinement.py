"""Workspace confinement for the Claude Agent SDK profiles, enforced by a PreToolUse hook.

The SDK evaluates hooks before deny rules, permission modes, ``allowed_tools`` and
``can_use_tool``; a hook ``deny`` is final in every mode and a hook ``allow`` skips the
mode and allow-rule steps. Because bare ``allowed_tools`` entries auto-approve a whole
tool before any callback runs, the ``inspect`` and ``develop`` profiles register no
bare allows at all: every tool call is decided here.

What the hook guarantees:

- File tools (Read, Glob, Grep, Edit, Write, MultiEdit, NotebookEdit) only touch paths
  that resolve, after following symlinks and ``..``, inside the registered workspace.
  Read, Glob and Grep may also use the ``read_roots`` of the guard (the voice notes).
- Protected places (``Guard``) are refused even inside the workspace, so a workspace that
  is the whole home folder does not hand over keys, sign-ins or Chintu's own settings.
- Bash (``develop`` only) is refused when the command text contains an absolute path
  outside the workspace, ``~``, ``..``, ``$HOME``, ``sudo``/``su``/``doas``, a
  ``curl``/``wget`` piped into an interpreter, or a ``cd``/``pushd`` that leaves the
  workspace. Any tool the profile does not list is refused.

That text check alone is not a boundary, so Claude Code also runs every command in its
operating-system sandbox (``sandbox_settings``: Seatbelt on macOS, bubblewrap on Linux):
writes stay in the workspace, protected places cannot be read by any program, and the
network is closed except for the domains the owner listed. Where that sandbox cannot run,
the adapter offers no Bash at all.

What remains: a command may still read other files on the computer that are not protected.
The owner's own Claude settings are loaded, and a sandbox exception there applies here too.
"""

from dataclasses import dataclass
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

FILE_TOOLS = {
    "Read": ("file_path",), "Edit": ("file_path",), "Write": ("file_path",),
    "MultiEdit": ("file_path",), "NotebookEdit": ("notebook_path",),
    "Glob": ("path", "pattern"), "Grep": ("path",),
}
READ_TOOLS = ("Read", "Glob", "Grep")
WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
PROFILE_TOOLS = {
    "inspect": READ_TOOLS,
    "develop": READ_TOOLS + WRITE_TOOLS + ("Bash",),
}
# Chintu's own in-process tool: it only hands a card request to the gateway, touches no file and runs no command.
CARD_TOOL = "mcp__chintu__create_card"
APP_TOOL = "mcp__chintu__app_action"

_HTTP_URL = re.compile(r"https?://[^\s'\"]*")
_ABSOLUTE = re.compile(r"(?:^|[\s=:'\"(<>|;&,])(/[^\s'\"<>|;&)]*)")
_PIPED_FETCH = re.compile(r"\b(?:curl|wget)\b.*\|\s*(?:sudo\s+)?(?:sh|bash|zsh|dash|ksh|fish|python[0-9.]*|perl|ruby|node)\b", re.S)
_ESCALATION = {"sudo", "su", "doas"}
_HOME_VARIABLE = re.compile(r"\$\{?HOME\b")


# Relative to the home folder. Keys, sign-ins and private stores: neither read nor written.
SECRET_PLACES = (
    ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".password-store", ".netrc", ".git-credentials", ".npmrc",
    ".pypirc", ".claude.json", ".claude/.credentials.json", ".codex/auth.json", ".config/gh", ".config/gcloud",
    ".config/op", ".config/google-chrome", ".config/chromium", ".config/BraveSoftware", ".mozilla",
    ".local/share/keyrings", ".bash_history", ".zsh_history",
    "Library/Keychains", "Library/Cookies", "Library/Messages", "Library/Mail", "Library/Safari",
    "Library/Application Support/Google/Chrome", "Library/Application Support/BraveSoftware",
    "Library/Application Support/Firefox",
)
# Read, but not written: files that run by themselves later, or that decide what an agent may do.
STARTUP_PLACES = (
    ".zshrc", ".zshenv", ".zprofile", ".zlogin", ".bashrc", ".bash_profile", ".bash_login", ".profile", ".config/fish",
    ".gitconfig", ".config/git", ".local/bin", ".claude", ".codex", ".config/chintu", ".config/ataria",
    ".config/systemd", ".config/autostart", ".local/share/applications", "Library/LaunchAgents",
)


@dataclass(frozen=True)
class Guard:
    """Places refused even inside the workspace, and folders readable outside it."""

    secret: tuple[Path, ...] = ()
    startup: tuple[Path, ...] = ()
    read_roots: tuple[Path, ...] = ()


def guard_for(home: Path, private=(), read_roots=()) -> Guard:
    """The guard for an owner's home folder; ``private`` adds places such as Chintu's own files."""
    home = Path(home)
    secret = [home / place for place in SECRET_PLACES] + [Path(place) for place in private]
    return Guard(tuple(secret), tuple(home / place for place in STARTUP_PLACES), tuple(Path(root) for root in read_roots))


def _folded(path: Path) -> tuple[str, ...]:
    # macOS file names ignore case by default, so `.SSH` is `.ssh`; comparing that way is safe everywhere.
    return tuple(part.casefold() for part in path.parts)


def _protected(candidate: Path, places) -> bool:
    """Whether ``candidate``, as written or with links followed, is one of ``places`` or lies inside one."""
    try:
        seen = {_folded(candidate), _folded(candidate.resolve())}
        closed = {_folded(place) for place in places} | {_folded(place.resolve()) for place in places}
    except (OSError, RuntimeError, ValueError):
        return True
    return any(path[:len(place)] == place for path in seen for place in closed)


def _runs_later(candidate: Path) -> bool:
    """Files inside a project that a later git or agent run would obey."""
    parts = _folded(candidate)
    return ".git" in parts or ".claude" in parts or parts[-1:] == (".mcp.json",)


def sandbox_available(platform=None, which=shutil.which, run=subprocess.run) -> bool:
    """Whether Claude Code's sandbox can work here: built in on macOS, bubblewrap and socat on Linux.

    Claude makes a second user namespace inside bubblewrap's. Ubuntu's AppArmor profile for bubblewrap
    refuses that one, and then every command fails, so Linux is tried and not only looked up.
    """
    platform = platform or sys.platform
    if platform == "darwin":
        return True
    if not platform.startswith("linux") or not all(which(tool) for tool in ("bwrap", "socat", "unshare")):
        return False
    probe = ["bwrap", "--ro-bind", "/", "/", "--unshare-user", "--unshare-pid", "--proc", "/proc", "unshare", "-U", "-r", "true"]
    try:
        return run(probe, stdin=subprocess.DEVNULL, capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def sandbox_settings(guard: Guard, domains=()) -> dict:
    """Claude Code settings for a confined profile: deny rules for its file tools, and the sandbox for commands.

    A rule's absolute path starts with two slashes. The rules also keep Glob and Grep from listing
    protected files under a folder the hook allowed.
    """
    def rules(tool, places):
        return [rule for place in places for rule in (f"{tool}(/{place})", f"{tool}(/{place}/**)")]

    def both(places):
        """Each place and, when it is a link (as dotfile managers make), what it points to."""
        return list(dict.fromkeys(str(path) for place in places for path in (place, Path(os.path.realpath(place)))))

    secret, startup = both(guard.secret), both(guard.startup)
    return {
        "permissions": {"deny": rules("Read", secret) + rules("Edit", secret + startup)},
        "sandbox": {
            "enabled": True, "failIfUnavailable": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False,
            "filesystem": {"denyRead": secret, "denyWrite": secret + startup},
            "network": {"allowedDomains": list(domains)},
        },
    }


def _inside(workspace: Path, candidate: Path) -> bool:
    try:
        resolved = candidate.resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    return resolved == workspace or resolved.is_relative_to(workspace)


def path_allowed(workspace: Path, value: str, roots=()) -> bool:
    """True when ``value`` (absolute or workspace-relative) resolves inside the workspace or one of ``roots``."""
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        return False
    if value.startswith("~"):
        return False
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = workspace / candidate
    return any(_inside(root, candidate) for root in (workspace, *roots))


def file_call_allowed(workspace: Path, tool_name: str, tool_input: dict, guard: Guard = Guard()) -> bool:
    """Every path-like argument of a file tool must stay inside the workspace and out of protected places."""
    if not isinstance(tool_input, dict):
        return False
    reading = tool_name in READ_TOOLS
    roots = tuple(Path(root).resolve() for root in guard.read_roots) if reading else ()
    for key in FILE_TOOLS[tool_name]:
        value = tool_input.get(key)
        if value is None and key in ("path", "pattern"):
            continue  # Glob/Grep default to the session cwd, which is the workspace.
        if key == "pattern" and isinstance(value, str) and not value.startswith(("/", "~")):
            if ".." in Path(value).parts:
                return False
            continue  # A relative glob pattern is anchored at the cwd.
        if not path_allowed(workspace, value, roots):
            return False
        candidate = Path(value) if Path(value).is_absolute() else workspace / value
        if _protected(candidate, guard.secret if reading else guard.secret + guard.startup):
            return False
        if not reading and (_runs_later(candidate) or _runs_later(candidate.resolve())):
            return False
    return True


def _segments(command: str) -> list[list[str]]:
    parts = []
    for segment in re.split(r"[;&|]+|\n", command):
        if segment.strip():
            parts.append(shlex.split(segment, posix=True))
    return parts


def bash_allowed(workspace: Path, command: str) -> bool:
    """Textual denylist for ``develop``; see the module docstring for its limits."""
    if not isinstance(command, str) or not command.strip() or "\x00" in command or len(command) > 20000:
        return False
    if "~" in command or ".." in command or _HOME_VARIABLE.search(command):
        return False
    if _PIPED_FETCH.search(command):
        return False
    stripped = _HTTP_URL.sub(" ", command)
    for match in _ABSOLUTE.finditer(stripped):
        if not _inside(workspace, Path(match.group(1))):
            return False
    try:
        segments = _segments(command)
    except ValueError:
        return False
    for tokens in segments:
        if any(token in _ESCALATION for token in tokens):
            return False
        for index, token in enumerate(tokens):
            if token in ("cd", "pushd"):
                arguments = [t for t in tokens[index + 1:index + 2] if not t.startswith("-")]
                if not arguments or not path_allowed(workspace, arguments[0]):
                    return False
    return True


def decide(workspace: Path, profile: str, tool_name: str, tool_input: dict, guard: Guard = Guard(),
           extra_tools: tuple[str, ...] = (), skills: tuple[str, ...] = (),
           grants: tuple[str, ...] = ()) -> tuple[bool, str]:
    """(allowed, reason) for one tool call under ``profile``.

    ``skills`` and ``grants`` are what the owner picked for this run; both match by exact name only.

    ``extra_tools`` may only name Chintu's own tools, present when the gateway switched them on: the card tool and
    the app-action tool. Neither is ever treated as a file or command tool.
    """
    if tool_name == CARD_TOOL and CARD_TOOL in extra_tools:
        return True, "Chintu's card tool only proposes a card; the owner confirms it on the phone."
    if tool_name == APP_TOOL and APP_TOOL in extra_tools:
        return True, "Chintu's app tool only suggests an action; the phone checks it and carries it out."
    if tool_name.startswith("mcp__") and tool_name in grants:
        return True, "The owner picked this connector for the run."
    if tool_name == "Skill" and isinstance(tool_input, dict) and tool_input.get("skill") in skills:
        return True, "The owner picked this skill for the run."
    allowed_tools = PROFILE_TOOLS.get(profile, ())
    if tool_name not in allowed_tools:
        return False, f"Chintu's {profile} profile does not include this tool."
    if tool_name in FILE_TOOLS:
        if file_call_allowed(workspace, tool_name, tool_input, guard):
            return True, "Inside the registered workspace."
        return False, (f"Chintu's {profile} profile only allows files inside the registered workspace, and never keys, "
                       "sign-ins, startup files or Chintu's own settings.")
    if tool_name == "Bash":
        if (isinstance(tool_input, dict) and not tool_input.get("dangerouslyDisableSandbox")
                and bash_allowed(workspace, tool_input.get("command"))):
            return True, "Command text stays inside the registered workspace."
        return False, (f"Chintu's {profile} profile refuses commands that reference paths outside the "
                       "workspace, the home directory, '..', sudo, or piped downloads.")
    return False, f"Chintu's {profile} profile does not include this tool."


WEB_TOOLS = ("WebSearch", "WebFetch")
_PUBLIC_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]")
_LOCAL_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".arpa", ".ts.net")


def decide_web(tool_name: str, tool_input: dict) -> tuple[bool, str]:
    """(allowed, reason) for a run that may use only the public web: no files, no commands, nothing on this network."""
    if tool_name == "WebSearch":
        return True, "This run may search the web."
    if tool_name == "WebFetch":
        try:
            url = urlsplit(tool_input.get("url", "") if isinstance(tool_input, dict) else "")
            host, plain = (url.hostname or "").rstrip("."), url.port in (None, 443) and not url.username and not url.password
        except (ValueError, TypeError, AttributeError):
            return False, "Malformed address."
        if url.scheme == "https" and plain and _PUBLIC_HOST.fullmatch(host) and not host.endswith(_LOCAL_SUFFIXES):
            return True, "A public page."
        return False, "This run may open only public https pages."
    return False, "This run has only the web: no files, commands or connectors."


def web_hook(notes: list[str] | None = None, note_limit: int = 20):
    """The PreToolUse callback of a run with only the web."""
    async def pre_tool_use(input_data, tool_use_id, context):
        data = input_data if isinstance(input_data, dict) else {}
        tool_name = str(data.get("tool_name", ""))
        allowed, reason = decide_web(tool_name, data.get("tool_input", {}))
        if not allowed and notes is not None and len(notes) < note_limit:
            notes.append(f"Refused in a web-only run: {tool_name[:60] or 'tool'}")
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow" if allowed else "deny",
                                       "permissionDecisionReason": reason}}

    return pre_tool_use


def workspace_hook(workspace: Path, profile: str, notes: list[str] | None = None, note_limit: int = 20,
                   guard: Guard = Guard(), extra_tools: tuple[str, ...] = (), skills: tuple[str, ...] = (),
                   grants: tuple[str, ...] = ()):
    """Build the PreToolUse callback; ``notes`` collects bounded denial messages for progress."""
    workspace = Path(workspace).resolve()

    async def pre_tool_use(input_data, tool_use_id, context):
        tool_name = str(input_data.get("tool_name", "")) if isinstance(input_data, dict) else ""
        tool_input = input_data.get("tool_input", {}) if isinstance(input_data, dict) else {}
        allowed, reason = decide(workspace, profile, tool_name, tool_input, guard, extra_tools, skills, grants)
        if not allowed and notes is not None and len(notes) < note_limit:
            notes.append(f"Refused by the {profile} profile: {tool_name[:60] or 'tool'}")
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                       "permissionDecision": "allow" if allowed else "deny",
                                       "permissionDecisionReason": reason}}

    return pre_tool_use
