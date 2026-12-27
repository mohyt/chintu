"""The safety gate for screen control: every action is allowed, asked about or refused by fixed rules.

Pure functions, no desktop and no model. The planner's reasons are never an input: only what the control is, where
it is and what would be typed. What the rules do not recognise is `ask`, never `allow` (docs/14-screen-control.md).
"""

import re
from dataclasses import dataclass, field

ALLOW, ASK, REFUSE = "allow", "ask", "refuse"
MAX_TEXT = 4000


@dataclass(frozen=True)
class Verdict:
    result: str
    kind: str      # none, send, delete, pay, credential, system, terminal, chintu, blocked, address or unclear
    reason: str


@dataclass(frozen=True)
class ScreenRules:
    """The owner's own lists. They can only narrow what the fixed rules allow."""
    blocked: tuple[str, ...] = ()
    allowed: tuple[str, ...] = field(default=())   # empty: every application that is not blocked


def _words(*prefixes):
    return re.compile(r"\b(?:%s)" % "|".join(prefixes), re.I)


# Prefixes, so "Deleting", "payment" and "Subscriptions" count too. A false alarm is one tap; a miss is not.
RISKS = (
    ("pay", _words("pay", "buy", "purchas", "order", "check ?out", "subscri", "unsubscri", "transfer", "donat", "accept",
                   "agree", r"book\b", r"bid\b", "renew", "upgrade plan", "withdraw", "invest", "trade", "sell")),
    ("send", _words("send", "submit", "post", "publish", "share", "call", "tweet", "invit", "upload", "sign", "forward to",
                    "reply", "comment", "join", "apply", "request", "report", "vote", "merge", "push", "commit", "deploy", "release")),
    ("delete", _words("delet", "remov", "trash", "eras", "discard", "overwrit", "replac", "clear", "reset", "format", "wip",
                      "don.?t save", "empty", "uninstall", "move to", "archiv", "close account", "leave", "quit", "revert", "undo")),
    ("system", _words("install", "updat", "upgrad", "allow", "enabl", "disabl", "turn o", "grant", "permit", "authori[sz]", "restart",
                      "reboot", "shut", "log ?out", "power", "connect", "disconnect", "pair", "trust", "unlock", "run", "execut")),
)
SECRET = re.compile(r"pass ?(?:word|code|phrase)|\bpin\b|one.?time|\botp\b|\b2fa\b|(?:verification|security|access|recovery|backup) ?(?:code|key)"
                    r"|\bcv[vc]\b|card ?(?:number|no)|\biban\b|\bsecret\b|api ?key|\btoken\b|private ?key|social security|\bssn\b", re.I)
# Whole labels, or how a label starts, that only move around or show something.
HARMLESS = re.compile(r"(?:next|previous|back|forward|open|new|cancel|close|search|find|filter|sort|zoom|expand|collapse|more|less|"
                      r"home|refresh|reload|help|about|compose|inbox|play|pause|minimi[sz]e|maximi[sz]e|menu|main menu|show|hide|view|"
                      r"edit|select|go to|first|last|up|down|left|right|copy|details|preview|print preview)(?:\b.{0,60})?", re.I)
BUTTONS = {"button", "push button", "toggle button", "menu item", "check menu item", "radio menu item", "split button"}
SWITCHES = {"check box", "radio button", "switch"}
FIELDS = {"text", "entry", "spin button", "combo box", "document text", "paragraph", "search bar", "editbar"}
# The only keys there are. Everything else, such as quitting, closing or a system-wide shortcut, cannot be asked for.
READING = ("tab", "shift+tab", "escape", "up", "down", "left", "right", "page up", "page down", "home", "end", "copy", "select all", "find",
           "new tab", "next tab", "previous tab", "address bar", "back", "forward", "reload", "zoom in", "zoom out")
EDITING = ("backspace", "delete", "cut", "undo")
KEYS = (*READING, *EDITING, "return", "space", "paste")
MOVES = {"page tab", "menu", "list item", "table cell", "tree item", "table row", "combo box", "icon", "canvas"} | FIELDS
TERMINALS = ("terminal", "ptyxis", "kgx", "console", "konsole", "xterm", "alacritty", "kitty", "tilix", "terminator", "ghostty", "wezterm", "foot", "warp",
             "iterm", "iterm2", "hyper", "tabby")
EDITORS = ("code", "codium", "cursor", "zed", "script editor", "scripteditor", "emacs", "gvim", "jetbrains", "idea", "pycharm", "android studio", "builder", "xcode", "automator")
VAULTS = ("1password", "bitwarden", "keepass", "seahorse", "secrets", "proton pass", "lastpass", "dashlane", "enpass", "keychain", "passwords", "authenticator")
SETTINGS = ("settings", "gnome-control-center", "systemsettings", "system preferences", "software", "app store", "synaptic", "tweaks",
            "extension", "disks", "gparted", "firewall", "network", "seahorse", "timeshift",
            "installer", "disk utility", "activity monitor", "migration assistant")


def _names(place):
    return [str(place.get(key) or "").casefold() for key in ("app", "program")]


def _is(place, names):
    """Whether the application's name or program holds one of `names` as a whole word."""
    return any(re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(name.casefold()), found) for found in _names(place) for name in names if name)


def hidden(place, rules=ScreenRules()):
    """Why this window is never read or touched, as a refusal, or None. `place` is {app, program, window}."""
    if "chintu" in " ".join([*_names(place), str(place.get("window") or "").casefold()]):
        return Verdict(REFUSE, "chintu", "Chintu's own windows are off limits.")
    if _is(place, (*VAULTS, *rules.blocked)):
        return Verdict(REFUSE, "blocked", "This application is blocked for screen control.")
    if rules.allowed and not _is(place, rules.allowed):
        return Verdict(REFUSE, "blocked", "This application is not on the owner's list for screen control.")
    return None


def secret(control):
    """Whether a control holds a password, code or card number: its value is never read, sent or filled."""
    return control.get("role") == "password text" or bool(SECRET.search(" ".join(str(control.get(k) or "") for k in ("label", "about"))))


def _card_number(text):
    for found in re.findall(r"(?:\d[ -]?){13,19}", text):
        digits = [int(c) for c in found if c.isdigit()]
        if sum(d if i % 2 == 0 else sum(divmod(2 * d, 10)) for i, d in enumerate(reversed(digits))) % 10 == 0:
            return True
    return False


def _label(control):
    return " ".join(" ".join(str(control.get(k) or "") for k in ("label", "about")).replace("_", "").split()).strip(" .…")


def click(control, place, rules=ScreenRules()):
    stop = hidden(place, rules)
    if stop is not None:
        return stop
    role, label = control.get("role"), _label(control)
    if role == "terminal" or _is(place, TERMINALS):   # a menu there can paste a command
        return Verdict(REFUSE, "terminal", "Terminals are off limits.")
    if _is(place, SETTINGS):
        return Verdict(ASK, "system", "This changes settings or software on the computer.")
    if not label:
        # A field or a list without a name can be focused; a button without one could do anything.
        return Verdict(ALLOW, "none", "Moves to a field.") if role in FIELDS else Verdict(ASK, "unclear", "This control has no name.")
    if role not in FIELDS:
        if SECRET.search(label):
            return Verdict(REFUSE, "credential", "This may show or change a password or a code.")
        for kind, words in RISKS:
            if words.search(label):
                return Verdict(ASK, kind, {"pay": "This may pay, buy or agree to something.", "send": "This may send or publish something.",
                                           "delete": "This may delete or lose something.", "system": "This may change the computer."}[kind])
    if role in BUTTONS and _is(place, ("calculator",)):
        return Verdict(ALLOW, "none", "Works something out.")
    if role in MOVES or HARMLESS.fullmatch(label):
        return Verdict(ALLOW, "none", "Moves around or shows something.")
    if role in SWITCHES:
        return Verdict(ALLOW, "none", "Ticks a choice; nothing happens until a button is pressed.")
    if role == "link" and len(label.split()) > 2:
        return Verdict(ALLOW, "none", "Opens a link.")
    return Verdict(ASK, "unclear", "It is not clear what this does.")


def type_text(control, text, place, rules=ScreenRules()):
    stop = hidden(place, rules)
    if stop is not None:
        return stop
    if control.get("role") == "terminal" or _is(place, (*TERMINALS, *EDITORS)) or "devtools" in str(place.get("window") or "").casefold():
        return Verdict(REFUSE, "terminal", "Typing into a terminal, code editor or developer console is off limits.")
    if secret(control) or _card_number(text):
        return Verdict(REFUSE, "credential", "Passwords, codes and card numbers are typed by the owner at the computer.")
    if not text or len(text) > MAX_TEXT or any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in text):
        return Verdict(REFUSE, "unclear", "This text cannot be typed.")
    if control.get("role") not in FIELDS:
        return Verdict(REFUSE, "unclear", "This is not a text field.")
    if _is(place, SETTINGS):
        return Verdict(ASK, "system", "This changes settings or software on the computer.")
    return Verdict(ALLOW, "none", "Fills in an ordinary field.")


def keys(name, control, place, rules=ScreenRules()):
    """`control` is what has the keyboard now; its role is empty when nothing known has it."""
    stop = hidden(place, rules)
    if stop is not None:
        return stop
    if name not in KEYS:
        return Verdict(REFUSE, "unclear", "This key is not available.")
    if control.get("role") == "terminal" or _is(place, (*TERMINALS, *EDITORS)) or "devtools" in str(place.get("window") or "").casefold():
        return Verdict(REFUSE, "terminal", "Keys in a terminal, code editor or developer console are off limits.")
    if secret(control) and name not in ("tab", "shift+tab", "escape"):
        return Verdict(REFUSE, "credential", "Passwords, codes and card numbers are typed by the owner at the computer.")
    if _is(place, SETTINGS) and name not in ("tab", "shift+tab", "page up", "page down"):
        return Verdict(ASK, "system", "This changes settings or software on the computer.")
    if name in READING:
        return Verdict(ALLOW, "none", "Moves around or shows something.")
    if name in EDITING:
        return Verdict(ALLOW, "none", "Edits the text of a field.") if control.get("role") in FIELDS else Verdict(
            ASK, "delete", "This may delete or change something.")
    if name == "space" and control.get("role") in FIELDS:
        return Verdict(ALLOW, "none", "Writes a space.")
    if name == "paste":
        return Verdict(ASK, "unclear", "This pastes whatever was copied last, which Claude can then read.")
    return Verdict(ASK, "send", "This may send or confirm something.")


def picture(places, rules=ScreenRules()):
    """`places`: every window the picture could show. One that may not be read keeps the whole picture from being taken."""
    for place in places:
        if hidden(place, rules):
            return Verdict(REFUSE, "blocked", "A window that Chintu may not see is open, so no picture can be taken.")
    return Verdict(ALLOW, "none", "Shows the screen.")


def scroll(place, rules=ScreenRules()):
    return hidden(place, rules) or Verdict(ALLOW, "none", "Shows something else.")


def spot(control, place, places, rules=ScreenRules()):
    """A place in a picture. `control` is what the computer knows is there; its role is "place" when it knows nothing."""
    if control.get("role") != "place":
        return click(control, place, rules)
    for other in (place, *places):
        stop = hidden(other, rules)
        if stop is not None:
            return stop
        if _is(other, (*TERMINALS, *EDITORS)):   # it could be under that place
            return Verdict(REFUSE, "terminal", "A terminal or code editor is open, so places in a picture are off limits.")
    return Verdict(ASK, "unclear", "The computer does not know what is there. Only Claude's words say so.")


def open_target(target, rules=ScreenRules()):
    target = str(target or "").strip()
    if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I):
        if not re.fullmatch(r"https://[^\s\"'<>]{3,1000}", target):
            return Verdict(REFUSE, "address", "Only https addresses can be opened.")
        # An address can carry private text away, so the owner sees it first.
        return Verdict(ASK, "address", "This opens a web address.")
    if not re.fullmatch(r"[^\W_][\w .+&'()-]{0,79}", target):
        return Verdict(REFUSE, "unclear", "This is not the name of an application.")
    return hidden({"app": target}, rules) or (
        Verdict(REFUSE, "terminal", "Terminals are off limits.") if _is({"app": target}, TERMINALS) else
        Verdict(ALLOW, "none", "Opens an application."))
