"""Answers GNOME's permission question on the private test desktop, as its owner would at the computer."""
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402


def walk(node):
    if node is not None:
        yield node
        for i in range(node.get_child_count()):
            yield from walk(node.get_child_at_index(i))


def press(role, name):
    for _ in range(60):
        desktop = Atspi.get_desktop(0)
        for app in (desktop.get_child_at_index(i) for i in range(desktop.get_child_count())):
            if app is not None and "portal-gnome" in (app.get_name() or ""):
                for node in walk(app):
                    if node.get_role_name() == role and name in (node.get_name() or "") and node.get_n_actions():
                        return node.do_action(0)
        time.sleep(.1)
    return False


time.sleep(.5)
press("switch", "Allow Remote")
time.sleep(.3)
press("button", "Share")
