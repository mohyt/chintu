#!/bin/bash
# desktop.sh <command…>: runs the command on a private, invisible GNOME desktop with the test app, then removes it.
# Its own message bus, runtime folder and home: it cannot see or touch the desktop you are signed in to. Needs gnome-shell.
set -u
here=$(dirname "$(readlink -f "$0")")
if [ "${1:-}" != --inside ]; then
  D=$(mktemp -d "${TMPDIR:-/tmp}/chintu-screen.XXXXXX"); mkdir -m 700 "$D/run" "$D/home"
  env -i PATH=/usr/bin:/bin HOME="$D/home" OWNER_HOME="$HOME" XDG_RUNTIME_DIR="$D/run" D="$D" TRICK="${TRICK:-}" LANG=C.UTF-8 GTK_A11Y=atspi \
    XDG_CURRENT_DESKTOP=GNOME XDG_SESSION_TYPE=wayland \
    dbus-run-session -- "$0" --inside "$@" 2>"$D/errors"
  result=$?
  fusermount3 -uz "$D/run/doc" 2>/dev/null   # the documents service mounts it
  rm -rf "$D"
  exit $result
fi
shift
gsettings set org.gnome.desktop.interface enable-hot-corners false   # the pointer starts in one
gnome-shell --headless --wayland --no-x11 --virtual-monitor 1280x800 >"$D/shell.log" 2>&1 & shell=$!
for _ in $(seq 75); do [ -S "$XDG_RUNTIME_DIR/wayland-0" ] && break; sleep .2; done
export WAYLAND_DISPLAY=wayland-0
/usr/bin/python3 "$here/lock.py" & lock=$!
# The permission dialog and the pictures: started here in order, since no systemd runs on this bus.
dbus-update-activation-environment WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE
pipewire >/dev/null 2>&1 & pipe=$!
sleep .3; wireplumber >/dev/null 2>&1 & plumber=$!
/usr/libexec/xdg-desktop-portal-gnome >"$D/portal-gnome.log" 2>&1 & dialogs=$!
sleep .7; /usr/libexec/xdg-desktop-portal >"$D/portal.log" 2>&1 & portal=$!
sleep .5
/usr/bin/python3 "$here/app.py" "$D/app.log" & app=$!
for _ in $(seq 75); do grep -qs ready "$D/app.log" && grep -qs up "$D/lock.log" && break; sleep .2; done
gdbus call --session --dest org.gnome.Shell --object-path /org/gnome/Shell --method org.freedesktop.DBus.Properties.Set \
  org.gnome.Shell OverviewActive "<false>" >/dev/null   # it starts there, with no window in front
sleep .7
HOME="$OWNER_HOME" "$@"
result=$?
kill $app $lock $portal $dialogs $plumber $pipe $shell
wait 2>/dev/null
exit $result
