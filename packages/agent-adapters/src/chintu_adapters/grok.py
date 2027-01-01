"""Grok as a reader: its own program inside a bubblewrap container that holds one folder, and no tool but reading.

Two walls. The container (Linux only) shows Grok its program, its sign-in and the folder, which cannot be written; the
rest of the owner's files are not there. Inside it Grok is offered only tools that read, and a rule closes its own
folder to them, because Grok itself must be able to read and renew the sign-in kept there.
"""

import os
from pathlib import Path
import shutil
import tempfile

from .confinement import SECRET_PLACES
from .local import LocalAdapter, ProtocolError
from .types import AdapterEvent, TaskCommand, bounded_text, result, usage

# What a run may call. Anything else means Grok no longer keeps to the list it was given, and the run is stopped.
READING = frozenset({"readToolCall", "read_file", "glob", "globToolCall", "grep", "grepToolCall", "list_dir", "lsToolCall",
                     "search_tool", "FetchMcpResource"})
# The owner's own settings and servers; an empty file takes their place.
SETTINGS = ("config.toml", "managed_config.toml", "mcp.json", "mcp_credentials.json", "lsp.json", "hooks-paths")


class GrokAdapter(LocalAdapter):
    provider = "grok"
    required_flags = ("--tools", "--disallowed-tools", "--deny", "--permission-mode", "--no-memory", "--no-subagents",
                      "--disable-web-search", "--output-format")
    line_bytes = 8 * 1024 * 1024   # a line holds the whole text of a file Grok read

    def __init__(self, *args, private_paths=(), home=None, max_output_bytes=32 * 1024 * 1024, **kwargs) -> None:
        super().__init__(*args, max_output_bytes=max_output_bytes, **kwargs)
        self.home = Path(os.path.realpath(home or Path.home()))
        self.private_paths = tuple(dict.fromkeys(
            os.path.realpath(p) for p in (*(self.home / place for place in SECRET_PLACES), *private_paths)))
        self._answers: dict[str, str] = {}
        self._empty = None

    def capabilities(self):
        caps = super().capabilities()
        if caps.available and shutil.which("bwrap") is None:
            return type(caps)(self.provider, False, (), False, False, False, False, False,
                              "Disabled: Grok runs only inside bubblewrap, which is not installed here.")
        return caps

    def _empty_file(self) -> str:
        if self._empty is None:
            self._empty = tempfile.NamedTemporaryFile(prefix="chintu-empty-")   # removed with the adapter
        return self._empty.name

    def contain(self, folder, *program) -> list[str]:
        """`program` in a container that can read `folder` and nothing else of the owner's, and can write no file of theirs
        but Grok's sign-in."""
        folder, own = Path(os.path.realpath(folder)), self.home / ".grok"
        closed = [Path(p) for p in self.private_paths]
        if folder == Path("/") or any(folder.is_relative_to(p) for p in (*closed, own)):
            raise ProtocolError("This folder is closed to agents.")
        args = [shutil.which("bwrap") or "bwrap", "--unshare-all", "--share-net", "--die-with-parent", "--new-session",
                "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc"]
        for name in ("/bin", "/sbin", "/lib", "/lib64"):
            args += ["--symlink", os.readlink(name), name] if os.path.islink(name) else ["--ro-bind-try", name, name]
        names = os.path.realpath("/etc/resolv.conf")
        if not names.startswith("/etc/"):
            args += ["--ro-bind-try", names, names]
        args += ["--tmpfs", str(self.home), "--ro-bind", str(folder), str(folder)]

        def hide(path):
            return ["--tmpfs", str(path)] if path.is_dir() else ["--ro-bind", self._empty_file(), str(path)]
        for path in closed:
            if path.is_relative_to(folder) and path.exists():
                args += hide(path)
        if own.is_dir():
            # The folder itself, because a renewed sign-in replaces the file. Sessions, memory, hooks, plugins and the
            # socket of the owner's own Grok stay out.
            args += ["--bind", str(own), str(own)]
            for path in sorted(own.iterdir()):
                if not path.is_symlink() and (path.is_dir() or path.name in SETTINGS):
                    args += hide(path)
        real = os.path.realpath(shutil.which(self.executable) or self.executable)
        args += ["--ro-bind", real, real, "--chdir", str(folder), "--clearenv", "--setenv", "HOME", str(self.home),
                 "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "LANG", "C.UTF-8"]
        return args + [real if part == self.executable else str(part) for part in program]

    def argv(self, command: TaskCommand) -> list[str]:
        args = [self.executable, "-p", "--output-format", "stream-json", "--permission-mode", "dontAsk",
                "--tools", "read_file,grep,list_dir",
                "--disallowed-tools", "Agent,run_terminal_cmd,web_search,web_fetch,write,search_replace",
                "--no-memory", "--no-subagents", "--no-plan", "--disable-web-search", "--no-auto-update"]
        for rule in ("Bash", "Edit", "Write", "WebFetch", "MCPTool",
                     *("%s(%s/**)" % (tool, place) for tool in ("Read", "Grep") for place in (self.home / ".grok", "/proc"))):
            args += ["--deny", rule]
        if command.model is not None:
            args += ["--model", command.model]
        return self.contain(command.project_path, *args)

    def normalize(self, record: dict) -> tuple[list[AdapterEvent], str | None]:
        kind, session = record.get("type"), record.get("session_id")
        if kind == "system" and record.get("subtype") == "init":
            while len(self._answers) > 16:   # left by runs that were stopped
                self._answers.pop(next(iter(self._answers)))
            self._answers[session] = ""
            return [AdapterEvent("started", {})], session
        if kind == "tool_call" and record.get("subtype") == "started":
            call = record["tool_call"]
            name = call["function"]["name"] if "function" in call else next((k for k in call if k.endswith("ToolCall")), "")
            if name not in READING:
                raise ProtocolError("Grok used a tool it was not given.")
            self._answers[session] = ""      # what it said before was about its steps, not the answer
            return [AdapterEvent("progress", {"text": "Reading files."})], session
        if kind == "assistant":
            text = "".join(b["text"] for b in record["message"]["content"] if b.get("type") == "text")
            self._answers[session] = self._answers.get(session, "") + text
            return ([AdapterEvent("output", {"text": bounded_text(text)})] if text else []), session
        if kind == "result":
            answer = self._answers.pop(session, "") or record.get("result")
            if record.get("is_error") is not False or record.get("subtype") != "success":
                return [AdapterEvent("failed", result("Provider reported task failure.", error="provider_failure"))], session
            if not isinstance(answer, str) or not answer:
                raise ProtocolError("Malformed provider result.")
            used = record.get("usage") if isinstance(record.get("usage"), dict) else {}
            return [AdapterEvent("succeeded", result(answer), usage=usage(
                used.get("inputTokens"), used.get("cacheReadTokens"), used.get("outputTokens")))], session
        return [], None
