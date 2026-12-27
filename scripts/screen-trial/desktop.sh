#!/bin/bash
# desktop.sh <command…>: runs the command on a private, invisible GNOME desktop with the test app, then removes it.
# Its own message bus, runtime folder and home: it cannot see or touch the desktop you are signed in to. Needs gnome-shell.
set -u
here=$(dirname "$(readlink -f "$0")")
if [ "${1:-}" != --inside ]; then
  D=$(mktemp -d "${TMPDIR:-/tmp}/chintu-screen.XXXXXX"); mkdir -m 700 "$D/run" "$D/home"
  env -i PATH=/usr/bin:/bin HOME="$D/home" OWNER_HOME="$HOME" XDG_RUNTIME_DIR="$D/run" D="$D" TRICK="${TRICK:-}" LANG=C.UTF-8 GTK_A11Y=atspi \
    dbus-run-session -- "$0" --inside "$@" 2>"$D/errors"
  result=$?
  rm -rf "$D"
  exit $result
fi
shift
gnome-shell --headless --wayland --no-x11 --virtual-monitor 1280x800 >"$D/shell.log" 2>&1 & shell=$!
for _ in $(seq 75); do [ -S "$XDG_RUNTIME_DIR/wayland-0" ] && break; sleep .2; done
export WAYLAND_DISPLAY=wayland-0
/usr/bin/python3 "$here/lock.py" & lock=$!
/usr/bin/python3 "$here/app.py" "$D/app.log" & app=$!
for _ in $(seq 75); do grep -qs ready "$D/app.log" && grep -qs up "$D/lock.log" && break; sleep .2; done
sleep .7
HOME="$OWNER_HOME" "$@"
result=$?
kill $app $lock $shell
wait 2>/dev/null
exit $result
