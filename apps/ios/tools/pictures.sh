#!/bin/bash
# Starts the built app on one iPhone and one iPad simulator and takes a picture of each, to prove that it opens.
set -euo pipefail
cd "$(dirname "$0")/.."
app=build/Build/Products/Debug-iphonesimulator/Chintu.app
mkdir -p build/pictures
for kind in iPhone iPad; do
  id=$(xcrun simctl list devices available | grep "    $kind" | grep -oE '[0-9A-F-]{36}' | head -1)
  xcrun simctl bootstatus "$id" -b >/dev/null
  xcrun simctl install "$id" "$app"
  xcrun simctl launch "$id" ai.chintu.phone
  sleep 6
  xcrun simctl spawn "$id" launchctl list | grep -q ai.chintu.phone || { echo "The app closed on $kind."; exit 1; }
  xcrun simctl io "$id" screenshot "build/pictures/$kind.png"
  xcrun simctl shutdown "$id"
done
