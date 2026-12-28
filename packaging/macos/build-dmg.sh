#!/usr/bin/env bash
# ELI v2 — package the PyInstaller .app into a drag-to-Applications .dmg.
#
# Prerequisite: `pyinstaller --noconfirm ELI.spec` (produces dist/ELI.app).
# Usage:        bash packaging/macos/build-dmg.sh, with the MACOSX_DEPLOYMENT_TARGET of the build: the oldest
#               macOS the app is for (without it, this Mac's own)
# Output:       dist/ELI_v2-<version>-macos-arm64.dmg on an Apple-chip Mac, -macos-intel.dmg on an
#               Intel one (+ .sha256): the app runs on the kind of Mac it was built on.
#
# Signing: the app is ad-hoc signed (required on Apple Silicon). Distribution
# without Gatekeeper warnings needs a Developer ID certificate + notarization —
# see docs/RELEASE_PIPELINE.md for the manual steps.
set -euo pipefail

fail() { echo "[build-dmg] ERROR: $*" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || fail "this script must run on macOS (uname: $(uname -s))"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APP="$ROOT/dist/ELI.app"
VERSION="$(python3 -c "
import sys, pathlib
sys.path.insert(0, r'$ROOT/packaging/pyinstaller')
import gen_version_info; print(gen_version_info.project_version(pathlib.Path(r'$ROOT')))
")"
[ -n "$VERSION" ] || fail "could not read version from pyproject.toml"
ARCH="$(uname -m)"
case "$ARCH" in
    x86_64) KIND=intel; MACS="Macs with an Intel processor" ;;
    *)      KIND="$ARCH"; MACS="Macs with an Apple chip (M1 or later)" ;;
esac
OLDEST="${MACOSX_DEPLOYMENT_TARGET:-$(sw_vers -productVersion | cut -d. -f1,2)}"
DMG="$ROOT/dist/ELI_v2-${VERSION}-macos-${KIND}.dmg"

[ -d "$APP" ] || fail "dist/ELI.app not found — run: pyinstaller --noconfirm ELI.spec"
[ -x "$APP/Contents/MacOS/ELI" ] || fail "ELI.app is missing its executable — the PyInstaller build is incomplete"

"${PYTHON:-python3}" "$ROOT/packaging/macos/app_check.py" "$APP" --arch "$ARCH" --macos "$OLDEST" \
    || fail "ELI.app would not open on every Mac it is for"

echo "[build-dmg] ad-hoc signing ELI.app (required on Apple Silicon)"
codesign --force --deep --sign - "$APP" || fail "ad-hoc codesign failed"
codesign --verify --deep "$APP" || fail "codesign verification failed"

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"

# A drag-to-Applications dmg has no licence step of its own (unlike the Windows
# installer's pane), so put the terms in the mounted volume where the user drags
# from. `ELI --license` prints the same text from inside the installed app.
for _doc in LICENSE NOTICE THIRD_PARTY_NOTICES.md; do
    if [ -f "$ROOT/$_doc" ]; then
        cp "$ROOT/$_doc" "$STAGE/$_doc"
    else
        fail "$_doc missing from the repo root — the dmg must ship the licence"
    fi
done

# The app is not notarized by Apple (that needs an Apple Developer ID), so macOS stops it the first time it is
# opened. From macOS 15 a right-click > Open no longer lets it through: the way is in System Settings, and the
# volume says so where the app is dragged from.
{ printf 'This ELI is for %s with macOS %s or later.\n' "$MACS" "$OLDEST"
  printf 'Which one a Mac is: Apple menu > About This Mac. "Chip" is an Apple chip, "Processor" is Intel.\n\n'
  cat; } > "$STAGE/Read me first - opening ELI.txt" <<'README'
Opening ELI the first time

1. Drag ELI into the Applications folder, and open it from there.

2. macOS says it cannot verify ELI, because ELI is not notarized by Apple. Click Done
   (not Move to Trash).

3. Open System Settings > Privacy & Security, scroll down to Security, and click
   "Open Anyway" beside the line about ELI. Confirm with your password or Touch ID.
   On macOS 14 and earlier you can instead Control-click ELI in Applications and choose Open.

ELI opens normally from then on. Instead of steps 2 and 3, Terminal can do the same:
    xattr -dr com.apple.quarantine /Applications/ELI.app

ELI asks for the microphone, the camera, screen recording or control of other apps only
when you use the feature that needs it; macOS asks you first each time.
README

echo "[build-dmg] creating $DMG"
rm -f "$DMG"
hdiutil create -volname "ELI v2.0 $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$DMG" \
    || fail "hdiutil create failed"

shasum -a 256 "$DMG" > "$DMG.sha256"
echo "[build-dmg] done: $DMG ($(du -h "$DMG" | cut -f1))"
