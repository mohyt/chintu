"""The hands and eyes of screen control on Ubuntu: a small helper run with the system's Python (`python3-gi`).

It reads the applications' accessibility tree (AT-SPI) and presses, fills and opens through it, so it needs no
permission dialog, moves no mouse and works on Wayland and X11. It holds no rules: it does what `screen.py` sends it,
one JSON line in, one out, and ends with its parent. It takes no pictures.
"""

import json
import os
import sys

MAX_NODES, MAX_CONTROLS, MAX_LABEL, MAX_VALUE, FULL_VALUE = 4000, 220, 160, 400, 4000
SKIP = ("gnome-shell", "xdg-desktop-portal", "ibus-", "gsd-", "mutter", "evolution-alarm-notify", "at-spi")
CONTROLS = {"button", "push button", "toggle button", "split button", "menu item", "check menu item", "radio menu item", "menu", "check box",
            "radio button", "switch", "text", "entry", "password text", "spin button", "combo box", "page tab", "link", "list item",
            "table cell", "tree item", "slider", "terminal", "document text", "search bar"}
WORDS = {"label", "heading", "paragraph", "static", "status bar", "alert", "notification", "caption", "title bar"}
PRESS = ("click", "press", "activate", "jump", "toggle", "open", "select", "expand or contract")


def main():
    import warnings
    warnings.filterwarnings("ignore")
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi, Gio, GLib
    Atspi.init()
    Atspi.set_timeout(1500, 5000)
    held = {}   # id -> accessible, from the last look

    def has(node, state):
        return node.get_state_set().contains(getattr(Atspi.StateType, state))

    def clean(text, limit):
        text = " ".join(str(text or "").split())
        return text if len(text) <= limit else text[:limit] + "…"

    def program(app):
        try:
            with open("/proc/%d/cmdline" % app.get_process_id(), "rb") as handle:
                parts = handle.read(4096).split(b"\0")
            names = [os.path.basename(part.decode("utf-8", "replace")) for part in parts[:2] if part and not part.startswith(b"-")]
            return " ".join(names)
        except (OSError, GLib.Error):
            return ""

    def locked():
        """Whether nobody could be watching: the lock screen is on. No answer counts as locked."""
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION)
            return bus.call_sync("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver", "GetActive", None,
                                 GLib.VariantType("(b)"), Gio.DBusCallFlags.NO_AUTO_START, 1500).unpack()[0]
        except GLib.Error:
            return True

    def windows():
        found, desktop = [], Atspi.get_desktop(0)
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            try:
                if app is None or not app.get_name() or app.get_name().startswith(SKIP):
                    continue
                for j in range(app.get_child_count()):
                    window = app.get_child_at_index(j)
                    if window is not None and has(window, "SHOWING"):
                        found.append((app, window))
            except GLib.Error:
                continue   # it closed meanwhile
        return found

    def place(app, window):
        return {"app": clean(app.get_name(), MAX_LABEL), "program": program(app), "window": clean(window.get_name(), MAX_LABEL)}

    def describe(node, limit=MAX_VALUE):
        role = node.get_role_name()
        label = clean(node.get_name(), MAX_LABEL)
        about = clean(node.get_description(), MAX_LABEL)
        out = {"role": role, "label": label, "about": "" if about == label else about, "enabled": has(node, "SENSITIVE")}
        if role in ("check box", "radio button", "toggle button", "switch", "check menu item", "radio menu item"):
            out["on"] = has(node, "CHECKED") or has(node, "PRESSED")
        if role != "password text" and node.get_editable_text_iface() is not None:
            out["value"] = clean(Atspi.Text.get_text(node, 0, limit + 1), limit)
        return out

    def walk(window, limit=MAX_VALUE):
        """(controls and words in reading order as (node, description), whether some were left out)."""
        out, stack, seen = [], [(window, 0, False)], 0
        while stack:
            node, depth, inside = stack.pop()
            seen += 1
            if seen > MAX_NODES or len(out) >= MAX_CONTROLS:
                return out, True
            try:
                if depth and not has(node, "SHOWING"):
                    continue
                role = node.get_role_name()
                control = role in CONTROLS
                if control or (role in WORDS and not inside and node.get_name()):
                    out.append((node, describe(node, limit)))
                if depth < 40:
                    stack.extend((node.get_child_at_index(i), depth + 1, inside or control)
                                 for i in reversed(range(min(node.get_child_count(), 500))))
            except (GLib.Error, AttributeError):
                continue
        return out, False

    def listing():
        return [{**place(app, window), "active": has(window, "ACTIVE")} for app, window in windows()]

    def look(request):
        """The window at `index` of `windows`; the caller has checked that it may be read."""
        held.clear()
        app, window = windows()[request["index"]]
        found = place(app, window)
        if found != request["place"]:
            raise LookupError("The windows changed.")
        controls, more = walk(window)
        out = []
        for number, (node, described) in enumerate(controls, 1):
            if described["role"] in CONTROLS:
                held[number] = (node, app, window)
                described["id"] = number
            out.append(described)
        return {"place": found, "controls": out, "more": more}

    def again(number):
        """The control as it is now, with its window's fields: what an approval is about."""
        if number not in held:
            raise LookupError("Look at the screen again first.")
        node, app, window = held[number]
        if not has(node, "SHOWING") or not has(window, "SHOWING"):
            raise LookupError("That control is gone. Look again.")
        fields = [d for _, d in walk(window, FULL_VALUE)[0] if "value" in d or d["role"] == "password text"]
        return node, {"place": place(app, window), "control": describe(node, FULL_VALUE), "fields": fields}

    def act(request):
        node, now = again(request["id"])
        if now != request["expect"]:
            raise LookupError("The screen changed. Look again.")
        if not now["control"]["enabled"]:
            raise LookupError("That control is switched off.")
        if request["do"] == "type":
            if node.get_editable_text_iface() is None or not Atspi.EditableText.set_text_contents(node, request["text"]):
                raise LookupError("That field does not take text this way.")
            return {"done": True}
        names = [node.get_action_name(i) for i in range(node.get_n_actions())] if node.get_action_iface() is not None else []
        best = next((names.index(name) for name in PRESS if name in names), None)
        if best is not None:
            done = node.do_action(best)
        else:   # a field or a row without an action can still be moved to
            done = node.get_component_iface() is not None and now["control"]["role"] not in ("check box", "radio button", "switch") and node.grab_focus()
        if not done:
            raise LookupError("That control can't be pressed this way.")
        return {"done": True}

    def launch(request):
        if request.get("address"):
            Gio.AppInfo.launch_default_for_uri(request["address"], None)
            return {"done": True}
        wanted = request["name"].casefold()
        for info in Gio.AppInfo.get_all():
            if info.should_show() and wanted in (info.get_name().casefold(), info.get_display_name().casefold()):
                if request.get("check"):
                    return {"place": {"app": info.get_name(), "program": os.path.basename(info.get_executable() or "")}}
                info.launch([], None)
                return {"done": True}
        raise LookupError("No application has that name.")

    orders = {"windows": lambda r: {"windows": listing()}, "look": look, "describe": lambda r: again(r["id"])[1], "act": act, "open": launch}
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if locked():
                raise LookupError("The computer is locked or nobody is signed in.")
            answer = orders[request["order"]](request)
        except LookupError as error:
            answer = {"error": str(error.args[0])}
        except (GLib.Error, IndexError, AttributeError) as error:
            answer = {"error": "The application did not answer.", "class": type(error).__name__}
        sys.stdout.write(json.dumps(answer) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
