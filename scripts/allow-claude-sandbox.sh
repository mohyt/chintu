#!/usr/bin/env bash
# Ubuntu: let Claude Code's command sandbox work, which Chintu uses for Read and write chats.
#
#   sudo bash allow-claude-sandbox.sh          replace Ubuntu's AppArmor profile for bubblewrap, then test
#   sudo bash allow-claude-sandbox.sh --undo   put Ubuntu's profile back
#
# The profile is the one in https://code.claude.com/docs/en/sandbox-troubleshooting. With it, any program
# can use bubblewrap to make full user namespaces, which Ubuntu's own profile prevents.
set -euo pipefail

[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
DIR=/etc/apparmor.d
STOCK=bwrap-userns-restrict
OURS=$DIR/bwrap
MARK="# Written by Chintu's allow-claude-sandbox.sh"

undo() {
  if [ -f "$OURS" ] && grep -qF "$MARK" "$OURS"; then
    apparmor_parser -R "$OURS" 2>/dev/null || true
    rm -f "$OURS"
  fi
  rm -f "$DIR/disable/$STOCK"
  if [ -f "$DIR/$STOCK" ]; then apparmor_parser -r "$DIR/$STOCK"; fi
}

if [ "${1:-}" = --undo ]; then undo; echo "Ubuntu's profile is back. Restart Chintu."; exit 0; fi
[ $# = 0 ] || { echo "Unknown option: $1" >&2; exit 2; }
[ -x /usr/bin/bwrap ] || { echo "Install bubblewrap first: apt install bubblewrap socat" >&2; exit 1; }
if [ -e "$OURS" ] && ! grep -qF "$MARK" "$OURS"; then
  echo "$OURS already exists and is not from this script; nothing was changed." >&2; exit 1
fi
if [ -e "$DIR/disable/$STOCK" ] && [ ! -e "$OURS" ]; then
  echo "Ubuntu's profile is already disabled on this computer; nothing was changed." >&2; exit 1
fi

trap 'echo "That did not work; putting Ubuntu'"'"'s profile back." >&2; undo' ERR
if [ -f "$DIR/$STOCK" ]; then
  mkdir -p "$DIR/disable"
  apparmor_parser -R "$DIR/$STOCK" 2>/dev/null || true
  ln -sf "$DIR/$STOCK" "$DIR/disable/$STOCK"
fi
cat > "$OURS" <<EOF
$MARK
abi <abi/4.0>,
include <tunables/global>

profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
  include if exists <local/bwrap>
}
EOF
apparmor_parser -r "$OURS"
# As an ordinary user, the way Chintu runs it: root would pass whatever the profile says.
runuser -u "${SUDO_USER:-nobody}" -- bwrap --ro-bind / / --unshare-user --unshare-pid --proc /proc unshare -U -r true
trap - ERR
echo "The sandbox works. Restart Chintu. To undo: sudo bash $0 --undo"
