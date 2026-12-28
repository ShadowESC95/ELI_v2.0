#!/usr/bin/env bash
# Opens the finished download as a user does: copies the app out of the .dmg or .zip and has macOS open it, which is where
# a Mac says "this application is not supported on this Mac". Starting the program inside the app, as the build's
# own check does, never asks macOS.
#
#   packaging/macos/open_check.sh FILE                        the app opens and is still running a minute later
#   packaging/macos/open_check.sh FILE "test OK" --selftest   opened with those arguments, it says that line
set -euo pipefail

FILE="${1:?the .dmg or .zip to open}"
SAYS="${2:-}"
shift; [ $# -eq 0 ] || shift
WORK="$(mktemp -d)"
MOUNT="$WORK/volume"
APP=""
on_exit() {
    [ -z "$APP" ] || pkill -f "$APP/Contents/MacOS/" 2>/dev/null || true
    hdiutil detach "$MOUNT" -force -quiet 2>/dev/null || true
    rm -rf "$WORK"
}
trap on_exit EXIT
mkdir "$MOUNT"
here="$(uname -m), macOS $(sw_vers -productVersion)"

echo "[open-check] $(basename "$FILE") on $here"
case "$FILE" in
    *.zip) ditto -x -k "$FILE" "$MOUNT" ;;
    *) hdiutil attach "$FILE" -nobrowse -readonly -mountpoint "$MOUNT" -quiet ;;
esac
found="$(find "$MOUNT" -maxdepth 2 -name '*.app' | head -1)"
name="$(basename "$found")"
cp -R "$found" "$WORK/$name"   # the app alone: a user drags only it, and macOS runs a download from a copy of only it
APP="$(cd "$WORK" && pwd -P)/$name"

if [ -n "$SAYS" ]; then
    open -W -n --stdout "$WORK/said.txt" --stderr "$WORK/errors.txt" "$APP" --args "$@" \
        || { echo "::error::macOS would not open $name ($here)"; cat "$WORK/errors.txt" 2>/dev/null || true; exit 1; }
    cat "$WORK/said.txt"
    grep -qF "$SAYS" "$WORK/said.txt" || { echo "::error::$name opened and failed its own test:"; cat "$WORK/errors.txt"; exit 1; }
    exit 0
fi

open -n --stdout "$WORK/said.txt" --stderr "$WORK/errors.txt" "$APP" \
    || { echo "::error::macOS would not open $name ($here)"; exit 1; }
sleep 60
if ! pgrep -f "$APP/Contents/MacOS/" >/dev/null; then
    echo "::error::$name closed within a minute of being opened ($here):"
    cat "$WORK/said.txt" "$WORK/errors.txt"
    exit 1
fi
echo "[open-check] macOS opened $name, and it is still running"
