"""Strict local operator config; contains references/evidence, never credentials."""

import inspect
import json
import logging
import os
import re
from contextlib import suppress
from dataclasses import dataclass, fields
from pathlib import Path

from chintu_adapters import ClaudeAdapter, ClaudeAgentAdapter, CodexAdapter, GrokAdapter, RuntimeEvidence
from chintu_adapters.agent_sdk import DEFAULT_MODEL, PROFILE_POLICIES
from chintu_adapters.decisions import Decisions
from chintu_adapters.screen import ScreenConfig
from chintu_adapters.screen_gate import ScreenRules

from . import ataria as atarias, board as boards, okf, workspace
from .app import Settings
from .auth_env import assert_auth_environment
from .contract import Contract, DEFAULT_CONTRACT

log = logging.getLogger("chintu")

LOGIN_METHODS = {"subscription", "api_key"}
CLI_PROVIDERS = {"claude", "codex", "grok"}
AGENT_PROVIDER = "claude-agent"
# The contract's model name shape: a conversation's model reaches the SDK only from this list.
MODEL_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
DOMAIN = re.compile(r"(\*\.)?[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
PROVIDERS = CLI_PROVIDERS | {AGENT_PROVIDER}
CLI_PROFILES = frozenset({"inspect", "develop"})
PROJECT_PROFILES = frozenset(PROFILE_POLICIES)


def object_fields(value, required, optional=()):
    if not isinstance(value, dict) or set(value) - set(required) - set(optional) or set(required) - set(value):
        raise ValueError("Operator config has missing or unknown fields")


def text(value, maximum=2000):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or "\0" in value:
        raise ValueError("Operator config requires a nonempty, bounded text value")
    return value


def profiles(value, allowed=CLI_PROFILES):
    if (not isinstance(value, list) or not value or len(value) > len(allowed)
            or any(not isinstance(v, str) or v not in allowed for v in value)
            or len(set(value)) != len(value)):
        raise ValueError("Operator config has invalid execution profiles")
    return tuple(value)


def model_names(runtime, models):
    if models is not None and (not isinstance(models, list) or not 1 <= len(models) <= 20
                               or len(set(map(str, models))) != len(models)
                               or not all(isinstance(m, str) and MODEL_NAME.fullmatch(m) for m in models)):
        raise ValueError(runtime + " models must be 1 to 20 distinct model names")


def agent_runtime(runtime):
    """Validate the claude-agent block. The desktop profile must be listed explicitly to exist."""
    object_fields(runtime, ("enabled", "executable", "model", "profiles", "load_user_settings"),
                  ("max_turns", "timeout_seconds", "persona", "models", "allowed_domains", "protected_paths"))
    persona = runtime.get("persona")
    if persona is not None and (not isinstance(persona, str) or not 1 <= len(persona) <= 4000):
        raise ValueError("claude-agent persona must be a string of 1 to 4000 characters")
    if type(runtime["enabled"]) is not bool or type(runtime["load_user_settings"]) is not bool:
        raise ValueError("claude-agent enabled and load_user_settings must be booleans")
    text(runtime["executable"])
    text(runtime["model"], 100)
    model_names(AGENT_PROVIDER, runtime.get("models"))
    profiles(runtime["profiles"], PROJECT_PROFILES)
    max_turns = runtime.get("max_turns")
    if max_turns is not None and (type(max_turns) is not int or not 1 <= max_turns <= 1000):
        raise ValueError("claude-agent max_turns must be an integer between 1 and 1000")
    domains = runtime.get("allowed_domains", [])
    if not isinstance(domains, list) or len(domains) > 100 or not all(isinstance(d, str) and DOMAIN.fullmatch(d) for d in domains):
        raise ValueError("claude-agent allowed_domains must be a list of domains such as github.com or *.example.com")
    places = runtime.get("protected_paths", [])
    if not isinstance(places, list) or len(places) > 100 or not all(
            isinstance(p, str) and 2 <= len(p) <= 1024 and Path(p).expanduser().is_absolute() for p in places):
        raise ValueError("claude-agent protected_paths must be a list of full paths, starting with / or ~")
    timeout = runtime.get("timeout_seconds")
    if timeout is not None and (type(timeout) is not int or not 30 <= timeout <= 86400):
        raise ValueError("claude-agent timeout_seconds must be an integer between 30 and 86400")


def review_file(value, base):
    path = Path(text(value)).expanduser()
    path = (base / path).resolve() if not path.is_absolute() else path.resolve()
    if not path.is_file() or path.stat().st_size > 65536 or not path.read_bytes().strip():
        raise ValueError("Review record must be an existing, nonempty file of at most 64 KiB")
    return path


CONFIG_NAME = "config/chintu.json"   # in the Chintu folder (docs/11-packaging-and-releases.md)


def chintu_folder(config):
    """The folder paths in a config are relative to: the Chintu folder, or the config's own folder."""
    return config.parent.parent if config.parts[-2:] == tuple(CONFIG_NAME.split("/")) else config.parent


def watched(value):
    """Check `services`: other programs the tray reports on in the Chintu folder's services/."""
    if not isinstance(value, list) or len(value) > 20:
        raise ValueError("services must be an array of at most 20 entries")
    for entry in value:
        object_fields(entry, ("name",), ("title", "systemd", "launchd", "port"))
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", text(entry["name"])) or entry["name"] in ("tray", "gateway", "ataria"):
            raise ValueError("A service name is small letters, digits and -, and not one of Chintu's own")
        for key in ("title", "systemd", "launchd"):
            if key in entry and (text(entry[key], 120).startswith("-")):
                raise ValueError("A service's " + key + " must not start with -")
        if "port" in entry and (type(entry["port"]) is not int or not 0 < entry["port"] < 65536):
            raise ValueError("A service's port must be a port number")
        if not {"systemd", "launchd", "port"} & set(entry):
            raise ValueError("A service needs systemd, launchd or port, so it can be checked")
    if len({entry["name"] for entry in value}) != len(value):
        raise ValueError("Service names must be unique")


def own_files(directory, database, notes):
    """Chintu's and Ataria's settings, database, secrets and logs, which no agent may read. Never the notes.

    Only known names: a config kept in a project of the owner's must not close that project.
    """
    names = ["config", "state", "secrets", "services", "logs", "data"] if (directory / CONFIG_NAME).is_file() else []
    names += ["gateway.local.json", "desktop.json", "ataria.json", "ataria.token", "ataria-remote.json"]
    with suppress(OSError):
        names += [e.name for e in directory.iterdir() if e.name.startswith(tuple(names)) and e.name not in names]   # backups
    if database.parent == directory / "data":                                                # the Chintu folder itself
        names += ["data", "logs", "ataria", "signing"]
    found = [directory / name for name in names]
    found += [database.with_name(database.name + end) for end in ("", "-wal", "-shm")] + [database.parent / "local.secret",
                                                                                                directory / "secrets" / "github-app.pem", directory / "secrets" / "helpers.json"]
    return tuple(path for path in found if not workspace.overlaps(str(path), str(notes)))


@dataclass(frozen=True)
class OperatorConfig:
    settings: Settings
    runtimes: dict
    directory: Path
    screen: ScreenConfig | None = None

    def selected(self, provider):
        """Construct only the explicitly selected adapter. Never performs inference/probes."""
        runtime = self.runtimes.get(provider)
        if provider not in PROVIDERS or runtime is None or runtime["enabled"] is not True:
            raise ValueError("Selected real provider is not explicitly enabled in local config")
        if provider == AGENT_PROVIDER:
            return self._selected_agent(runtime)
        if runtime["login_method"] not in LOGIN_METHODS or runtime["evidence"] is None:
            raise ValueError("Selected login method and reviewed runtime evidence are required")
        assert_auth_environment(provider)
        value = runtime["evidence"]
        record = review_file(value["record"], self.directory)
        evidence = RuntimeEvidence(**{**value, "execution_profiles": tuple(value["execution_profiles"]),
                                       "record": str(record)})
        extra = {"models": tuple(runtime.get("models") or ())}
        if provider != "claude":
            extra["private_paths"] = self.private_paths(runtime)
        adapter = {"claude": ClaudeAdapter, "codex": CodexAdapter, "grok": GrokAdapter}[provider](runtime["executable"], evidence=evidence, **extra)
        if not adapter.capabilities().available:
            raise ValueError("Selected runtime is unavailable; reviewed auth/protocol/confinement/cancel checks are required")
        settings = Settings(database=self.settings.database, projects=self.settings.projects, notes_dir=self.settings.notes_dir, vault=self.settings.vault,
                            secret_file=self.settings.secret_file,
            contract_path=self.settings.contract_path, queue_limit=self.settings.queue_limit,
            runtime_evidence=evidence, login_method=runtime["login_method"], token_ttl_days=self.settings.token_ttl_days,
            ataria=self.settings.ataria, board=self.settings.board)
        return settings, adapter

    @staticmethod
    def check(path):
        """Raise ValueError when the file at `path` is not a valid configuration."""
        load_config(path)

    def notes(self):
        return Path(os.path.realpath(okf.notes_folder(self.settings.notes_dir, self.settings.database, vault=self.settings.vault)))

    def private_paths(self, runtime):
        """What no agent may read: Chintu's own files and the places the owner named."""
        named = [*runtime.get("protected_paths", []), *self.runtimes.get(AGENT_PROVIDER, {}).get("protected_paths", [])]
        return (*own_files(self.directory, self.settings.database, self.notes()), *(Path(p).expanduser() for p in dict.fromkeys(named)))

    def others(self, provider):
        """Every other enabled runtime as (adapter, login method, evidence). One that cannot run is left out, with
        the reason logged: an update of Codex or Grok must not stop the gateway."""
        found = []
        for name, runtime in self.runtimes.items():
            # The two Claude runtimes start the same program; the CLI one adds nothing beside the SDK's.
            if name == provider or runtime["enabled"] is not True or {name, provider} == {"claude", AGENT_PROVIDER}:
                continue
            try:
                settings, adapter = self.selected(name)
                found.append((adapter, settings.login_method, settings.runtime_evidence))
            except (ValueError, OSError) as error:
                log.warning("agent %s is enabled but cannot be used: %s", name, error if isinstance(error, ValueError) else "unreadable record")
        return found

    def _selected_agent(self, runtime):
        """The SDK provider needs no CLI protocol evidence: an explicit enable and profile list suffice."""
        assert_auth_environment(AGENT_PROVIDER)
        extra = {key: runtime[key] for key in ("max_turns", "timeout_seconds", "persona") if runtime.get(key) is not None}
        if runtime.get("models") is not None:
            extra["models"] = tuple(runtime["models"])
        # Only the notes folder set on this computer is readable from every workspace: one chosen on the
        # phone must not widen what the agent may read.
        extra["private_paths"] = self.private_paths(runtime)
        extra["read_roots"] = (self.notes(),)
        extra["allowed_domains"] = tuple(runtime.get("allowed_domains", []))
        # The notes folder joins the persona per task (TaskCommand.notes_dir), because the phone can change it.
        if self.settings.board.enabled and "card_sink" in inspect.signature(ClaudeAgentAdapter).parameters:
            # The create_card tool exists only with the board on; the app points the sink at its board.
            extra["card_sink"] = self.settings.board.sink
        if self.screen is not None:
            extra["screen_config"] = self.screen
        if "app_actions" in inspect.signature(ClaudeAgentAdapter).parameters:
            extra["app_actions"] = True
        adapter = ClaudeAgentAdapter(runtime["executable"], model=runtime["model"],
                                     profiles=tuple(runtime["profiles"]),
                                     load_user_settings=runtime["load_user_settings"], **extra)
        caps = adapter.capabilities()
        if not caps.available:
            raise ValueError("Selected claude-agent runtime is unavailable: " + (caps.reason or "unknown reason"))
        return self.settings, adapter


HOME_FOLDER = "home-folder"
SCREEN = "this-screen"


def permission_file(folder):
    """Where Ubuntu's permission to press keys is kept; the Mac keeps its own."""
    return folder / "state" / "screen-permission"


def key_file(folder):
    """The owner's OpenAI key for the decision model; only that uses it."""
    return folder / "secrets" / "openai.key"


def screen_config(value, folder=None):
    """The `screen` block: None while it is missing or off. Its limits can only narrow the fixed rules."""
    if value is None:
        return None
    object_fields(value, ("enabled",), ("pictures", "decisions", "blocked_apps", "allowed_apps", "max_steps", "max_minutes"))
    if type(value["enabled"]) is not bool:
        raise ValueError("screen enabled must be a boolean")
    for key in ("pictures", "decisions"):
        if type(value.get(key, False)) is not bool:
            raise ValueError("screen %s must be a boolean" % key)
    lists = []
    for key in ("blocked_apps", "allowed_apps"):
        names = value.get(key, [])
        if not isinstance(names, list) or len(names) > 100:
            raise ValueError("screen %s must be a list of at most 100 application names" % key)
        lists.append(tuple(text(name, 100) for name in names))
    limits = {}
    for key, most in (("max_steps", 200), ("max_minutes", 30)):
        if key in value:
            if type(value[key]) is not int or not 1 <= value[key] <= most:
                raise ValueError("screen %s must be between 1 and %d" % (key, most))
            limits[key] = value[key]
    return ScreenConfig(ScreenRules(*lists), pictures=value.get("pictures", False),
                        decisions=Decisions(key_file(folder)) if folder and value.get("decisions") else None, permission=folder and permission_file(folder), **limits) if value["enabled"] else None


def screen_workspace(registered, agent, folder):
    """The one workspace of screen control: an empty folder, so that a task has a place and only one runs at a time."""
    if not isinstance(agent, dict) or agent.get("enabled") is not True or SCREEN in registered:
        raise ValueError("Screen control needs the claude-agent runtime, and no other project may be called " + SCREEN)
    place = (folder / "state" / "screen").resolve()
    place.mkdir(mode=0o700, parents=True, exist_ok=True)
    registered[SCREEN] = {"display_name": "This computer's screen", "path": place, "execution_profiles": ["screen"]}


def home_folder(registered, agent, home=None):
    """With Full access on, offer the owner's home folder as one more workspace, for Full access only.

    Full access already lets the agent work anywhere; this lets the phone pick a folder outside the
    registered workspaces. Nothing is added when Full access is off, when a workspace already is the
    home folder, or when the id is taken.
    """
    home = Path(home or Path.home()).resolve()
    if (not isinstance(agent, dict) or agent.get("enabled") is not True or "desktop" not in agent.get("profiles", ())
            or not any("desktop" in project["execution_profiles"] for project in registered.values())
            or HOME_FOLDER in registered or any(project["path"] == home for project in registered.values())):
        return
    registered[HOME_FOLDER] = {"display_name": "Home folder (Full access)", "path": home, "execution_profiles": ["desktop"]}


def load_config(path, contract_path=DEFAULT_CONTRACT):
    path = Path(path).resolve()
    if path.stat().st_size > 65536:
        raise ValueError("Operator config exceeds 64 KiB")
    value = json.loads(path.read_text())
    object_fields(value, ("version", "database", "projects", "runtimes"), ("queue_limit", "notes_dir", "vault", "token_ttl_days", "ataria", "services", "board", "screen"))
    folder = chintu_folder(path)
    watched(value.get("services", []))
    if type(value["version"]) is not int or value["version"] != 1:
        raise ValueError("Operator config version must be 1")
    database = Path(text(value["database"])).expanduser()
    if not database.is_absolute():
        database = folder / database
    # Relative folders are inside the Chintu folder, so the Chintu folder can be moved whole.
    notes_dir, vault = (None if value.get(key) is None else (folder / Path(text(value[key], 1024)).expanduser()).resolve()
                        for key in ("notes_dir", "vault"))
    queue_limit = value.get("queue_limit", 10)
    if type(queue_limit) is not int or not 1 <= queue_limit <= 100:
        raise ValueError("queue_limit must be an integer between 1 and 100")
    token_ttl_days = value.get("token_ttl_days", 30)
    if type(token_ttl_days) is not int or not 1 <= token_ttl_days <= 365:
        raise ValueError("token_ttl_days must be an integer between 1 and 365")
    if not isinstance(value["projects"], list) or len(value["projects"]) > 100:
        raise ValueError("Operator config projects must be an array of at most 100 entries")
    registered = {}
    contract = Contract(contract_path)
    for project in value["projects"]:
        object_fields(project, ("project_id", "display_name", "path", "execution_profiles"))
        public = {key: project[key] for key in ("project_id", "display_name", "execution_profiles")}
        contract.request("Project", public)
        profiles(project["execution_profiles"], PROJECT_PROFILES)
        workspace = Path(text(project["path"])).expanduser()
        if not workspace.is_absolute():
            raise ValueError("Registered workspace paths must be absolute")
        if project["project_id"] in registered:
            raise ValueError("Registered project IDs must be unique")
        registered[project["project_id"]] = {"display_name": project["display_name"],
            "path": workspace.resolve(), "execution_profiles": project["execution_profiles"]}
    runtimes = value["runtimes"]
    object_fields(runtimes, (), ("claude", "codex", "grok", AGENT_PROVIDER))
    evidence_fields = {f.name for f in fields(RuntimeEvidence)}
    for name, runtime in runtimes.items():
        if name == AGENT_PROVIDER:
            agent_runtime(runtime)
            continue
        object_fields(runtime, ("enabled", "executable", "login_method", "evidence"), ("models",))
        model_names(name, runtime.get("models"))
        if type(runtime["enabled"]) is not bool:
            raise ValueError("Runtime enabled must be a boolean")
        text(runtime["executable"])
        if runtime["login_method"] is not None and (not isinstance(runtime["login_method"], str)
                                                    or runtime["login_method"] not in LOGIN_METHODS):
            raise ValueError("Unknown login method")
        evidence = runtime["evidence"]
        if evidence is not None:
            object_fields(evidence, evidence_fields)
            if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", text(evidence["version"], 100)):
                raise ValueError("Evidence must pin an exact runtime version")
            profiles(evidence["execution_profiles"])
            text(evidence["record"])
            for key in evidence_fields - {"version", "execution_profiles", "record"}:
                if type(evidence[key]) is not bool:
                    raise ValueError("Evidence flags must be booleans")
    home_folder(registered, runtimes.get(AGENT_PROVIDER))
    screen = screen_config(value.get("screen"), folder)
    if screen is not None:
        screen_workspace(registered, runtimes.get(AGENT_PROVIDER), folder)
    ataria = atarias.parse_config(value.get("ataria"), folder)
    board = boards.parse_config(value.get("board"), folder)
    if board.project_id is not None and board.project_id not in registered:
        raise ValueError("board project_id must be a registered project ID")
    return OperatorConfig(Settings(database.resolve(), registered, Path(contract_path), queue_limit, notes_dir=notes_dir, vault=vault,
                                   token_ttl_days=token_ttl_days, ataria=ataria, board=board,
                                   secret_file=folder / "secrets" / "local.secret" if folder != path.parent else None), runtimes, folder, screen)
