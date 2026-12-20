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
`~/chintu`, or the default of earlier releases where that one is in use (D39,
`default_home`). It is created owner-only (0700) on first use because it holds
the local secret and the operator config:

    $CHINTU_HOME/
      config/    chintu.json (folders, permissions, vault, services to watch) and ataria.json
      data/      chintu.sqlite3 with its worker lock, and ataria/ (run reports, sent messages)
      state/     desktop.json, the port in use; safe to delete while Chintu is stopped
      secrets/   local.secret, ataria.token, ataria-remote.json
      services/  one file for each running program (services.py); written by the tray
      logs/
      vaults/    main/, the Markdown vault; voice notes go to its 00-Inbox/Notes
      work/      the folder a new install lets the agent work in

Paths in chintu.json are relative to $CHINTU_HOME. A checkout's own var/ stays flat, with
gateway.local.json, chintu.sqlite3 and local.secret side by side. Folders of earlier releases
are put in this order by `Layout.migrate`, which runs only while the gateway and the engine are
stopped; until then the files are used where they are.
"""

import fcntl
import json
import os
import shutil
import socket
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

CONFIG_NAME = "config/chintu.json"
FLAT_CONFIG_NAME = "gateway.local.json"   # a checkout's var/, and releases before 0.7.0-rc2
DATABASE_NAME = "chintu.sqlite3"
SECRET_NAME = "local.secret"
GATEWAY_LOG_NAME = "desktop-gateway.log"
DATA_DIR = "data"
LOGS_DIR = "logs"
FOLDERS = ("config", DATA_DIR, "state", "secrets", "services", LOGS_DIR)
VAULT_DIR = "vaults/main"
DATABASE_RELATIVE = DATA_DIR + "/" + DATABASE_NAME
# Files the flat arrangement kept at the top of the folder: data files move to data/, logs to logs/.
LEGACY_DATA = (DATABASE_NAME, DATABASE_NAME + "-wal", DATABASE_NAME + "-shm", DATABASE_NAME + ".worker.lock", SECRET_NAME)
LEGACY_LOGS = (GATEWAY_LOG_NAME, "desktop.log", "desktop.err.log", "desktop-qr.log", "gateway.log")
# Where earlier releases kept a file, and where it belongs now.
MOVED = (("desktop.json", "state/desktop.json"), ("ataria.json", "config/ataria.json"),
         ("ataria.token", "secrets/ataria.token"), ("ataria-remote.json", "secrets/ataria-remote.json"),
         ("ataria", "data/ataria"))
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
        if not self.owns_config:
            return self.home / FLAT_CONFIG_NAME
        return self._place(CONFIG_NAME, FLAT_CONFIG_NAME)

    def _place(self, name, earlier):
        """A file of this folder: where it belongs, or where an earlier release left it."""
        return self.home / (earlier if (self.home / earlier).exists() and not (self.home / name).exists() else name)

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
        """The gateway's per-start secret: in secrets/, or beside the database without a config in config/."""
        if (self.home / CONFIG_NAME).is_file() and self.owns_config:
            return self.home / "secrets" / SECRET_NAME
        return self.database.parent / SECRET_NAME

    @property
    def ataria_profile(self):
        return self._place("config/ataria.json", "ataria.json")

    @property
    def ataria_data(self):
        return self._place("data/ataria", "ataria")

    @property
    def ataria_remote(self):
        return self._place("secrets/ataria-remote.json", "ataria-remote.json")

    @property
    def services(self):
        return self.home / "services"

    @property
    def work(self):
        """The folder a new install lets the agent work in: one of its own, not everything the owner has."""
        return self.home / "work"

    @property
    def logs(self):
        return self.home / LOGS_DIR if self.owns_config else self.home

    @property
    def gateway_log(self):
        return self.logs / GATEWAY_LOG_NAME

    @property
    def settings(self):
        """The tray's own settings (the gateway port it chose); the gateway never reads it."""
        return self._place("state/desktop.json", "desktop.json")

    @property
    def default_vault(self):
        return self.home / VAULT_DIR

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
        """Create the folder and its sub-folders owner-only; existing folders keep their mode.

        Returns True when the top folder itself was created.
        """
        created = not self.home.is_dir()
        if created:
            self.home.mkdir(parents=True, mode=0o700)
            os.chmod(self.home, 0o700)
        for name in FOLDERS:
            folder = self.home / name
            if not folder.is_dir():
                folder.mkdir(mode=0o700)
                os.chmod(folder, 0o700)
        return created

    def in_use(self):
        """Whether a gateway or an Ataria engine works in this folder now."""
        try:
            with open(str(self.database) + ".worker.lock") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError:
            pass
        try:
            engine = json.loads(self.ataria_profile.read_text()).get("engine") or {}
            with socket.create_connection(("127.0.0.1", int(engine.get("port") or 8787)), timeout=0.5):
                return True
        except (OSError, ValueError, AttributeError, TypeError):
            return False

    def migrate(self):
        """Put the files of an earlier release where they belong now; returns the names moved.

        Nothing happens while the gateway or the engine runs. Nothing is overwritten. Before anything
        moves, the settings and keys are copied to data/before-layout/.
        """
        moved = []
        if not self.owns_config or not self.home.is_dir() or self.in_use():
            return moved
        flat = self.home / FLAT_CONFIG_NAME
        moves = [(self.home / old, self.home / new) for old, new in MOVED]
        moves += [(self.home / name, self.logs / name) for name in LEGACY_LOGS]
        moves = [(old, new) for old, new in moves if old.exists() and not new.exists()]
        move_config = flat.is_file() and not (self.home / CONFIG_NAME).exists()
        self.ensure_home()
        if not moves and not move_config:
            return moved
        backup = self.home / DATA_DIR / "before-layout"
        backup.mkdir(mode=0o700, exist_ok=True)
        for source in [flat] + [old for old, _ in moves]:
            if source.is_file() and source.suffix != ".log" and not (backup / source.name).exists():
                shutil.copy2(source, backup / source.name)
        if move_config:
            try:
                config = json.loads(flat.read_text())
            except (OSError, ValueError):
                config = None
            if not isinstance(config, dict):
                return moved                         # broken settings are for the owner to repair first
            if (config.get("database") == DATABASE_NAME and (self.home / DATABASE_NAME).is_file()
                    and not (self.home / DATABASE_RELATIVE).exists()):
                for name in LEGACY_DATA:
                    if (self.home / name).exists():
                        os.replace(self.home / name, self.home / DATA_DIR / name)
                        moved.append(name)
                config["database"] = DATABASE_RELATIVE
            if isinstance(config.get("ataria"), dict) and config["ataria"].get("token_file") == "ataria.token":
                config["ataria"]["token_file"] = "secrets/ataria.token"
        for source, target in moves:
            os.replace(source, target)
            moved.append(source.name)
        if move_config:
            write_private(self.home / CONFIG_NAME, json.dumps(config, indent=2) + "\n")
            flat.unlink()
            moved.append(flat.name)
        (self.home / DATA_DIR / SECRET_NAME).unlink(missing_ok=True)     # made anew in secrets/ at every start
        return moved

    def ensure_config(self):
        """Write a default `chintu.json` (mode 0600) when missing; never in a checkout's own var/.

        Returns True when a file was written. The default enables the Claude Agent SDK
        provider on the work folder, so a fresh install starts the real gateway.
        """
        if not self.owns_config or self.config.exists():
            return False
        self.ensure_home()
        self.work.mkdir(mode=0o700, exist_ok=True)
        config = default_config(self)
        if config["vault"] == VAULT_DIR:
            self.default_vault.mkdir(mode=0o700, parents=True, exist_ok=True)
        text = json.dumps(config, indent=2) + "\n"
        fd = os.open(self.config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, text.encode("utf-8"))
        finally:
            os.close(fd)
        return True

    def describe(self):
        """JSON-friendly summary for `chintu-desktop status`."""
        return {"kind": self.kind, "home": str(self.home), "config": str(self.config),
                "database": str(self.database), "logs": str(self.logs), "vaults": str(self.default_vault.parent), "services": str(self.services),
                "contract": None if self.contract is None else str(self.contract),
                "gateway_command": list(self.gateway_command)}


def shared_vault(env=None):
    """A vault this computer already has: $DATA_HOME, else that line in ~/.config/ataria/data.env, or None."""
    env = os.environ if env is None else env
    if env.get("DATA_HOME", "").strip():
        return Path(env["DATA_HOME"].strip()).expanduser()
    try:
        lines = (Path(env.get("HOME") or Path.home()) / ".config" / "ataria" / "data.env").read_text().splitlines()
    except (OSError, ValueError):
        return None
    for line in lines:
        key, _, value = line.strip().partition("=")
        if key == "DATA_HOME" and value.strip():
            return Path(value.strip().strip("'\"")).expanduser()
    return None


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
        "projects": [{"project_id": "chintu-work", "display_name": "Chintu work", "path": str(layout.work),
                      "execution_profiles": ["inspect", "develop"]}],
        "runtimes": {
            "claude": {"enabled": False, "executable": "claude", "login_method": None, "evidence": None},
            "codex": {"enabled": False, "executable": "codex", "login_method": None, "evidence": None},
            "claude-agent": {"enabled": True, "executable": "claude", "model": DEFAULT_MODEL,
                             "profiles": ["inspect", "develop"], "load_user_settings": True, "persona": None},
        },
        "vault": str(shared_vault() or VAULT_DIR),
    }


def home_file(env=None):
    """Where `chintu-desktop setup` records a Chintu folder other than the default one."""
    env = os.environ if env is None else env
    return Path(env.get("HOME") or Path.home()) / ".config" / "chintu" / "home"


def data_home(home=None, env=None, platform=None, remembered=True):
    """The per-user Chintu folder for the bundle and installed layouts.

    `--home`, then CHINTU_HOME, then the recorded folder, then `default_home`.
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
    return default_home(env, platform)


# Any of these shows that a folder is Chintu's.
HOME_FILES = (CONFIG_NAME, FLAT_CONFIG_NAME, "desktop.json", "ataria.json", "ataria-remote.json", "state/desktop.json",
              "config/ataria.json", "secrets/ataria-remote.json")


def default_home(env, platform):
    """`~/chintu`, unless the default of earlier releases is in use or `~/chintu` is a source checkout.

    `install.sh` (default_home) and `chintu_ataria.profile.default_path` follow the same rule.
    """
    user_home = Path(env.get("HOME") or Path.home())
    new = user_home / "chintu"
    xdg = env.get("XDG_DATA_HOME")
    old = (user_home / "Library" / "Application Support" / "Chintu" if platform == "darwin"
           else (Path(xdg).expanduser() if xdg else user_home / ".local" / "share") / "chintu")
    if (new / CONFIG_NAME).is_file() or (new / FLAT_CONFIG_NAME).is_file():
        return new
    used = any((old / name).is_file() for name in HOME_FILES)
    return old if used or (new / ".git").exists() else new


def write_private(path, text):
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
