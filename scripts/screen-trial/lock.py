"""Stands in for the lock screen on the private test desktop: locked while the file $D/locked exists."""
import os

from gi.repository import Gio, GLib
X=Gio.DBusNodeInfo.new_for_xml('<node><interface name="org.gnome.ScreenSaver"><method name="GetActive"><arg type="b" direction="out"/></method></interface></node>')
def call(c,s,p,i,m,a,inv): inv.return_value(GLib.Variant("(b)",(os.path.exists(os.environ["D"]+"/locked"),)))
def bus(c,n): c.register_object("/org/gnome/ScreenSaver",X.interfaces[0],call,None,None)
Gio.bus_own_name(Gio.BusType.SESSION,"org.gnome.ScreenSaver",Gio.BusNameOwnerFlags.REPLACE,bus,lambda *_:open(os.environ["D"]+"/lock.log","a").write("up\n"),lambda *_:print("lock name lost",flush=True))
GLib.MainLoop().run()
