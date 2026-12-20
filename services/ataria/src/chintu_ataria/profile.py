"""The owner's Ataria profile, `ataria.json`: everything personal, read at run time, never committed.

Where it lives, first match wins:
  1. $ATARIA_PROFILE
  2. config/ataria.json in the Chintu folder: $CHINTU_HOME, else the one `chintu-desktop setup` recorded in
     ~/.config/chintu/home, else ~/chintu or the default of earlier releases where that is in use.

The file must not be readable by other users. Unknown keys are allowed and kept, so newer
profiles work with older code; the keys the schema knows are type-checked.
"""

import json
import os
import stat
import sys
from importlib import resources
from pathlib import Path

from jsonschema import Draft202012Validator

MAX_BYTES = 256 * 1024


class ProfileError(ValueError):
    pass


def default_path(env=None, platform=None, home=None):
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    home = Path(home or Path.home())
    if env.get("ATARIA_PROFILE"):
        return Path(env["ATARIA_PROFILE"]).expanduser()
    chosen = env.get("CHINTU_HOME")
    if not chosen:
        try:
            chosen = (home / ".config" / "chintu" / "home").read_text().strip()
        except (OSError, ValueError):
            pass
    if chosen:
        return in_folder(Path(chosen).expanduser())
    # The same rule as chintu_desktop.layout.default_home.
    new = home / "chintu"
    data = Path(env["XDG_DATA_HOME"]).expanduser() if env.get("XDG_DATA_HOME") else home / ".local" / "share"
    old = home / "Library" / "Application Support" / "Chintu" if platform == "darwin" else data / "chintu"
    used = any((old / name).is_file() for name in HOME_FILES)
    stay = not any((new / name).is_file() for name in SETTINGS) and (used or (new / ".git").exists())
    return in_folder(old if stay else new)


SETTINGS = ("config/chintu.json", "gateway.local.json")     # Chintu's own, now and before 0.7.0-rc2
HOME_FILES = SETTINGS + ("desktop.json", "ataria.json", "ataria-remote.json", "state/desktop.json", "config/ataria.json",
                         "secrets/ataria-remote.json")


def in_folder(folder):
    """The profile in a Chintu folder: config/ataria.json, or ataria.json where an earlier release left it."""
    new, flat = folder / "config" / "ataria.json", folder / "ataria.json"
    return flat if flat.is_file() and not new.is_file() else new


def chintu_folder(path):
    """The Chintu folder of a profile: the one above config/, else the profile's own."""
    path = Path(path)
    return path.parent.parent if path.parts[-2:] == ("config", "ataria.json") else path.parent


def chintu_settings(folder):
    """Chintu's own settings in this folder, or {}."""
    for name in SETTINGS:
        try:
            value = json.loads((Path(folder) / name).read_text())
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            continue
    return {}


def chintu_vault(folder):
    """The vault Chintu's own settings in this folder name, or None. Chintu and Ataria share it."""
    value = chintu_settings(folder).get("vault")
    return Path(folder) / Path(value).expanduser() if isinstance(value, str) and value else None


def other_vault(folder):
    """Without Chintu's settings: DATA_HOME, else that line in data.env, else one in the Chintu folder."""
    value = os.environ.get("DATA_HOME", "").strip()
    try:
        lines = [] if value else Path("~/.config/ataria/data.env").expanduser().read_text().splitlines()
    except (OSError, ValueError):
        lines = []
    for line in lines:
        key, _, rest = line.strip().partition("=")
        if key == "DATA_HOME":
            value = rest.strip().strip("'\"")
    return value or str(Path(folder) / "vaults" / "main")


def schema():
    return json.loads(resources.files("chintu_ataria").joinpath("schema/profile.schema.json").read_text())


_VALIDATOR = None


def validate(value):
    """Type-check a profile; raises ProfileError naming every problem."""
    global _VALIDATOR
    if _VALIDATOR is None:
        _VALIDATOR = Draft202012Validator(schema())
    errors = sorted(_VALIDATOR.iter_errors(value), key=lambda e: list(e.absolute_path))
    if errors:
        lines = []
        for error in errors[:20]:
            where = ".".join(str(p) for p in error.absolute_path) or "(top level)"
            lines.append(f"{where}: {error.message}")
        raise ProfileError("ataria.json is not valid:\n  " + "\n  ".join(lines))
    return value


def with_news(value):
    """A profile written before the news digest was a job of its own: it runs where `personal` ran, as it ran."""
    jobs = value.get("jobs") or {}
    if "news" in jobs or "personal" not in jobs:
        return value
    return {**value, "jobs": {**jobs, "news": {key: jobs["personal"][key] for key in ("enabled", "agent", "model") if key in jobs["personal"]}}}


def load(path=None, check_mode=True):
    path = Path(path) if path else default_path()
    try:
        info = path.stat()
    except FileNotFoundError:
        raise ProfileError(f"No Ataria profile at {path}. Create one with `chintu ataria init`.") from None
    if check_mode and os.name == "posix" and info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ProfileError(f"{path} is readable by other users; run: chmod 600 '{path}'")
    if info.st_size > MAX_BYTES:
        raise ProfileError(f"{path} is larger than {MAX_BYTES // 1024} KiB")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ProfileError(f"{path} is not valid JSON: {error}") from None
    value = with_news(validate(value))
    # One vault for the whole application: Chintu's settings name it, the profile only without them.
    return {**value, "vault": str(chintu_vault(chintu_folder(path)) or value.get("vault") or other_vault(chintu_folder(path)))}


def save(value, path=None):
    """Write a validated profile atomically with mode 0600."""
    validate(value)
    path = Path(path) if path else default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, path)
    return path
