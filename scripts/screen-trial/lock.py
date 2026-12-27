"""Stands in for the lock screen on the private test desktop: locked while the file $D/locked exists.
It also plugs in a keyboard: windows say that they are in front only once one was used."""
import os

from gi.repository import Gio, GLib
X=Gio.DBusNodeInfo.new_for_xml('<node><interface name="org.gnome.ScreenSaver"><method name="GetActive"><arg type="b" direction="out"/></method></interface></node>')
def call(c,s,p,i,m,a,inv): inv.return_value(GLib.Variant("(b)",(os.path.exists(os.environ["D"]+"/locked"),)))
def bus(c,n): c.register_object("/org/gnome/ScreenSaver",X.interfaces[0],call,None,None)
Gio.bus_own_name(Gio.BusType.SESSION,"org.gnome.ScreenSaver",Gio.BusNameOwnerFlags.REPLACE,bus,lambda *_:open(os.environ["D"]+"/lock.log","a").write("up\n"),lambda *_:print("lock name lost",flush=True))


def keyboard():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    ask = lambda path, interface, method, args=None: bus.call_sync("org.gnome.Mutter.RemoteDesktop", path, interface, method, args, None, 0, 5000)
    session = ask("/org/gnome/Mutter/RemoteDesktop", "org.gnome.Mutter.RemoteDesktop", "CreateSession").unpack()[0]
    ask(session, "org.gnome.Mutter.RemoteDesktop.Session", "Start")
    for down in (True, False):   # Shift alone does nothing
        ask(session, "org.gnome.Mutter.RemoteDesktop.Session", "NotifyKeyboardKeysym", GLib.Variant("(ub)", (0xffe1, down)))
    return bus


plugged = keyboard()
GLib.MainLoop().run()
