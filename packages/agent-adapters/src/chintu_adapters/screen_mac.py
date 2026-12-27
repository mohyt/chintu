"""The hands and eyes of screen control on the Mac: the same orders and answers as `screen_linux.py`.

It reads and uses applications through Accessibility, and sends keys to one application only, so the pointer stays where
it is. macOS lets it do so once the owner has turned on Chintu under Privacy & Security, Accessibility. It holds no rules:
it does what `screen.py` sends it, one JSON line in, one out, and ends with its parent. Pictures, only where the
owner chose them, show one window and need the Mac's Screen Recording permission too.
"""

import base64
import json
import os
import subprocess
import sys
import tempfile
import time

MAX_NODES, MAX_CONTROLS, MAX_LABEL, MAX_VALUE, FULL_VALUE = 4000, 220, 160, 400, 4000
WIDEST = 1280   # pixels; enough to read, and small
NO_PICTURES = ("This Mac does not let Chintu take pictures yet. Its owner turns on Chintu in System Settings, Privacy & Security, "
               "Screen & System Audio Recording.")
NOT_ALLOWED = ("This Mac does not let Chintu use its applications yet. Its owner turns on Chintu in System Settings, "
               "Privacy & Security, Accessibility.")
# The names the rules in screen_gate.py know. A role that is not here keeps its own name, which the rules ask about.
ROLES = {"AXButton": "button", "AXMenuItem": "menu item", "AXMenuBarItem": "menu", "AXMenuButton": "menu", "AXPopUpButton": "combo box",
         "AXCheckBox": "check box", "AXRadioButton": "radio button", "AXTextField": "entry", "AXTextArea": "text", "AXComboBox": "combo box",
         "AXLink": "link", "AXRow": "list item", "AXCell": "table cell", "AXSlider": "slider", "AXDisclosureTriangle": "toggle button",
         "AXStaticText": "label", "AXHeading": "heading"}
SUBROLES = {"AXSecureTextField": "password text", "AXSearchField": "search bar", "AXSwitch": "switch", "AXToggle": "toggle button",
            "AXTabButton": "page tab"}
WINDOW_BUTTONS = {"AXCloseButton": "Close window", "AXMinimizeButton": "Minimize window", "AXZoomButton": "Zoom window",
                  "AXFullScreenButton": "Full screen"}
WORDS = {"label", "heading"}
TEXTS = {"entry", "text", "search bar", "combo box"}
COMMAND, SHIFT, CONTROL = 1 << 20, 1 << 17, 1 << 18
KEYS = {"tab": (48, 0), "shift+tab": (48, SHIFT), "escape": (53, 0), "return": (36, 0), "space": (49, 0), "backspace": (51, 0), "delete": (117, 0),
        "up": (126, 0), "down": (125, 0), "left": (123, 0), "right": (124, 0), "page up": (116, 0), "page down": (121, 0), "home": (115, 0), "end": (119, 0),
        "copy": (8, COMMAND), "cut": (7, COMMAND), "paste": (9, COMMAND), "select all": (0, COMMAND), "undo": (6, COMMAND), "find": (3, COMMAND),
        "new tab": (17, COMMAND), "next tab": (48, CONTROL), "previous tab": (48, CONTROL | SHIFT), "address bar": (37, COMMAND),
        "back": (33, COMMAND), "forward": (30, COMMAND), "reload": (15, COMMAND), "zoom in": (24, COMMAND), "zoom out": (27, COMMAND)}


def role_of(role, subrole, pressable):
    """The rules' name for a control, or None for something that is neither a control nor words."""
    known = SUBROLES.get(subrole) or ROLES.get(role)
    return known or (str(role).removeprefix("AX").lower() or "control" if pressable else None)


def main():
    import AppKit
    import ApplicationServices as AX
    import Quartz
    held, current, shown = {}, [], {}   # id -> element from the last look; [app, element, window] it was in

    def read(element, name):
        error, value = AX.AXUIElementCopyAttributeValue(element, name, None)
        return value if error == 0 else None

    def children(element):
        return list(read(element, "AXChildren") or ())

    def actions(element):
        error, names = AX.AXUIElementCopyActionNames(element, None)
        return list(names or ()) if error == 0 else []

    def settable(element, name):
        error, yes = AX.AXUIElementIsAttributeSettable(element, name, None)
        return error == 0 and bool(yes)

    def clean(value, limit=MAX_LABEL):
        text = " ".join(value.split()) if isinstance(value, str) else ""
        return text if len(text) <= limit else text[:limit] + "…"

    def locked():
        """No signed-in session on this screen, or its lock screen is on."""
        session = Quartz.CGSessionCopyCurrentDictionary()
        return not session or not session.get("kCGSSessionOnConsoleKey") or bool(session.get("CGSSessionScreenIsLocked"))

    def refresh():
        AppKit.NSRunLoop.currentRunLoop().runUntilDate_(AppKit.NSDate.dateWithTimeIntervalSinceNow_(.02))   # else the list of applications is old

    def place(app, window):
        program = " ".join(filter(None, (app.bundleIdentifier(), os.path.basename(app.executableURL().path()) if app.executableURL() else "")))
        return {"app": clean(app.localizedName()), "program": program, "window": clean(read(window, "AXTitle"))}

    def windows():
        found = []
        for app in AppKit.NSWorkspace.sharedWorkspace().runningApplications():
            if app.activationPolicy() != AppKit.NSApplicationActivationPolicyRegular or app.isHidden():
                continue
            element = AX.AXUIElementCreateApplication(app.processIdentifier())
            AX.AXUIElementSetMessagingTimeout(element, 1.5)
            for window in read(element, "AXWindows") or ():
                if not read(window, "AXMinimized"):
                    found.append((app, element, window))
        return found

    def active(app, element, window):
        front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        return front is not None and front.processIdentifier() == app.processIdentifier() and read(element, "AXFocusedWindow") == window

    def describe(element, limit=MAX_VALUE):
        kind, subrole = read(element, "AXRole"), read(element, "AXSubrole")
        role = role_of(kind, subrole, "AXPress" in actions(element))
        if role is None:
            return None
        if role == "label":
            return {"role": role, "label": clean(read(element, "AXValue")) or clean(read(element, "AXTitle")), "about": "", "enabled": True}
        titled = read(element, "AXTitleUIElement")
        names = [WINDOW_BUTTONS.get(subrole, ""), clean(read(element, "AXTitle")), clean(read(element, "AXDescription")),
                 clean(read(titled, "AXValue") or read(titled, "AXTitle")) if titled is not None else ""]
        if role in ("list item", "table cell", "link", "heading") and not any(names):
            names.append(words_in(element))
        names = [name for name in dict.fromkeys(names) if name]
        about = [*names[1:], clean(read(element, "AXHelp")), clean(read(element, "AXPlaceholderValue"))]
        out = {"role": role, "label": names[0] if names else "", "about": "; ".join(a for a in dict.fromkeys(about) if a and a != (names or [""])[0]),
               "enabled": read(element, "AXEnabled") is not False}
        if role in ("check box", "radio button", "toggle button", "switch", "page tab"):
            out["on"] = bool(read(element, "AXValue"))
        elif role in TEXTS and kind != "AXPopUpButton":
            out["value"] = clean(read(element, "AXValue"), limit)
        elif kind == "AXPopUpButton":
            out["about"] = "; ".join(filter(None, (out["about"], clean(read(element, "AXValue")))))
        return out

    def words_in(element, depth=0):
        found = []
        for child in children(element)[:20]:
            found.append(clean(read(child, "AXValue")) if read(child, "AXRole") == "AXStaticText" else words_in(child, depth + 1) if depth < 4 else "")
        return clean(" ".join(filter(None, found)))

    def roots(app, element, window):
        """The window, and the menus of the application in front without the Apple menu, where the computer is shut down."""
        bar = read(element, "AXMenuBar") if active(app, element, window) else None
        return [(window, 0, False)] + [(item, 0, False) for item in (children(bar)[1:] if bar is not None else ())]

    def walk(app, element, window, limit=MAX_VALUE):
        out, stack, seen = [], list(reversed(roots(app, element, window))), 0
        while stack:
            node, depth, inside = stack.pop()
            seen += 1
            if seen > MAX_NODES or len(out) >= MAX_CONTROLS:
                return out, True
            described = describe(node, limit) if node != window else None
            kind = read(node, "AXRole")
            if kind == "AXMenuItem" and not described["label"]:
                continue   # a separator
            if described is not None and (described["role"] not in WORDS or not inside and described["label"]):
                out.append((node, described))
            if kind == "AXMenuBarItem" and not read(node, "AXSelected"):
                continue   # a closed menu: opening it shows its entries
            if depth < 40:
                rows = read(node, "AXVisibleRows") if kind in ("AXTable", "AXOutline", "AXList") else None
                stack.extend((child, depth + 1, inside or described is not None) for child in reversed(list(rows or children(node))[:500]))
        return out, False

    def expose(element, app):
        """Browsers and Electron applications show what is in their pages only when asked."""
        name = (app.bundleIdentifier() or "").casefold()
        AX.AXUIElementSetAttributeValue(element, "AXManualAccessibility", True)
        if any(part in name for part in ("chrome", "chromium", "edgemac", "brave", "vivaldi", "opera")):
            AX.AXUIElementSetAttributeValue(element, "AXEnhancedUserInterface", True)

    def look(request):
        held.clear()
        app, element, window = windows()[request["index"]]
        found = place(app, window)
        if found != request["place"]:
            raise LookupError("The windows changed.")
        current[:] = [app, element, window]
        expose(element, app)
        controls, more = walk(app, element, window)
        out = []
        for number, (node, described) in enumerate(controls, 1):
            if described["role"] not in WORDS:
                held[number] = node
                described["id"] = number
            out.append(described)
        return {"place": found, "controls": out, "more": more}

    def around_fields():
        app, element, window = current
        if app.isTerminated() or read(window, "AXRole") is None:
            raise LookupError("That window is gone. Look again.")
        fields = [d for _, d in walk(app, element, window, FULL_VALUE)[0] if "value" in d or d["role"] == "password text"]
        return {"place": place(app, window), "fields": fields}

    def again(number):
        if number not in held or not current:
            raise LookupError("Look at the screen again first.")
        described = describe(held[number], FULL_VALUE)
        if described is None or read(held[number], "AXRole") is None:
            raise LookupError("That control is gone. Look again.")
        return {**around_fields(), "control": described}

    def focused():
        """Where keys would go: the control with the focus in the window of the last look."""
        if not current:
            raise LookupError("Look at the screen again first.")
        _, element, window = current
        if read(element, "AXFocusedWindow") != window:
            raise LookupError("Another window has the keyboard. Look again.")
        node = read(element, "AXFocusedUIElement")
        described = describe(node, FULL_VALUE) if node is not None else None
        return {**around_fields(), "control": described or {"role": "", "label": "", "about": "", "enabled": True}}

    def tap(code, flags=0, text=None):
        source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(source, code, down)
            Quartz.CGEventSetFlags(event, flags)
            if text is not None:
                Quartz.CGEventKeyboardSetUnicodeString(event, len(text.encode("utf-16-le")) // 2, text)
            Quartz.CGEventPostToPid(current[0].processIdentifier(), event)
            time.sleep(.01)

    def fill(node, text):
        if settable(node, "AXValue") and AX.AXUIElementSetAttributeValue(node, "AXValue", text) == 0:
            for _ in range(10):
                if clean(read(node, "AXValue"), FULL_VALUE) == clean(text, FULL_VALUE):
                    return
                time.sleep(.05)
        # Web pages often take no text this way: put the cursor there and write it. A new line would press Return, which can send.
        if "\n" in text:
            raise LookupError("That field does not take several lines this way.")
        AX.AXUIElementSetAttributeValue(node, "AXFocused", True)
        time.sleep(.1)
        _, element, window = current
        if read(element, "AXFocusedWindow") != window or read(element, "AXFocusedUIElement") != node:
            raise LookupError("That field does not take text this way.")
        tap(*KEYS["select all"])
        for i in range(0, len(text), 16):
            tap(0, 0, text[i:i + 16])

    def act(request):
        if again(request["id"]) != request["expect"]:
            raise LookupError("The screen changed. Look again.")
        node, control = held[request["id"]], request["expect"]["control"]
        if not control["enabled"]:
            raise LookupError("That control is switched off.")
        if request["do"] == "type":
            fill(node, request["text"])
            return {"done": True}
        names = actions(node)
        best = next((name for name in ("AXPress", "AXOpen", "AXConfirm", "AXShowMenu") if name in names), None)
        if control["role"] in TEXTS and read(node, "AXRole") != "AXPopUpButton":
            done = AX.AXUIElementSetAttributeValue(node, "AXFocused", True) == 0
        elif best is not None:
            error = AX.AXUIElementPerformAction(node, best)
            done = error in (0, AX.kAXErrorCannotComplete)   # a button that opens a dialog answers only when it is closed
        else:
            done = settable(node, "AXSelected") and AX.AXUIElementSetAttributeValue(node, "AXSelected", True) == 0
        if not done:
            raise LookupError("That control can't be pressed this way.")
        return {"done": True}

    def keys(request):
        if focused() != request["expect"]:
            raise LookupError("The screen changed. Look again.")
        for _ in range(request["times"]):
            tap(*KEYS[request["keys"]])
        return {"done": True}

    def glance(request):
        """Something that differs when the window in front does; much cheaper than a look."""
        found = next((w for w in windows() if active(*w)), None)
        return {"now": hash(json.dumps([d for _, d in walk(*found)[0]] + [clean(read(found[2], "AXTitle"))])) if found else 0}

    def frame():
        """(number, bounds) of the window looked at last, as the window server knows it."""
        app, element, window = current
        place_, size = read(window, "AXPosition"), read(window, "AXSize")
        found, point = AX.AXValueGetValue(place_, AX.kAXValueCGPointType, None) if place_ else (False, None)
        sized, extent = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None) if size else (False, None)
        if found and sized:
            for info in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or ():
                box = info["kCGWindowBounds"]
                if info["kCGWindowOwnerPID"] == app.processIdentifier() and all(
                        abs(a - b) < 2 for a, b in zip((box["X"], box["Y"], box["Width"], box["Height"]), (point.x, point.y, extent.width, extent.height))):
                    return info["kCGWindowNumber"], (point.x, point.y, extent.width, extent.height)
        raise LookupError("That window is not on the screen.")

    def photograph():
        """(JPEG, image) of that window alone, whatever lies in front of it."""
        if not Quartz.CGPreflightScreenCaptureAccess():
            raise LookupError(NO_PICTURES)
        with tempfile.TemporaryDirectory() as folder:   # private to this user, and gone at once
            file = os.path.join(folder, "window.jpg")
            subprocess.run(["/usr/sbin/screencapture", "-x", "-o", "-t", "jpg", "-l", str(frame()[0]), file], capture_output=True, timeout=8)
            subprocess.run(["/usr/bin/sips", "--resampleHeightWidthMax", str(WIDEST), file], capture_output=True, timeout=8)
            try:
                with open(file, "rb") as handle:
                    data = handle.read()
            except OSError:
                raise LookupError("The window could not be photographed.") from None
        source = Quartz.CGImageSourceCreateWithData(data, None)
        image = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None) if source else None
        if image is None:
            raise LookupError("The window could not be photographed.")
        return data, image

    def around(x, y):
        image = photograph()[1]
        width, height = Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image)
        if not (0 <= x < width and 0 <= y < height):
            raise LookupError("That place is outside the picture.")
        part = Quartz.CGImageCreateWithImageInRect(image, Quartz.CGRectMake(max(0, x - 40), max(0, y - 20), 80, 40))
        rows, step = bytes(Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(part))), Quartz.CGImageGetBytesPerRow(part)
        used = Quartz.CGImageGetWidth(part) * Quartz.CGImageGetBitsPerPixel(part) // 8
        return b"".join(rows[i * step:i * step + used] for i in range(Quartz.CGImageGetHeight(part))), width, height

    def picture(request):
        if not current:
            raise LookupError("Look at the screen again first.")
        data, image = photograph()
        shown["size"] = (Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image))
        return {"picture": base64.b64encode(data).decode(), "width": shown["size"][0], "height": shown["size"][1]}

    def under(x, y):
        """The place on the screen, and the control Accessibility knows there, if any."""
        left, top, wide, high = frame()[1]
        point = (left + (x + .5) * wide / shown["size"][0], top + (y + .5) * high / shown["size"][1])
        error, node = AX.AXUIElementCopyElementAtPosition(current[1], point[0], point[1], None)
        for _ in range(4 if error == 0 else 0):
            described = describe(node, FULL_VALUE) if node is not None else None
            if described is not None and described["role"] not in WORDS:
                return point, node, described
            node = read(node, "AXParent") if node is not None else None
        return point, None, {"role": "place", "label": "", "about": "", "enabled": True}

    def spot(request):
        if not current or "size" not in shown:
            raise LookupError("Look at a picture first.")
        shown["spot"] = around(request["x"], request["y"])[0]
        return {**around_fields(), "control": under(request["x"], request["y"])[2]}

    def wheel(node, point, down):
        """Scroll through the scroll bar: a wheel event sent to one application moves nothing."""
        if node is None:
            node = AX.AXUIElementCopyElementAtPosition(current[1], point[0], point[1], None)[1]
        for _ in range(30):
            if node is None or read(node, "AXRole") in ("AXWindow", "AXApplication"):
                break
            bar = read(node, "AXVerticalScrollBar")
            if bar is not None:
                value = float(read(bar, "AXValue") or 0)
                heights = [AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)[1].height for size in (read(e, "AXSize") for e in (node, *children(node))) if size]
                hidden_part = max(1.0, max(heights) - heights[0])
                AX.AXUIElementSetAttributeValue(bar, "AXValue", max(0.0, min(1.0, value + down * 60 / hidden_part)))
                return {"done": True}
            node = read(node, "AXParent")
        raise LookupError("Nothing scrolls there. Try the page down key.")

    def press(request):
        before, now = shown.pop("spot", b""), around(request["x"], request["y"])[0]
        point, node, control = under(request["x"], request["y"])
        if {**around_fields(), "control": control} != request["expect"] or len(before) != len(now) or (
                sum(abs(a - b) for a, b in zip(before, now)) > 6 * len(now)):   # a blinking cursor is less
            raise LookupError("The screen changed. Look again.")
        how, to = request.get("how", "click"), request.get("to")
        if "down" in request:
            return wheel(node, point, request["down"])
        if node is not None and how == "click":
            held[0] = node
            return act({"id": 0, "do": "click", "expect": request["expect"]})
        source, window = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState if how != "click" else Quartz.kCGEventSourceStatePrivate), frame()[0]
        left, top, wide, high = frame()[1]
        place_ = lambda x, y: (left + (x + .5) * wide / shown["size"][0], top + (y + .5) * high / shown["size"][1])
        if to and not (0 <= to[0] < shown["size"][0] and 0 <= to[1] < shown["size"][1]):
            raise LookupError("That place is outside the picture.")
        button = Quartz.kCGMouseButtonRight if how == "right" else Quartz.kCGMouseButtonLeft
        down, up = ((Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp) if how == "right" else (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp))
        events = [(Quartz.kCGEventMouseMoved, point, 0), (down, point, 1)]
        if how == "drag":
            events += [(Quartz.kCGEventLeftMouseDragged, place_(request["x"] + (to[0] - request["x"]) * part / 12, request["y"] + (to[1] - request["y"]) * part / 12), 1)
                       for part in range(1, 13)]
        events.append((up, events[-1][1], 1))
        if how == "double":
            events += [(down, point, 2), (up, point, 2)]
        # Applications follow only the real pointer for these, so nothing of another program may lie at either place.
        for at in (point, place_(*to)) if to else (point,) if how != "click" else ():
            error, top_ = AX.AXUIElementCopyElementAtPosition(AX.AXUIElementCreateSystemWide(), at[0], at[1], None)
            if error != 0 or AX.AXUIElementGetPid(top_, None)[1] != current[0].processIdentifier():
                raise LookupError("Something else lies in front there. Bring the window to the front first.")
        for kind, at, clicks in events:
            event = Quartz.CGEventCreateMouseEvent(source, kind, at, button)
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, clicks)
            for field in (91, 92):   # the window under the pointer, and the one that can handle it
                Quartz.CGEventSetIntegerValueField(event, field, window)
            if how == "click":
                Quartz.CGEventPostToPid(current[0].processIdentifier(), event)   # the owner's pointer stays where it is
            else:
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            time.sleep(.03)
        return {"done": True}

    def installed(name):
        folders = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
                   os.path.expanduser("~/Applications"))
        files = AppKit.NSFileManager.defaultManager()
        for folder in folders:
            for entry in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
                path = os.path.join(folder, entry)
                if entry.endswith(".app") and name.casefold() in (entry[:-4].casefold(), files.displayNameAtPath_(path).removesuffix(".app").casefold()):
                    return path
        raise LookupError("No application has that name.")

    def launch(request):
        space = AppKit.NSWorkspace.sharedWorkspace()
        if request.get("address"):
            if not space.openURL_(AppKit.NSURL.URLWithString_(request["address"])):
                raise LookupError("That address could not be opened.")
            return {"done": True}
        path = installed(request["name"])
        bundle = AppKit.NSBundle.bundleWithPath_(path)
        if request.get("check"):
            return {"place": {"app": os.path.basename(path)[:-4], "program": (bundle.bundleIdentifier() if bundle else "") or ""}}
        if not space.openURL_(AppKit.NSURL.fileURLWithPath_(path)):
            raise LookupError("That application did not open.")
        return {"done": True}

    def permission(request):
        """Whether the owner allowed it; asking shows macOS's own dialog, which names the application to turn on."""
        if request.get("ask") and os.environ.get("CHINTU_SCREEN_PICTURES") == "1" and not Quartz.CGPreflightScreenCaptureAccess():
            Quartz.CGRequestScreenCaptureAccess()
        return {"granted": bool(AX.AXIsProcessTrustedWithOptions({"AXTrustedCheckOptionPrompt": bool(request.get("ask"))}))}

    orders = {"windows": lambda r: {"windows": [{**place(a, w), "active": active(a, e, w)} for a, e, w in windows()]}, "look": look,
              "describe": lambda r: again(r["id"]), "focus": lambda r: focused(), "glance": glance, "picture": picture, "spot": spot, "press": press, "scroll": press, "act": act, "keys": keys, "open": launch}
    for line in sys.stdin:
        try:
            request = json.loads(line)
            refresh()
            if request["order"] == "permission":
                answer = permission(request)
            elif not AX.AXIsProcessTrusted():
                raise LookupError(NOT_ALLOWED)
            elif locked():
                raise LookupError("The computer is locked or nobody is signed in.")
            else:
                answer = orders[request["order"]](request)
        except IndexError:
            answer = {"error": "The windows changed."}
        except LookupError as error:
            answer = {"error": str(error.args[0])}
        except (AttributeError, TypeError, ValueError, OSError) as error:
            answer = {"error": "The application did not answer.", "class": type(error).__name__}
        sys.stdout.write(json.dumps(answer) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
