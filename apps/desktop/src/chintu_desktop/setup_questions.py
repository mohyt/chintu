"""`chintu-desktop setup`: the questions that create this computer's Chintu folder and settings.

The installer runs it on a first install; run again, it offers the current values as defaults. It
covers the Chintu folder (CHINTU_HOME), the Markdown vault (DATA_HOME), where voice notes go, the
folders and permissions the phone may use, Full access, how long a phone stays paired and, on a
Mac, the login item. Ataria has its own questions (`chintu-desktop ataria init`).

Nothing is written until the summary is confirmed. Files written:

  ~/.config/chintu/home         the Chintu folder, when it is not the default one
  ~/.config/ataria/data.env     the DATA_HOME line; other lines are kept
  <Chintu folder>/gateway.local.json
"""

import json
import os
import re
from dataclasses import replace
from pathlib import Path

from . import full_access
from .layout import HOME_ENV, NOTES_DIR, _write_private, data_home, default_config, default_workspace, home_file

NOTES_INBOX = Path("00-Inbox") / "Notes"  # the gateway's place for notes inside DATA_HOME
NONE = "none"


class Cancelled(Exception):
    """The questions were left before the summary was confirmed; nothing was written."""


def vault_file(env):
    return Path(env.get("HOME") or Path.home()) / ".config" / "ataria" / "data.env"


def read_vault(env):
    """DATA_HOME as the gateway finds it: the environment, else its line in data.env, else None."""
    value = env.get("DATA_HOME", "").strip()
    if not value:
        try:
            for line in vault_file(env).read_text().splitlines():
                key, _, rest = line.strip().partition("=")
                if key == "DATA_HOME":
                    value = rest.strip().strip("'\"")
        except OSError:
            pass
    return Path(value).expanduser() if value else None


def write_vault(env, vault):
    """Set (or with None remove) the DATA_HOME line, keeping every other line."""
    path = vault_file(env)
    try:
        lines = path.read_text().splitlines()
    except OSError:
        if vault is None:
            return
        lines = []
    kept = [line for line in lines if line.strip().partition("=")[0] != "DATA_HOME"]
    if vault is not None:
        kept.append("DATA_HOME=%s" % vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_private(path, "".join(line + "\n" for line in kept))


def projects_for(folders, profiles, existing=()):
    """One project for each folder, with a unique id the API contract accepts.

    A folder that already has a project keeps its id and name, because saved chats refer to the id.
    """
    known = {Path(project["path"]).expanduser(): project for project in existing}
    projects, used = [], {known[folder]["project_id"] for folder in folders if folder in known}
    for folder in folders:
        if folder in known:
            projects.append(dict(known[folder], execution_profiles=list(profiles)))
            continue
        is_home = folder == Path.home()
        base = "home" if is_home else re.sub(r"[^a-z0-9_-]+", "-", folder.name.lower()).strip("-_")[:56] or "folder"
        name, number = base, 2
        while name in used:
            name, number = "%s-%d" % (base, number), number + 1
        used.add(name)
        projects.append({"project_id": name, "display_name": "Home folder" if is_home else (folder.name or "/")[:120],
                         "path": str(folder), "execution_profiles": list(profiles)})
    return projects


class Questions:
    def __init__(self, ask, say, env):
        self._ask, self.say, self.env = ask, say, env

    def text(self, question, default):
        try:
            return self._ask("%s [%s]: " % (question, default)).strip() or str(default)
        except (EOFError, KeyboardInterrupt):
            raise Cancelled from None

    def yes(self, question, default):
        while True:
            answer = self.text(question + " (y/n)", "y" if default else "n").lower()
            if answer in ("y", "yes", "n", "no"):
                return answer[0] == "y"
            self.say("Answer y or n.")

    def choice(self, question, options, default):
        self.say(question)
        for number, option in enumerate(options, 1):
            self.say("  %d  %s" % (number, option))
        while True:
            answer = self.text("Choose", default)
            if answer.isdigit() and 1 <= int(answer) <= len(options):
                return int(answer)
            self.say("Choose a number from 1 to %d." % len(options))

    def path(self, value):
        """An absolute path, or None (with the reason said)."""
        home = self.env.get("HOME") or str(Path.home())
        path = Path(re.sub(r"^~(?=/|$)", lambda _: home, value))
        if not path.is_absolute():
            self.say("Give the full path, starting with / or ~.")
            return None
        return Path(os.path.normpath(path))

    def chintu_folder(self, default):
        while True:
            path = self.path(self.text("Folder for Chintu's settings, data and logs (CHINTU_HOME)", default))
            if path is None:
                continue
            if path in (Path("/"), Path(self.env.get("HOME") or Path.home())):
                self.say("Choose a folder of its own, not your whole home folder or disk.")
            elif path.exists() and not path.is_dir():
                self.say("%s is a file." % path)
            else:
                return path

    def vault(self, current):
        while True:
            answer = self.text("Your Markdown vault, for notes and Ataria's board (DATA_HOME); %s for no vault" % NONE,
                               current or NONE)
            if answer.lower() == NONE:
                return None
            path = self.path(answer)
            if path is None:
                continue
            if path.is_dir():
                return path
            if path.exists():
                self.say("%s is a file." % path)
            elif self.yes("%s does not exist. Create it?" % path, True):
                return path

    def folders(self, current):
        while True:
            answer = self.text("Folders the agent may work in, separated by commas", ", ".join(map(str, current)))
            paths = [self.path(part.strip()) for part in answer.split(",") if part.strip()]
            if not paths or None in paths:
                continue
            missing = [str(path) for path in paths if not path.is_dir() and path != default_workspace()]
            if not missing:
                if Path.home() in paths:
                    self.say("That is your whole home folder. Keys, sign-ins and Chintu's own files stay closed, but the agent "
                             "can read everything else there. A smaller folder is safer.")
                return list(dict.fromkeys(paths))
            self.say("Not a folder: " + ", ".join(missing))

    def domains(self, current):
        """Commands in read-and-write chats run in a sandbox without internet, except for these."""
        while True:
            answer = self.text("Internet domains the agent's commands may reach, such as github.com, separated by commas; %s for no internet"
                               % NONE, ", ".join(current) or NONE)
            names = [] if answer.lower() == NONE else [part.strip().lower() for part in answer.split(",") if part.strip()]
            wrong = [name for name in names if not re.fullmatch(r"(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)+", name)]
            if not wrong:
                return list(dict.fromkeys(names))
            self.say("Not a domain: " + ", ".join(wrong))

    def days(self, current):
        while True:
            answer = self.text("Days a paired phone stays signed in without being used (1-365)", current)
            if answer.isdigit() and 1 <= int(answer) <= 365:
                return int(answer)
            self.say("Give a number from 1 to 365.")


def run(layout, env=None, ask=input, say=print, login_item=None, platform=None):
    """Ask, confirm, then write. Returns the layout of the folder chosen.

    `login_item` installs the login item for a layout; None means the question is not asked.
    """
    env = os.environ if env is None else env
    if not layout.owns_config:
        raise ValueError("a source checkout keeps its own var/gateway.local.json; set CHINTU_HOME to use another folder")
    q = Questions(ask, say, env)
    say("\nSet up Chintu on this computer. Press Enter to keep the value in [brackets].\n")

    existed = layout.config.is_file()
    if existed:
        config = full_access.read(layout.config)
        say("Chintu folder: %s" % layout.home)
        say("(To move it: quit Chintu, move the folder, then run this again with CHINTU_HOME set to the new place.)")
    else:
        layout = replace(layout, home=q.chintu_folder(layout.home))
        if layout.config.is_file():
            say("That folder already holds Chintu's settings; they are the defaults below.")
            config = full_access.read(layout.config)
        else:
            config = default_config(layout)
    agent = config.get("runtimes", {}).get(full_access.AGENT_RUNTIME)
    if not isinstance(agent, dict) or not isinstance(config.get("projects"), list):
        raise ValueError("%s has no claude-agent runtime or projects; edit it by hand" % layout.config)

    previous_vault = read_vault(env)
    vault = q.vault(previous_vault)
    configured_notes = config.get("notes_dir")
    if vault is not None:
        options = ["In the vault: %s" % (vault / NOTES_INBOX), "In the Chintu folder: %s" % layout.notes_dir]
        custom = configured_notes not in (None, NOTES_DIR)
        if custom:
            options.append("Where they go now: %s" % configured_notes)
        default = 3 if custom else 2 if layout.config.is_file() and configured_notes == NOTES_DIR else 1
        picked = q.choice("Where should voice notes go?", options, default)
        notes = {1: None, 2: NOTES_DIR, 3: configured_notes}[picked]
    else:
        notes = configured_notes or NOTES_DIR
    if notes is None:
        config.pop("notes_dir", None)
    else:
        config["notes_dir"] = notes

    current = [Path(project["path"]).expanduser() for project in config["projects"]]
    folders = q.folders(current or [default_workspace()])
    had_full = full_access.status(config)
    everything = [name for project in config["projects"] for name in project["execution_profiles"]] + agent["profiles"]
    picked = q.choice("What may the phone ask the agent to do in those folders?",
                      ["Read only", "Read and write (you still choose for each chat)"],
                      2 if "develop" in everything or not everything else 1)
    profiles = ["inspect", "develop"][:picked]
    if folders != current or profiles != [name for name in full_access.ORDER[:2] if name in everything]:
        config["projects"] = projects_for(folders, profiles, config["projects"])
        agent["profiles"] = list(profiles)
    if picked == 2:
        domains = q.domains(agent.get("allowed_domains", []))
        if domains or "allowed_domains" in agent:
            agent["allowed_domains"] = domains
    say(full_access.WARNING)
    full = q.yes("Allow Full access from the phone?", had_full)
    config = full_access.apply(config, full)
    config["token_ttl_days"] = q.days(config.get("token_ttl_days", 30))
    at_login = login_item is not None and q.yes("Start Chintu when you log in?", True)

    say("\n  Chintu folder   %s" % layout.home)
    say("  Vault           %s" % (vault or NONE))
    say("  Voice notes     %s" % (vault / NOTES_INBOX if notes is None else layout.home / Path(notes).expanduser()))
    say("  Agent folders   %s" % ", ".join(map(str, folders)))
    say("  Permissions     %s%s" % ("read and write" if picked == 2 else "read only", ", Full access" if full else ""))
    if picked == 2:
        say("  Internet        %s" % (", ".join(agent.get("allowed_domains", [])) or "closed to the agent's commands"))
    say("  Phone sign-in   %d days without use" % config["token_ttl_days"])
    if login_item is not None:
        say("  Start at login  %s" % ("yes" if at_login else "no"))
    if not q.yes("\nSave these settings?", True):
        raise Cancelled

    layout.ensure_home()
    if default_workspace() in folders:
        default_workspace().mkdir(mode=0o700, exist_ok=True)
    _write_private(layout.config, json.dumps(config, indent=2) + "\n")
    remember_home(layout.home, env, platform)
    if vault is not None:
        vault.mkdir(parents=True, exist_ok=True)
    if vault != previous_vault:
        write_vault(env, vault)
        if env.get("DATA_HOME", "").strip():
            say("DATA_HOME is also set in your shell; change it there too, because it wins over this answer.")
    if at_login:
        login_item(layout)
    named = env.get(HOME_ENV, "").strip()
    if named and Path(named).expanduser().resolve() != layout.home.resolve():
        say("CHINTU_HOME in your shell names another folder; change it there too, because it wins over this answer.")
    say("\nSaved %s. Change these any time with: %s setup" % (layout.config, layout.desktop_executable))
    if existed:
        say("If Chintu is running, quit it and start it again to use them.")
    return layout


def remember_home(home, env, platform=None):
    """Record a Chintu folder of your own, so the app finds it however it is started."""
    path = home_file(env)
    default = data_home(env={key: value for key, value in env.items() if key != HOME_ENV},
                        platform=platform, remembered=False)
    if Path(home).resolve() == default.resolve():
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_private(path, "%s\n" % home)
