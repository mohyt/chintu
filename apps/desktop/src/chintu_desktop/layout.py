"""Where Chintu keeps its files in each of the three ways the desktop app can run.

- "repo": a development checkout. The gateway is `<repo>/.venv/bin/chintu-gateway`,
  the contract `<repo>/contracts/openapi.json`, and everything the gateway writes
  (database, local secret, operator config, logs) lives in `<repo>/var/`.
- "bundle": one PyInstaller executable that carries both the tray and the gateway.
  The gateway is started as `<executable> gateway ...` (see `app.main`), the
  contract is read from the bundle, and data goes to the per-user Chintu folder.
- "installed": console scripts in a virtualenv (the Debian package installs
  `/opt/chintu/venv`). The gateway is `chintu-gateway` next to the running
  interpreter, the contract is `<prefix>/share/chintu/openapi.json`, and data goes
  to the per-user Chintu folder.

The per-user Chintu folder is `CHINTU_HOME` (or `--home`) when set, which may be
any folder and also replaces `<repo>/var` in a checkout; else the folder recorded
in `~/.config/chintu/home` by `chintu-desktop setup` (not used in a checkout); else
`~/Library/Application Support/Chintu` on macOS and `$XDG_DATA_HOME/chintu`
(default `~/.local/share/chintu`) elsewhere. It is created owner-only (0700) on
first use because it holds the local secret and the operator config:

    $CHINTU_HOME/
      gateway.local.json   operator config (paths in it are relative to this folder)
      desktop.json         the tray's own settings
      data/                chintu.sqlite3, its worker lock, local.secret
      logs/                gateway, tray and pairing-window logs
      notes/               the OKF notes bundle (docs/12-okf-notes.md)

A folder in the older flat arrangement (database and logs at the top) is moved
into this one by `Layout.migrate`, which the tray runs only while the gateway is stopped.
"""

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

try:
    from chintu_adapters.agent_sdk import DEFAULT_MODEL
except ImportError:  # the tray can be installed without the adapters; keep the gateway's default in step
    DEFAULT_MODEL = "claude-opus-5-5"

REPO_ENV = "CHINTU_REPO"
HOME_ENV = "CHINTU_HOME"
CONTRACT_ENV = "CHINTU_CONTRACT"

CONFIG_NAME = "gateway.local.json"
DATABASE_NAME = "chintu.sqlite3"
SECRET_NAME = "local.secret"
GATEWAY_LOG_NAME = "desktop-gateway.log"
DATA_DIR = "data"
LOGS_DIR = "logs"
NOTES_DIR = "notes"
DATABASE_RELATIVE = DATA_DIR + "/" + DATABASE_NAME
# Files the flat arrangement kept at the top of the folder: data files move to data/, logs to logs/.
LEGACY_DATA = (DATABASE_NAME, DATABASE_NAME + "-wal", DATABASE_NAME + "-shm", DATABASE_NAME + ".worker.lock", SECRET_NAME)
LEGACY_LOGS = (GATEWAY_LOG_NAME, "desktop.log", "desktop.err.log", "desktop-qr.log", "gateway.log")
SETTINGS_NAME = "desktop.json"
CONTRACT_RELATIVE = Path("contracts") / "openapi.json"
GATEWAY_RELATIVE = Path(".venv") / "bin" / "chintu-gateway"
SHARE_RELATIVE = Path("share") / "chintu" / "openapi.json"


@dataclass(frozen=True)
class Layout:
    kind: str                           # "repo" | "bundle" | "installed"
    home: Path                          # data dir holding database, secret, config, logs
    gateway_command: tuple[str, ...]    # executable prefix for the gateway
    contract: Path | None               # contracts/openapi.json, None when unknown
    repo_root: Path | None = None       # the checkout in the repository layout, when home is not <repo>/var

    @property
    def config(self):
        return self.home / CONFIG_NAME

    @property
    def database(self):
        """The database the config names (relative to this folder), else data/chintu.sqlite3.

        A checkout's own var/ keeps the flat arrangement the deploy units use: var/chintu.sqlite3.
        """
        try:
            named = json.loads(self.config.read_text()).get("database")
        except (OSError, ValueError, AttributeError):
            named = None
        if isinstance(named, str) and named.strip():
            path = Path(named).expanduser()
            return path if path.is_absolute() else self.home / path
        return self.home / (DATABASE_RELATIVE if self.owns_config else DATABASE_NAME)

    @property
    def secret(self):
        """The gateway writes its per-start secret beside its database."""
        return self.database.parent / SECRET_NAME

    @property
    def logs(self):
        return self.home / LOGS_DIR if self.owns_config else self.home

    @property
    def gateway_log(self):
        return self.logs / GATEWAY_LOG_NAME

    @property
    def settings(self):
        """The tray's own settings (the gateway port it chose); the gateway never reads it."""
        return self.home / SETTINGS_NAME

    @property
    def notes_dir(self):
        return self.home / NOTES_DIR

    @property
    def repo(self):
        """The checkout root in the repository layout, else None."""
        if self.kind != "repo":
            return None
        return self.repo_root or self.home.parent

    @property
    def owns_config(self):
        """A checkout's own var/ keeps its hand-written config; any other Chintu folder gets the default."""
        return not (self.kind == "repo" and self.home == self.repo / "var")

    @property
    def gateway_executable(self):
        """The file that must exist for "Start daemon" to work."""
        return Path(self.gateway_command[0])

    @property
    def desktop_executable(self):
        """The program an autostart entry launches: the bundle itself, else `chintu-desktop` beside the gateway."""
        if self.kind == "bundle":
            return self.gateway_executable
        return self.gateway_executable.parent / "chintu-desktop"

    @classmethod
    def detect(cls, repo=None, home=None, env=None, platform=None, frozen=None, executable=None):
        """Work out the layout. Explicit arguments win over the environment, which wins over inspection."""
        env = os.environ if env is None else env
        platform = platform or sys.platform
        frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
        prefix = Path(sys.prefix) if executable is None else Path(executable).parent.parent
        executable = Path(executable or sys.executable)

        repo = repo or env.get(REPO_ENV)
        chosen_home = home or env.get(HOME_ENV)
        if repo:
            return cls.for_repo(repo, chosen_home)
        if frozen:
            bundle_root = Path(getattr(sys, "_MEIPASS", None) or executable.parent)
            contract = _env_contract(env) or bundle_root / CONTRACT_RELATIVE
            return cls("bundle", data_home(home, env, platform), (str(executable), "gateway"), contract)
        checkout = _package_checkout()
        if checkout is not None:
            return cls.for_repo(checkout, chosen_home)
        contract = _first_existing([_env_contract(env), prefix / SHARE_RELATIVE, prefix.parent / SHARE_RELATIVE])
        return cls("installed", data_home(home, env, platform), (str(executable.parent / "chintu-gateway"),), contract)

    @classmethod
    def for_repo(cls, repo, home=None):
        """A checkout keeps data in <repo>/var unless CHINTU_HOME (or --home) names another folder."""
        repo = Path(repo).expanduser().resolve()
        data = Path(home).expanduser().resolve() if home else repo / "var"
        return cls("repo", data, (str(repo / GATEWAY_RELATIVE),), repo / CONTRACT_RELATIVE, repo)

    def ensure_home(self):
        """Create the folder and its data/, logs/ and notes/ owner-only; existing folders keep their mode.

        Returns True when the top folder itself was created.
        """
        created = not self.home.is_dir()
        if created:
            self.home.mkdir(parents=True, mode=0o700)
            os.chmod(self.home, 0o700)
        for name in (DATA_DIR, LOGS_DIR, NOTES_DIR):
            folder = self.home / name
            if not folder.is_dir():
                folder.mkdir(mode=0o700)
                os.chmod(folder, 0o700)
        return created

    def migrate(self):
        """Move a flat Chintu folder into data/ and logs/; call only while the gateway is stopped.

        Only the database the config names as the old default (`chintu.sqlite3` at the top)
        moves, with its WAL files, lock and secret, and the config is rewritten to point at
        data/ (the previous config is kept as `gateway.local.json.bak-layout`). Logs move when
        the new name is free. Nothing is overwritten. Returns the names moved.
        """
        moved = []
        if not self.owns_config or not self.home.is_dir():
            return moved
        self.ensure_home()
        try:
            config = json.loads(self.config.read_text())
        except (OSError, ValueError):
            config = None
        if (isinstance(config, dict) and config.get("database") == DATABASE_NAME
                and (self.home / DATABASE_NAME).is_file()
                and not (self.home / DATABASE_RELATIVE).exists()):
            for name in LEGACY_DATA:
                source = self.home / name
                if source.exists() and not (self.home / DATA_DIR / name).exists():
                    os.replace(source, self.home / DATA_DIR / name)
                    moved.append(name)
            shutil.copy2(self.config, self.config.with_name(CONFIG_NAME + ".bak-layout"))
            config["database"] = DATABASE_RELATIVE
            _write_private(self.config, json.dumps(config, indent=2) + "\n")
        for name in LEGACY_LOGS:
            source = self.home / name
            if source.is_file() and not (self.logs / name).exists():
                os.replace(source, self.logs / name)
                moved.append(name)
        return moved

    def ensure_config(self):
        """Write a default `gateway.local.json` (mode 0600) when missing; never in a checkout's own var/.

        Returns True when a file was written. The default enables the Claude Agent SDK
        provider on the owner's home folder, so a fresh install starts the real gateway.
        """
        if not self.owns_config or self.config.exists():
            return False
        self.ensure_home()
        default_workspace().mkdir(mode=0o700, exist_ok=True)
        text = json.dumps(default_config(self), indent=2) + "\n"
        fd = os.open(self.config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, text.encode("utf-8"))
        finally:
            os.close(fd)
        return True

    def describe(self):
        """JSON-friendly summary for `chintu-desktop status`."""
        return {"kind": self.kind, "home": str(self.home), "config": str(self.config),
                "database": str(self.database), "logs": str(self.logs), "notes": str(self.notes_dir),
                "contract": None if self.contract is None else str(self.contract),
                "gateway_command": list(self.gateway_command)}


def default_workspace():
    """The folder a new install lets the agent work in: one of its own, not everything the owner has."""
    return Path.home() / "chintu-work"


def default_config(layout):
    """The operator config a fresh install starts with; must pass `chintu-gateway check-config`.

    `executable: "claude"` names the Claude Code CLI by its bare name: the gateway looks it
    up on PATH and otherwise falls back to the CLI the claude-agent-sdk package ships, so
    the packaged app works without a separately installed `claude`.
    """
    return {
        "version": 1,
        "database": DATABASE_RELATIVE,
        "queue_limit": 10,
        "token_ttl_days": 30,
        "projects": [{"project_id": "chintu-work", "display_name": "Chintu work", "path": str(default_workspace()),
                      "execution_profiles": ["inspect", "develop"]}],
        "runtimes": {
            "claude": {"enabled": False, "executable": "claude", "login_method": None, "evidence": None},
            "codex": {"enabled": False, "executable": "codex", "login_method": None, "evidence": None},
            "claude-agent": {"enabled": True, "executable": "claude", "model": DEFAULT_MODEL,
                             "profiles": ["inspect", "develop"], "load_user_settings": True, "persona": None},
        },
        "notes_dir": NOTES_DIR,
    }


def home_file(env=None):
    """Where `chintu-desktop setup` records a Chintu folder other than the default one."""
    env = os.environ if env is None else env
    return Path(env.get("HOME") or Path.home()) / ".config" / "chintu" / "home"


def data_home(home=None, env=None, platform=None, remembered=True):
    """The per-user Chintu folder for the bundle and installed layouts.

    `--home`, then CHINTU_HOME, then the recorded folder, then the platform's default.
    """
    env = os.environ if env is None else env
    platform = platform or sys.platform
    chosen = home or env.get(HOME_ENV)
    if not chosen and remembered:
        try:
            chosen = home_file(env).read_text().strip()
        except (OSError, ValueError):
            chosen = None
    if chosen:
        return Path(chosen).expanduser().resolve()
    user_home = Path(env.get("HOME") or Path.home())
    if platform == "darwin":
        return user_home / "Library" / "Application Support" / "Chintu"
    xdg = env.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else user_home / ".local" / "share"
    return base / "chintu"


def _write_private(path, text):
    """Replace a file atomically with an owner-only one."""
    temporary = path.with_name(path.name + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(temporary, path)


def _env_contract(env):
    value = env.get(CONTRACT_ENV)
    return Path(value).expanduser() if value else None


def _first_existing(candidates):
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    return None


def _package_checkout():
    """The repository root when this package is imported from a checkout, else None.

    apps/desktop/src/chintu_desktop/layout.py -> parents[4] is the repository root.
    """
    try:
        root = Path(__file__).resolve().parents[4]
    except IndexError:
        return None
    if (root / CONTRACT_RELATIVE).is_file() and (root / GATEWAY_RELATIVE).is_file():
        return root
    return None
