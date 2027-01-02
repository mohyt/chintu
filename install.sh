#!/usr/bin/env bash
# Chintu installer: installs or upgrades Chintu (and its Ataria daily board) on this computer.
# It picks the right package from GitHub Releases, verifies its checksum, stops the running
# Chintu, installs, sets up Ataria if you want it, and starts the tray again.
#
#   curl -fsSL https://raw.githubusercontent.com/mohyt/chintu/main/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/mohyt/chintu/main/install.sh | bash -s -- --pre
#
# Options (each also has an environment variable):
#   --version X.Y.Z[-rcN]  install that release                     CHINTU_VERSION
#   --pre                  newest release, test releases included    CHINTU_PRE=1
#   --file PATH            install a package you already have        CHINTU_PACKAGE
#   --force                reinstall the same version, or downgrade  CHINTU_FORCE=1
#   --no-setup             skip the questions, use the defaults      CHINTU_SETUP=0
#   --ataria / --no-ataria set up Ataria now / skip the question     CHINTU_ATARIA=1|0
#   --ataria-profile PATH  use this ataria.json; no setup questions   CHINTU_ATARIA_PROFILE
#   --no-ataria-runtime    Ataria runs on another computer; this one  CHINTU_ATARIA_RUNTIME=0
#                          only shows its dashboard (no profile here)
#   --no-start             install without starting the tray          CHINTU_NO_START=1
#   --background / --no-background   Linux without a desktop: run as a service  CHINTU_BACKGROUND=1 / 0
#   CHINTU_HOME            keep Chintu's settings, data and notes in this folder
#   GITHUB_TOKEN           for a private repository; without it the GitHub CLI's sign-in is used
#
# While the repository is private, install gh, run `gh auth login`, then:
#   gh api -H 'Accept: application/vnd.github.raw' repos/mohyt/chintu/contents/install.sh | bash
#
# Supports Ubuntu/Debian (amd64, arm64) and macOS on Apple silicon. Tailscale and a Claude Code
# or Codex sign-in are separate; the script checks for them and says what to run.
set -euo pipefail

REPO="mohyt/chintu"
API="https://api.github.com/repos/$REPO"

say() { printf '\033[1;35m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

need() { command -v "$1" > /dev/null 2>&1 || die "$1 is required"; }

usage() {
  cat <<'USAGE'
Install or upgrade Chintu (and its Ataria daily board).

  install.sh [--version X.Y.Z[-rcN] | --pre | --file PATH] [--force]
             [--ataria | --no-ataria | --ataria-profile PATH | --no-ataria-runtime] [--no-setup] [--no-start]
             [--background | --no-background]

  --version   install that release            --pre        newest release, test releases included
  --file      install a package you have      --force      reinstall the same version, or downgrade
  --no-setup  skip the setup questions and use the defaults (chintu-desktop setup asks them later)
  --ataria    set up Ataria now               --no-ataria  skip the Ataria question
  --ataria-profile PATH   use an ataria.json you already have; no setup questions
  --no-ataria-runtime     Ataria runs on another computer: no profile here, just its dashboard
  --no-start  install without starting the tray
  --background     Linux without a desktop session: run Chintu as a service that starts with the
                   computer and shares it on your tailnet (asked when there is a terminal)
  --no-background  do not ask; start Chintu at the next desktop login only
USAGE
}

# A private repository needs a sign-in: GITHUB_TOKEN if set, else the one the GitHub CLI already has.
# The token stays in this process: it is not exported to the programs the installer starts.
github_sign_in() {
  [ -z "${GITHUB_TOKEN:-}" ] || return 0
  command -v gh > /dev/null 2>&1 || return 0
  GITHUB_TOKEN="$(gh auth token --hostname github.com 2> /dev/null < /dev/null)" || GITHUB_TOKEN=""
}

fetch() {  # fetch <url> <output> [accept]
  if [ -n "${GITHUB_TOKEN:-}" ]; then
    curl -fsSL --retry 3 -H "Authorization: Bearer $GITHUB_TOKEN" \
      -H "Accept: ${3:-application/vnd.github+json}" -o "$2" "$1"
  else
    curl -fsSL --retry 3 -H "Accept: ${3:-application/vnd.github+json}" -o "$2" "$1"
  fi
}

# Prints the API download URL of the named asset from a release JSON file. GitHub lists each
# asset's "url" before its "name", so remember the last asset URL and print it on the name match.
asset_url() {
  awk -v want="$2" '
    /"url": *"https:\/\/api\.github\.com\/repos\/.*\/releases\/assets\// {
      u = $0; sub(/.*"url": *"/, "", u); sub(/".*/, "", u) }
    /"name": *"/ { n = $0; sub(/.*"name": *"/, "", n); sub(/".*/, "", n)
      if (n == want && u != "") { print u; exit } }
  ' "$1"
}

# Prints the hex SHA-256 GitHub records for the named asset, if any.
asset_digest() {
  awk -v want="$2" '
    /"name": *"/ { n = $0; sub(/.*"name": *"/, "", n); sub(/".*/, "", n); found = (n == want) }
    found && /"digest": *"sha256:/ { d = $0; sub(/.*"sha256:/, "", d); sub(/".*/, "", d); print d; exit }
  ' "$1"
}

download_asset() {  # download_asset <release.json> <name> <output>
  local url
  url="$(asset_url "$1" "$2")"
  [ -n "$url" ] || die "release $TAG has no asset named $2"
  fetch "$url" "$3" application/octet-stream
}

# vercmp A B prints -1, 0 or 1. Versions are X.Y.Z or X.Y.Z-rcN; a release sorts after its candidates.
vercmp() {
  awk -v a="$1" -v b="$2" '
    function key(v,   parts, rc) {
      rc = 999999
      if (match(v, /-rc[0-9]+$/)) { rc = substr(v, RSTART + 3) + 0; v = substr(v, 1, RSTART - 1) }
      split(v, parts, ".")
      return sprintf("%09d%09d%09d%09d", parts[1], parts[2], parts[3], rc)
    }
    BEGIN { ka = key(a); kb = key(b); print (ka < kb ? -1 : (ka > kb ? 1 : 0)) }'
}

# The Chintu folder is ~/chintu, unless the default of earlier releases ($1) is in use or ~/chintu is
# a source checkout. The app follows the same rule (chintu_desktop.layout.default_home).
default_home() {
  local name
  for name in config/chintu.json gateway.local.json; do
    [ ! -f "$HOME/chintu/$name" ] || { printf '%s' "$HOME/chintu"; return 0; }
  done
  for name in config/chintu.json gateway.local.json desktop.json ataria.json ataria-remote.json state/desktop.json \
              config/ataria.json secrets/ataria-remote.json; do
    [ ! -f "$1/$name" ] || { printf '%s' "$1"; return 0; }
  done
  if [ -e "$HOME/chintu/.git" ]; then printf '%s' "$1"; else printf '%s' "$HOME/chintu"; fi
}

# A file of the Chintu folder: where it belongs ($1), or where an earlier release left it ($2).
chintu_file() {
  if [ -e "$FOLDER/$2" ] && [ ! -e "$FOLDER/$1" ]; then printf '%s' "$FOLDER/$2"; else printf '%s' "$FOLDER/$1"; fi
}

detect_platform() {
  OS="$(uname -s)"
  case "$OS" in
    Linux)
      local distro="" release="" pretty="unknown"
      if [ -r /etc/os-release ]; then
        # A subshell, because os-release defines VERSION and would overwrite ours.
        # shellcheck source=/dev/null
        distro="$(. /etc/os-release && echo " ${ID:-} ${ID_LIKE:-} ")"
        # shellcheck source=/dev/null
        release="$(. /etc/os-release && echo "${VERSION_ID:-}")"
        # shellcheck source=/dev/null
        pretty="$(. /etc/os-release && echo "${PRETTY_NAME:-unknown}")"
      fi
      case "$distro" in
        *" ubuntu "*|*" debian "*) ;;
        *) die "Linux installs need Ubuntu or Debian (found $pretty)" ;;
      esac
      need dpkg
      ARCH="$(dpkg --print-architecture)"
      case "$ARCH" in amd64|arm64) ;; *) die "no Debian package for $ARCH" ;; esac
      # The package bundles wheels for the system Python of these releases (3.12, 3.13, 3.14).
      case "$release" in
        24.04|25.10|26.04|13) ;;
        *) warn "packages are tested on Ubuntu 24.04 and 26.04 and Debian 13; this is $pretty" ;;
      esac
      APP_BIN=/opt/chintu/venv/bin/chintu-desktop
      DEFAULT_FOLDER="$(default_home "${XDG_DATA_HOME:-$HOME/.local/share}/chintu")"
      FOLDER="${CHINTU_HOME:-$DEFAULT_FOLDER}"
      ;;
    Darwin)
      ARCH="$(uname -m)"
      [ "$ARCH" = "arm64" ] || die "only Apple silicon builds are published; build Intel with scripts/package/build-dmg.sh"
      APP_BIN=/Applications/Chintu.app/Contents/MacOS/chintu-desktop
      DEFAULT_FOLDER="$(default_home "$HOME/Library/Application Support/Chintu")"
      FOLDER="${CHINTU_HOME:-$DEFAULT_FOLDER}"
      ;;
    *) die "unsupported system: $OS (Chintu desktop runs on Ubuntu and macOS)" ;;
  esac
}

asset_name() {  # asset_name <version>
  case "$OS" in
    Linux) echo "chintu-desktop_${1}_${ARCH}.deb" ;;
    Darwin) echo "Chintu-${1}-arm64.dmg" ;;
  esac
}

# The installed version in X.Y.Z[-rcN] form, or nothing.
installed_version() {
  case "$OS" in
    Linux) dpkg-query -W -f='${Status} ${Version}\n' chintu-desktop 2> /dev/null \
      | awk '/install ok installed/ { v = $NF; sub(/~rc/, "-rc", v); print v }' ;;
    Darwin) [ -f /Applications/Chintu.app/Contents/Info.plist ] \
      && /usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' /Applications/Chintu.app/Contents/Info.plist 2> /dev/null ;;
  esac
  return 0
}

verify() {  # verify <release.json> <file>
  local expected actual
  expected="$(asset_digest "$1" "$ASSET")"
  if [ -z "$expected" ] && [ -n "$(asset_url "$1" SHA256SUMS)" ]; then
    download_asset "$1" SHA256SUMS "$WORK/SHA256SUMS"
    expected="$(awk -v f="$ASSET" '$2 == f || $2 == "*" f { print $1 }' "$WORK/SHA256SUMS")"
  fi
  if [ -z "$expected" ]; then
    die "release $TAG publishes no checksum for $ASSET, so it cannot be verified; nothing was installed"
  fi
  if command -v sha256sum > /dev/null 2>&1; then
    actual="$(sha256sum "$2" | awk '{print $1}')"
  else
    actual="$(shasum -a 256 "$2" | awk '{print $1}')"
  fi
  [ "$expected" = "$actual" ] || die "checksum mismatch for $ASSET"
  say "Checksum verified"
}

# Picks the release: an explicit version, the newest including test releases, or the latest stable.
choose_release() {
  if [ -n "${CHINTU_VERSION:-}" ]; then
    TAG="v${CHINTU_VERSION#v}"
    fetch "$API/releases/tags/$TAG" "$WORK/release.json" || die "release $TAG not found"
  elif [ "${CHINTU_PRE:-0}" = 1 ]; then
    fetch "$API/releases?per_page=20" "$WORK/releases.json" \
      || die "could not list releases (private repository? run 'gh auth login', or set GITHUB_TOKEN)"
    # Newest first; skip drafts. One key per line, whether GitHub sends pretty or minified JSON.
    TAG="$(tr ',{}' '\n' < "$WORK/releases.json" | awk -F'"' '
      /"tag_name":/ { tag = $4 }
      /"draft": *false/ && tag != "" { print tag; exit }
      /"draft": *true/ { tag = "" }')"
    [ -n "$TAG" ] || die "no published release found"
    fetch "$API/releases/tags/$TAG" "$WORK/release.json" || die "release $TAG not found"
  else
    fetch "$API/releases/latest" "$WORK/release.json" \
      || die "could not read the latest release (private repository? run 'gh auth login', or set GITHUB_TOKEN)"
  fi
  tr ',{}' '\n' < "$WORK/release.json" > "$WORK/release.lines"
  mv "$WORK/release.lines" "$WORK/release.json"
  [ -n "${TAG:-}" ] || TAG="$(awk -F'"' '/"tag_name":/ { print $4; exit }' "$WORK/release.json")"
  VERSION="${TAG#v}"
}

package_from_file() {
  [ -f "$CHINTU_PACKAGE" ] || die "no such file: $CHINTU_PACKAGE"
  ASSET="$(basename "$CHINTU_PACKAGE")"
  case "$OS:$ASSET" in
    Linux:chintu-desktop_*_"$ARCH".deb) VERSION="${ASSET#chintu-desktop_}"; VERSION="${VERSION%_"$ARCH".deb}" ;;
    Darwin:Chintu-*-arm64.dmg) VERSION="${ASSET#Chintu-}"; VERSION="${VERSION%-arm64.dmg}" ;;
    *) die "$ASSET is not a Chintu package for $OS $ARCH" ;;
  esac
  cp "$CHINTU_PACKAGE" "$WORK/$ASSET"
  TAG="v$VERSION"
  warn "installing a local file: its checksum is not checked against a release"
}

# Stops the tray and the gateway it supervises, so the upgrade never leaves old code running.
stop_running() {
  case "$OS" in
    Linux)
      if background_service is-active; then
        say "Stopping the Chintu background service"
        systemctl --user stop chintu.service || true
      fi
      if pgrep -u "$(id -u)" -f '^/opt/chintu/venv/bin/python3? /opt/chintu/venv/bin/chintu-(desktop|gateway)' > /dev/null 2>&1; then
        say "Stopping the running Chintu"
        pkill -u "$(id -u)" -f '^/opt/chintu/venv/bin/python3? /opt/chintu/venv/bin/chintu-(desktop|gateway)' || true
      fi ;;
    Darwin)
      if pgrep -f 'Chintu.app/Contents/MacOS/chintu-desktop' > /dev/null 2>&1; then
        say "Stopping the running Chintu"
        osascript -e 'quit app "Chintu"' > /dev/null 2>&1 || true
        sleep 2
        pkill -f 'Chintu.app/Contents/MacOS/chintu-desktop' 2> /dev/null || true
      fi ;;
  esac
  local _
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    case "$OS" in
      Linux) pgrep -u "$(id -u)" -f '^/opt/chintu/venv/bin/python3? /opt/chintu/venv/bin/chintu-' > /dev/null 2>&1 || return 0 ;;
      Darwin) pgrep -f 'Chintu.app/Contents/MacOS/chintu-desktop' > /dev/null 2>&1 || return 0 ;;
    esac
    sleep 1
  done
  warn "Chintu did not stop within 10 seconds; continuing"
}

restart_after_failure() {
  local code=$?
  if [ "$code" -ne 0 ]; then
    warn "install failed; starting the installed Chintu again"
    start_tray || true
  fi
  rm -rf "$WORK"
}

# Asks for the administrator password up front, so a missing terminal fails before Chintu is stopped.
ensure_admin() {
  case "$OS" in
    Linux) [ "$(id -u)" -eq 0 ] && return 0 ;;
    Darwin) [ -w /Applications ] && return 0 ;;
  esac
  need sudo
  # sudo asks on the terminal itself, so this works under `curl ... | bash` too; it fails without one.
  sudo -v || die "sudo could not ask for your password (no terminal). Nothing was changed. Run the installer in a terminal on this computer, or over SSH with one (ssh -t)."
}

install_linux() {
  local sudo=""
  [ "$(id -u)" -eq 0 ] || { need sudo; sudo=sudo; }
  # apt reads the file as the _apt user, so the folder must be world-readable.
  chmod 755 "$WORK"; chmod 644 "$WORK/$ASSET"
  say "Installing $ASSET (sudo may ask for your password)"
  $sudo apt-get update -qq
  # These only matter with --force or --file: apt refuses an older version, and skips a rebuilt package
  # of the same version, otherwise.
  $sudo apt-get install -y --allow-downgrades --reinstall "$WORK/$ASSET"
  if [ "$(id -u)" -eq 0 ]; then
    warn "ran as root: log in as your user and run 'chintu-desktop install-autostart' and 'chintu-desktop run'"
    return
  fi
  setup_chintu
  finish_linux
  case "${XDG_CURRENT_DESKTOP:-}" in
    *GNOME*) command -v gnome-extensions > /dev/null 2>&1 \
      && ! gnome-extensions list --enabled 2> /dev/null | grep -qi appindicator \
      && warn "enable the AppIndicator extension to see the tray icon: sudo apt install gnome-shell-extension-appindicator, then log out and in" ;;
  esac
  return 0
}

finish_linux() {
  "$APP_BIN" init > /dev/null
  "$APP_BIN" install-autostart > /dev/null
}

install_macos() {
  MOUNT="$WORK/mnt"
  mkdir -p "$MOUNT"
  say "Installing Chintu.app into /Applications"
  hdiutil attach -quiet -nobrowse -readonly -mountpoint "$MOUNT" "$WORK/$ASSET"
  trap 'hdiutil detach -quiet "$MOUNT" 2> /dev/null || true; rm -rf "$WORK"' EXIT
  [ -d "$MOUNT/Chintu.app" ] || die "disk image has no Chintu.app"
  local sudo=""
  [ -w /Applications ] || sudo=sudo
  $sudo rm -rf /Applications/Chintu.app
  $sudo ditto "$MOUNT/Chintu.app" /Applications/Chintu.app
  hdiutil detach -quiet "$MOUNT"
  # The app is ad-hoc signed, not notarized; clear the quarantine flag so Gatekeeper lets it open.
  $sudo xattr -dr com.apple.quarantine /Applications/Chintu.app 2> /dev/null || true
}

# True when questions can be asked. /dev/tty exists without a terminal too (under `!` in an agent,
# cron or CI), and only opening it tells.
have_terminal() {
  { : < /dev/tty > /dev/tty; } 2> /dev/null
}

# `background_service is-enabled|is-active`: the state of the service `chintu-desktop install-service` made.
background_service() {
  command -v systemctl > /dev/null 2>&1 && systemctl --user --quiet "$1" chintu.service 2> /dev/null
}

# No desktop session: run Chintu as a service instead, if the owner wants that.
start_background() {
  local want="${CHINTU_BACKGROUND:-}"
  if [ -z "$want" ] && have_terminal; then
    cat > /dev/tty <<'ASK'

Nobody is logged in to a desktop here, so the tray cannot start. Chintu can run as a service
instead: it starts with the computer, before anyone logs in (sudo turns that on), and shares
the gateway on your tailnet with Tailscale Serve so your phone can reach it.
ASK
    printf 'Run Chintu in the background? (y/n) [y]: ' > /dev/tty
    local answer=""
    read -r answer < /dev/tty || true
    case "$answer" in n|N|no|No) want=0 ;; *) want=1 ;; esac
  fi
  if [ "$want" != 1 ]; then
    say "No desktop session found. Start it with: chintu-desktop run (it also starts at your next login), or without a desktop: chintu-desktop install-service --tailscale-serve"
    return 0
  fi
  "$APP_BIN" install-service --tailscale-serve > /dev/null || { warn "the background service did not start; see: chintu-desktop install-service"; return 1; }
  say "Chintu runs in the background (log: logs/background.log in the Chintu folder)"
  if [ "$(loginctl show-user "$(id -un)" --property=Linger 2> /dev/null)" != "Linger=yes" ]; then
    say "Letting Chintu start at boot without a login (sudo may ask for your password)"
    sudo loginctl enable-linger "$(id -un)" || warn "it starts at your next login only; to change that: sudo loginctl enable-linger $(id -un)"
  fi
  say "Pair your phone with: chintu-desktop pair"
}

# The tray starts a gateway of its own when none answers yet, so the service's gateway goes first.
wait_for_gateway() {
  local _
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    if chintu-desktop status 2> /dev/null | grep '"daemon_running": true' > /dev/null; then return 0; fi
    sleep 1
  done
  warn "the gateway does not answer yet; chintu-desktop services shows its state"
}

# Starts the tray in the desktop session, also when this script runs over SSH.
start_tray() {
  [ "${CHINTU_NO_START:-0}" != 1 ] || { say "Not starting Chintu (--no-start)"; return 0; }
  case "$OS" in
    Darwin)
      # Named outright, so it does not depend on which environment the app is started with.
      if [ -n "${CHINTU_HOME:-}" ]; then
        open -a /Applications/Chintu.app --args --home "$CHINTU_HOME"
      else
        open -a /Applications/Chintu.app
      fi
      say "Chintu is running in the menu bar" ;;
    Linux)
      [ "$(id -u)" -ne 0 ] || return 0
      if background_service is-enabled; then
        if systemctl --user restart chintu.service; then
          say "Chintu runs in the background (chintu-desktop services shows it)"
          wait_for_gateway
        fi
      fi
      local runtime
      runtime="/run/user/$(id -u)"
      if [ -z "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && [ -S "$runtime/bus" ]; then
        # Over SSH: borrow the logged-in desktop session, if there is one.
        if [ -S "$runtime/wayland-0" ]; then export WAYLAND_DISPLAY=wayland-0; fi
        if [ -S /tmp/.X11-unix/X0 ]; then export DISPLAY=:0; fi
        export XDG_RUNTIME_DIR="$runtime" DBUS_SESSION_BUS_ADDRESS="unix:path=$runtime/bus"
      fi
      if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
        # A transient user service outlives this shell (and an SSH session) and gets the session's display.
        local pass=() name
        for name in DISPLAY WAYLAND_DISPLAY XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS XDG_CURRENT_DESKTOP XDG_SESSION_TYPE PATH CHINTU_HOME; do
          [ -z "${!name:-}" ] || pass+=("--setenv=$name=${!name}")
        done
        if ! { command -v systemd-run > /dev/null 2>&1 \
               && systemd-run --user --quiet --collect --unit "chintu-desktop-$$" "${pass[@]}" \
                    chintu-desktop run > /dev/null 2>&1; }; then
          nohup chintu-desktop run > /dev/null 2>&1 &
        fi
        say "Chintu is running in the top panel"
      elif ! background_service is-enabled; then
        start_background
      fi ;;
  esac
}

# The folder `chintu-desktop setup` recorded, unless CHINTU_HOME already names one.
use_recorded_home() {
  local record="$HOME/.config/chintu/home"
  if [ -z "${CHINTU_HOME:-}" ] && [ -s "$record" ]; then
    CHINTU_HOME="$(head -n 1 "$record")"
    export CHINTU_HOME
  fi
  [ -z "${CHINTU_HOME:-}" ] || FOLDER="$CHINTU_HOME"
}

# First install: ask for the Chintu folder, vault, agent folders and permissions. An existing
# configuration is never asked about; `chintu-desktop setup` changes it later.
setup_chintu() {
  use_recorded_home
  [ "${CHINTU_SETUP:-1}" != 0 ] || return 0
  [ ! -f "$(chintu_file config/chintu.json gateway.local.json)" ] || return 0
  # Releases before 0.7.0-rc2 have no such command.
  "$APP_BIN" setup --help > /dev/null 2>&1 || return 0
  if ! have_terminal; then
    say "No terminal, so Chintu uses its default settings. Change them any time with: $APP_BIN setup"
    return 0
  fi
  if "$APP_BIN" setup < /dev/tty > /dev/tty 2>&1; then
    # The answer wins over a CHINTU_HOME this script was started with.
    unset CHINTU_HOME
    FOLDER="$DEFAULT_FOLDER"
    use_recorded_home
  else
    die "Setup was not finished, so nothing was set up or started. Chintu itself is installed; run this installer again to continue."
  fi
}

# This computer only shows the board of the one that runs Ataria.
ataria_elsewhere() {
  PROFILE="$(chintu_file config/ataria.json ataria.json)"
  [ -z "${CHINTU_ATARIA_PROFILE:-}" ] || die "--ataria-profile and --no-ataria-runtime contradict each other"
  [ ! -f "$PROFILE" ] || warn "$PROFILE exists, so Ataria can also run here; remove it if another computer runs Ataria"
  if [ -f "$(chintu_file secrets/ataria-remote.json ataria-remote.json)" ]; then
    say "This computer shows the Ataria dashboard of the computer it is connected to (tray: Open Ataria dashboard)"
  else
    say "Ataria runs on another computer. To show its dashboard here, run this here (replace that-computer):"
    say "  ssh that-computer chintu-desktop pairing-code | $APP_BIN ataria connect -"
  fi
}

# Ataria, the daily board: use a profile you name, keep an existing one, or ask the setup questions.
# Whenever a profile exists the questions are never asked; `chintu-desktop ataria init` edits it later.
setup_ataria() {
  local cli="$APP_BIN"
  PROFILE="$(chintu_file config/ataria.json ataria.json)"
  [ -x "$cli" ] || { warn "cannot find $cli; skipping Ataria"; return 0; }
  # A computer already connected to the one that runs Ataria is not asked again.
  if [ ! -f "$PROFILE" ] && [ -z "${CHINTU_ATARIA:-}${CHINTU_ATARIA_PROFILE:-}" ] \
     && [ -f "$(chintu_file secrets/ataria-remote.json ataria-remote.json)" ]; then
    CHINTU_ATARIA_RUNTIME=0
  fi
  if [ "${CHINTU_ATARIA_RUNTIME:-1}" = 0 ]; then
    ataria_elsewhere
    return 0
  fi
  if [ -n "${CHINTU_ATARIA_PROFILE:-}" ]; then
    local given="${CHINTU_ATARIA_PROFILE/#\~/$HOME}"
    [ -f "$given" ] || die "--ataria-profile: no such file: $given"
    if [ "$(cd "$(dirname "$given")" && pwd -P)/$(basename "$given")" != "$(cd "$(dirname "$PROFILE")" 2> /dev/null && pwd -P)/$(basename "$PROFILE")" ]; then
      mkdir -p "$(dirname "$PROFILE")"
      if [ -f "$PROFILE" ] && ! cmp -s "$given" "$PROFILE"; then
        cp -p "$PROFILE" "$PROFILE.$(date +%Y%m%d-%H%M%S).bak"
        say "Kept your previous Ataria profile as $PROFILE.<date>.bak"
      fi
      (umask 077 && cp "$given" "$PROFILE")
      chmod 600 "$PROFILE"
      say "Using the Ataria profile from $given"
    fi
  fi
  if [ -f "$PROFILE" ]; then
    say "Checking your Ataria setup ($PROFILE)"
    "$cli" ataria doctor || warn "fix the items marked FAIL, then run: chintu-desktop ataria doctor"
    return 0
  fi
  local want="${CHINTU_ATARIA:-}"
  if [ -z "$want" ]; then
    if have_terminal; then
      cat > /dev/tty <<'ASK'

Ataria builds a daily board from your mail, calendar, work and news, and shows it in the
Chintu phone app. Only one of your computers should run it.

  1  Run Ataria on this computer (asks about you, your life and work, and which agents to use)
  2  Ataria runs on another computer; only show its board here
  3  Not now

ASK
      printf 'Choose 1, 2 or 3 [3]: ' > /dev/tty
      local answer=""
      read -r answer < /dev/tty || true
      case "$answer" in
        1) want=1 ;;
        2) ataria_elsewhere; return 0 ;;
        *) want=0 ;;
      esac
    else
      want=0
    fi
  fi
  if [ "$want" = 1 ]; then
    have_terminal || die "Ataria setup asks questions, but there is no terminal; run: chintu-desktop ataria init"
    say "Setting up Ataria"
    "$cli" ataria init < /dev/tty > /dev/tty 2>&1 || warn "Ataria setup did not finish; run it again with: chintu-desktop ataria init"
  else
    say "Ataria is not set up. Set it up any time with: chintu-desktop ataria init"
  fi
}

check_prerequisites() {
  local ts=tailscale
  [ "$OS" = Darwin ] && [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ] \
    && ts=/Applications/Tailscale.app/Contents/MacOS/Tailscale
  if ! command -v "$ts" > /dev/null 2>&1; then
    if [ "$OS" = Linux ]; then
      warn "Tailscale is not installed: curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up"
    else
      warn "Tailscale is not installed: get it from https://tailscale.com/download/mac and sign in"
    fi
  elif [ "$OS" = Linux ] && [ "$(id -u)" -ne 0 ]; then
    # Without operator rights the tray's "Enable Tailscale Serve" fails with "access denied".
    local prefs
    prefs="$(tailscale debug prefs 2> /dev/null || true)"
    if [ -n "$prefs" ] && ! printf '%s' "$prefs" | grep -Eq "\"OperatorUser\": *\"$(id -un)\""; then
      warn "let Chintu turn on Tailscale Serve without sudo: sudo tailscale set --operator=$(id -un)"
    fi
  fi
  [ -d "$HOME/.claude" ] || command -v codex > /dev/null 2>&1 \
    || warn "no Claude Code or Codex sign-in found; install one and run it once to log in"
  return 0
}

parse_args() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --version) [ $# -ge 2 ] || die "--version needs a value"; CHINTU_VERSION="$2"; shift ;;
      --version=*) CHINTU_VERSION="${1#*=}" ;;
      --pre) CHINTU_PRE=1 ;;
      --file) [ $# -ge 2 ] || die "--file needs a path"; CHINTU_PACKAGE="$2"; shift ;;
      --file=*) CHINTU_PACKAGE="${1#*=}" ;;
      --force) CHINTU_FORCE=1 ;;
      --no-setup) CHINTU_SETUP=0 ;;
      --ataria) CHINTU_ATARIA=1 ;;
      --no-ataria) CHINTU_ATARIA=0 ;;
      --ataria-profile) [ $# -ge 2 ] || die "--ataria-profile needs a path"; CHINTU_ATARIA_PROFILE="$2"; shift ;;
      --ataria-profile=*) CHINTU_ATARIA_PROFILE="${1#*=}" ;;
      --no-ataria-runtime) CHINTU_ATARIA_RUNTIME=0 ;;
      --no-start) CHINTU_NO_START=1 ;;
      --background) CHINTU_BACKGROUND=1 ;;
      --no-background) CHINTU_BACKGROUND=0 ;;
      -h|--help) usage; exit 0 ;;
      *) die "unknown option: $1 (see --help)" ;;
    esac
    shift
  done
}

main() {
  parse_args "$@"
  need curl
  need awk
  WORK="$(mktemp -d "${TMPDIR:-/tmp}/chintu-install.XXXXXX")"
  trap 'rm -rf "$WORK"' EXIT
  TAG=""
  detect_platform

  if [ -n "${CHINTU_PACKAGE:-}" ]; then
    package_from_file
  else
    github_sign_in
    choose_release
    ASSET="$(asset_name "$VERSION")"
  fi

  local current
  current="$(installed_version)"
  # A package you name yourself is installed even when its version is the current one.
  if [ -n "${CHINTU_PACKAGE:-}" ] && [ -n "$current" ] && [ "$(vercmp "$current" "$VERSION")" = 0 ]; then CHINTU_FORCE=1; fi
  if [ -n "$current" ] && [ "${CHINTU_FORCE:-0}" != 1 ]; then
    case "$(vercmp "$current" "$VERSION")" in
      0) say "Chintu $VERSION is already installed"
         if [ -f "$(use_recorded_home; chintu_file config/chintu.json gateway.local.json)" ]; then
           setup_chintu; setup_ataria
         else    # an earlier run was left before its settings were saved
           setup_chintu
           if [ "$OS" = Linux ] && [ "$(id -u)" -ne 0 ]; then finish_linux; fi
           setup_ataria; start_tray
         fi
         check_prerequisites; return 0 ;;
      1) say "Chintu $current is installed, newer than $VERSION; nothing to do (--force installs $VERSION anyway)"
         return 0 ;;
    esac
  fi
  say "Chintu ${current:+$current → }$VERSION for $OS $ARCH"

  if [ -z "${CHINTU_PACKAGE:-}" ]; then
    download_asset "$WORK/release.json" "$ASSET" "$WORK/$ASSET"
    verify "$WORK/release.json" "$WORK/$ASSET"
  fi
  ensure_admin
  stop_running
  # If the install fails after Chintu was stopped, start the version that is still installed.
  trap restart_after_failure EXIT
  case "$OS" in
    Linux) install_linux ;;
    Darwin) install_macos ;;
  esac
  trap 'rm -rf "$WORK"' EXIT
  if [ "$OS" = Darwin ]; then setup_chintu; fi
  setup_ataria
  start_tray
  check_prerequisites
  if [ -n "$current" ]; then
    say "Done: upgraded from $current to $VERSION."
  else
    say "Done. Pair your phone from the tray: Pair phone, then scan the QR code in the Chintu app."
  fi
}

# Tests source the functions without running the installer.
if [ "${CHINTU_INSTALL_SOURCED:-0}" != 1 ]; then
  main "$@"
fi
