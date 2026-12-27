"""The hands and eyes of screen control on Ubuntu: a small helper run with the system's Python (`python3-gi`).

It reads the applications' accessibility tree (AT-SPI) and presses, fills and opens through it, so it needs no
permission dialog for that, moves no mouse and works on Wayland and X11. Keys go through the desktop's own permission
(the RemoteDesktop portal), which the owner gives once at the computer; GNOME shows a sign while it is in use. It holds no rules: it does what `screen.py` sends it,
one JSON line in, one out, and ends with its parent. Pictures come
from the same permission, only where the owner chose them.
"""

import base64
import json
import os
import sys
import time

MAX_NODES, MAX_CONTROLS, MAX_LABEL, MAX_VALUE, FULL_VALUE = 4000, 220, 160, 400, 4000
SKIP = ("gnome-shell", "xdg-desktop-portal", "ibus-", "gsd-", "mutter", "evolution-alarm-notify", "at-spi")
CONTROLS = {"button", "push button", "toggle button", "split button", "menu item", "check menu item", "radio menu item", "menu", "check box",
            "radio button", "switch", "text", "entry", "password text", "spin button", "combo box", "page tab", "link", "list item",
            "table cell", "tree item", "slider", "terminal", "document text", "search bar"}
WORDS = {"label", "heading", "paragraph", "static", "status bar", "alert", "notification", "caption", "title bar"}
PORTAL, PORTAL_PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
WIDEST = 1280   # pixels; enough to read, and small
NO_PICTURES = "Pictures need a permission given at this computer once: chintu-desktop screen on --pictures."
NO_KEYS = "Keys need a permission given at this computer once: chintu-desktop screen on. Everything else works without them."
SHIFT, CONTROL, ALT = 0xffe1, 0xffe3, 0xffe9
KEYS = {"tab": (0xff09,), "shift+tab": (SHIFT, 0xff09), "escape": (0xff1b,), "return": (0xff0d,), "space": (0x20,), "backspace": (0xff08,),
        "delete": (0xffff,), "up": (0xff52,), "down": (0xff54,), "left": (0xff51,), "right": (0xff53,), "page up": (0xff55,), "page down": (0xff56,),
        "home": (0xff50,), "end": (0xff57,), "copy": (CONTROL, ord("c")), "cut": (CONTROL, ord("x")), "paste": (CONTROL, ord("v")),
        "select all": (CONTROL, ord("a")), "undo": (CONTROL, ord("z")), "find": (CONTROL, ord("f")), "new tab": (CONTROL, ord("t")),
        "next tab": (CONTROL, 0xff56), "previous tab": (CONTROL, 0xff55), "address bar": (CONTROL, ord("l")), "back": (ALT, 0xff51),
        "forward": (ALT, 0xff53), "reload": (CONTROL, ord("r")), "zoom in": (CONTROL, ord("+")), "zoom out": (CONTROL, ord("-"))}
PRESS = ("click", "press", "activate", "jump", "toggle", "open", "select", "expand or contract")


def main():
    import warnings
    warnings.filterwarnings("ignore")
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi, Gio, GLib
    Atspi.init()
    Atspi.set_timeout(1500, 5000)
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)   # one connection for all: the permission ends with it
    held, current, portal = {}, [], {}   # id -> accessible from the last look; [app, window] it was in; the open permission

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
        current[:] = [app, window]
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
                write(node, held[request["id"]][2], request["text"])
            return {"done": True}
        names = [node.get_action_name(i) for i in range(node.get_n_actions())] if node.get_action_iface() is not None else []
        best = next((names.index(name) for name in PRESS if name in names), None)
        if best is not None:
            done = node.do_action(best)
        else:   # a field or a row without an action can still be moved to
            done = node.get_component_iface() is not None and now["control"]["role"] not in ("check box", "radio button", "switch") and node.grab_focus()
            time.sleep(.15)
            if done and has(held[request["id"]][2], "ACTIVE") and not has(node, "FOCUSED"):   # GTK 4 says yes and does nothing
                raise LookupError("The keyboard did not move there. Use the tab key, or fill the field directly.")
        if not done:
            raise LookupError("That control can't be pressed this way.")
        return {"done": True}

    def focused():
        """Where keys would go: the control with the focus in the window of the last look, which must be in front."""
        if not current:
            raise LookupError("Look at the screen again first.")
        app, window = current
        if not has(window, "ACTIVE"):
            raise LookupError("That window is not in front, so keys would go elsewhere. Open its application first.")
        nodes = walk(window, FULL_VALUE)[0]
        control = next((d for node, d in reversed(nodes) if d["role"] in CONTROLS and has(node, "FOCUSED")), None)
        fields = [d for _, d in nodes if "value" in d or d["role"] == "password text"]
        return {"place": place(app, window), "control": control or {"role": "", "label": "", "about": "", "enabled": True}, "fields": fields}

    def request_portal(interface, method, signature, values, options, seconds):
        """One question to the desktop's permission service; its answer, or None for no or no answer."""
        token, answers, loop = "chintu" + os.urandom(6).hex(), [], GLib.MainLoop()
        path = "%s/request/%s/%s" % (PORTAL_PATH, bus.get_unique_name()[1:].replace(".", "_"), token)
        heard = bus.signal_subscribe(PORTAL, "org.freedesktop.portal.Request", "Response", path, None, Gio.DBusSignalFlags.NONE,
                                     lambda *signal: (answers.append(signal[5].unpack()), loop.quit()))
        timer = GLib.timeout_add(int(seconds * 1000), loop.quit)
        try:
            bus.call_sync(PORTAL, PORTAL_PATH, "org.freedesktop.portal." + interface, method,
                          GLib.Variant(signature, (*values, {**options, "handle_token": GLib.Variant("s", token)})), None,
                          Gio.DBusCallFlags.NONE, 10000)
            loop.run()
            if not answers:   # take the question off the screen again
                bus.call_sync(PORTAL, path, "org.freedesktop.portal.Request", "Close", None, None, Gio.DBusCallFlags.NONE, 2000)
        finally:
            bus.signal_unsubscribe(heard)
            if answers:
                GLib.source_remove(timer)
        return answers[0][1] if answers and answers[0][0] == 0 else None

    def allowed(ask=False):
        """Open the permission for keys. Without `ask` only a remembered one: nobody may be there to answer a question."""
        if portal.get("session"):
            return True
        file = os.environ.get("CHINTU_SCREEN_PERMISSION", "")
        try:
            with open(file) as handle:
                token = handle.read(200).strip()
        except OSError:
            token = ""
        if not token and not ask:
            return False
        made = request_portal("RemoteDesktop", "CreateSession", "(a{sv})", (), {"session_handle_token": GLib.Variant("s", "chintu")}, 5)
        session = made and made.get("session_handle")
        pictures = os.environ.get("CHINTU_SCREEN_PICTURES") == "1"
        remember = {"types": GLib.Variant("u", 3 if pictures else 1), "persist_mode": GLib.Variant("u", 2)}   # until revoked
        if token:
            remember["restore_token"] = GLib.Variant("s", token)
        if not session or request_portal("RemoteDesktop", "SelectDevices", "(oa{sv})", (session,), remember, 5) is None:
            return False
        if pictures and request_portal("ScreenCast", "SelectSources", "(oa{sv})", (session,), {"types": GLib.Variant("u", 1)}, 5) is None:
            return False
        given = request_portal("RemoteDesktop", "Start", "(osa{sv})", (session, ""), {}, 100 if ask else 5)
        if given is None or not given.get("devices", 0) & 1:
            return False
        if file and given.get("restore_token"):   # each one works once
            with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as handle:
                handle.write(given["restore_token"])
        portal["session"] = session
        bus.signal_subscribe(PORTAL, "org.freedesktop.portal.Session", "Closed", session, None, Gio.DBusSignalFlags.NONE,
                             lambda *signal: portal.update(closed=True))
        streams = given.get("streams") or ()
        if pictures and streams and given.get("devices", 0) & 2:
            portal["stream"], portal["size"] = streams[0][0], streams[0][1].get("size")
        return True

    def glance(request):
        """Something that differs when the window in front does; much cheaper than a look."""
        app, window = next(((a, w) for a, w in windows() if has(w, "ACTIVE")), (None, None))
        return {"now": hash(json.dumps([d for _, d in walk(window)[0]] + [window.get_name()])) if window is not None else 0}

    def photograph():
        """The shared screen now, as a small RGB picture."""
        if not allowed() or "stream" not in portal:
            raise LookupError(NO_PICTURES)
        gi.require_version("Gst", "1.0")
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf, Gst
        Gst.init(None)
        answer, files = bus.call_with_unix_fd_list_sync(PORTAL, PORTAL_PATH, "org.freedesktop.portal.ScreenCast", "OpenPipeWireRemote",
                                                        GLib.Variant("(oa{sv})", (portal["session"], {})), GLib.VariantType("(h)"),
                                                        Gio.DBusCallFlags.NONE, 5000, None, None)
        line = Gst.parse_launch("pipewiresrc name=in num-buffers=1 always-copy=true ! videoconvert ! video/x-raw,format=RGB ! fakesink name=out sync=false enable-last-sample=true")
        source = line.get_by_name("in")
        source.set_property("fd", files.get(answer.unpack()[0]))
        source.set_property("path", str(portal["stream"]))
        try:
            line.set_state(Gst.State.PLAYING)
            message = line.get_bus().timed_pop_filtered(5 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
            sample = line.get_by_name("out").get_property("last-sample")
            if message is None or message.type == Gst.MessageType.ERROR or sample is None:
                raise LookupError("The screen could not be photographed.")
            shape = sample.get_caps().get_structure(0)
            width, height, buffer = shape.get_value("width"), shape.get_value("height"), sample.get_buffer()
            data = buffer.extract_dup(0, buffer.get_size())
        finally:
            line.set_state(Gst.State.NULL)
        whole = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, False, 8, width, height, len(data) // height)
        small = min(1, WIDEST / width)
        return whole.scale_simple(int(width * small), int(height * small), GdkPixbuf.InterpType.BILINEAR)

    def around(x, y):
        """The part of a new picture around a place, so that a yes counts only while it still looks the same."""
        now = photograph()
        if not (0 <= x < now.get_width() and 0 <= y < now.get_height()):
            raise LookupError("That place is outside the picture.")
        left, top = min(max(0, x - 40), now.get_width() - 80), min(max(0, y - 20), now.get_height() - 40)
        rows, step, data = [], now.get_rowstride(), now.get_pixels()
        for row in range(top, top + 40):
            rows.append(data[row * step + left * 3:row * step + (left + 80) * 3])
        return b"".join(rows), now

    def picture(request):
        now = photograph()
        portal["picture"] = (now.get_width(), now.get_height())
        done, data = now.save_to_bufferv("jpeg", ["quality"], ["80"])
        return {"picture": base64.b64encode(data).decode(), "width": now.get_width(), "height": now.get_height()}

    def spot(request):
        """What a press at this place would hit: on Wayland only the window in front can be named."""
        if "picture" not in portal:
            raise LookupError("Look at a picture first.")
        found = {**focused(), "control": {"role": "place", "label": "", "about": "", "enabled": True}}
        portal["spot"] = around(request["x"], request["y"])[0]
        return found

    def notify(method, signature, *values):
        bus.call_sync(PORTAL, PORTAL_PATH, "org.freedesktop.portal.RemoteDesktop", method,
                      GLib.Variant(signature, (portal["session"], {}, *values)), None, Gio.DBusCallFlags.NONE, 2000)

    def point_at(request):
        width, height = portal["picture"]
        for step in (.3, .7):   # moving first lets the window notice the pointer; a press right away can get lost
            notify("NotifyPointerMotionAbsolute", "(oa{sv}udd)", portal["stream"], (request["x"] + step) * portal["size"][0] / width,
                   (request["y"] + step) * portal["size"][1] / height)
            time.sleep(.15)

    def press(request):
        if spot_changed(request) or {**focused(), "control": request["expect"]["control"]} != request["expect"]:
            raise LookupError("The screen changed. Look again.")
        width, height = portal["picture"]
        if request.get("to") and not (0 <= request["to"][0] < width and 0 <= request["to"][1] < height):
            raise LookupError("That place is outside the picture.")
        point_at(request)
        if "down" in request:
            for _ in range(abs(request["down"])):
                notify("NotifyPointerAxisDiscrete", "(oa{sv}ui)", 0, 1 if request["down"] > 0 else -1)
                time.sleep(.02)
            return {"done": True}
        how, to, button = request.get("how", "click"), request.get("to"), 0x111 if request.get("how") == "right" else 0x110
        for _ in range(2 if how == "double" else 1):
            notify("NotifyPointerButton", "(oa{sv}iu)", button, 1)
            time.sleep(.03)
            for part in range(1, 13) if how == "drag" else ():   # in small steps, or applications take it for a jump
                notify("NotifyPointerMotionAbsolute", "(oa{sv}udd)", portal["stream"],
                       (request["x"] + (to[0] - request["x"]) * part / 12 + .5) * portal["size"][0] / width,
                       (request["y"] + (to[1] - request["y"]) * part / 12 + .5) * portal["size"][1] / height)
                time.sleep(.02)
            notify("NotifyPointerButton", "(oa{sv}iu)", button, 0)
            time.sleep(.05)
        return {"done": True}

    def spot_changed(request):
        before, now = portal.pop("spot", b""), around(request["x"], request["y"])[0]
        return len(before) != len(now) or sum(abs(a - b) for a, b in zip(before, now)) > 6 * len(now)   # a blinking cursor is less

    def tap(*symbols):
        for state, order in ((1, symbols), (0, reversed(symbols))):
            for symbol in order:
                bus.call_sync(PORTAL, PORTAL_PATH, "org.freedesktop.portal.RemoteDesktop", "NotifyKeyboardKeysym",
                              GLib.Variant("(oa{sv}iu)", (portal["session"], {}, symbol, state)), None, Gio.DBusCallFlags.NONE, 2000)
        time.sleep(.02)

    def write(node, window, text):
        """Some web pages take text only from the keyboard. A new line would press Return there, which can send."""
        if "\n" in text or not allowed() or node.get_component_iface() is None or not node.grab_focus():
            raise LookupError("That field does not take text this way.")
        time.sleep(.15)
        if not has(window, "ACTIVE") or not has(node, "FOCUSED"):
            raise LookupError("That window is not in front, so the text would go elsewhere. Open its application first.")
        tap(*KEYS["select all"])
        for letter in text:
            tap(0xff09 if letter == "\t" else ord(letter) if ord(letter) < 0x100 else 0x01000000 + ord(letter))

    def keys(request):
        if not allowed():
            raise LookupError(NO_KEYS)
        if focused() != request["expect"]:
            raise LookupError("The screen changed. Look again.")
        for _ in range(request["times"]):
            tap(*KEYS[request["keys"]])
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

    orders = {"windows": lambda r: {"windows": listing()}, "look": look, "describe": lambda r: again(r["id"])[1], "act": act,
              "focus": lambda r: focused(), "glance": glance, "picture": picture, "spot": spot, "press": press, "scroll": press, "keys": keys, "permission": lambda r: {"granted": allowed(bool(r.get("ask")))}, "open": launch}
    for line in sys.stdin:
        try:
            request = json.loads(line)
            while GLib.MainContext.default().iteration(False):
                pass
            if portal.get("closed"):   # GNOME's own stop button, in the bar at the top
                raise LookupError("Stopped at the computer. Do nothing more.")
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
