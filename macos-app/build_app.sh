#!/bin/sh
# Builds build/FlashBack.app: the SwiftUI app plus the flashpod engine
# (PyInstaller build of the Python code in this repo) in Contents/Resources.
# Ad-hoc signed (no Apple Developer ID yet).
#
#   ./build_app.sh                 app + engine
#   ./build_app.sh --skip-engine   app only, reuse build/engine/flashpod
#   ./build_app.sh --install       also copy the app to /Applications
#   ./build_app.sh --zip           also make build/FlashBack-<version>.zip
#                                  (the file to attach to a GitHub release)
# The options can be combined.
set -eu
cd "$(dirname "$0")"
HERE="$(pwd)"
REPO="$(cd .. && pwd)"

SKIP_ENGINE=0 INSTALL=0 ZIP=0
for arg in "$@"; do
    case "$arg" in
        --skip-engine) SKIP_ENGINE=1 ;;
        --install) INSTALL=1 ;;
        --zip) ZIP=1 ;;
        *) echo "unknown option: $arg" >&2; exit 2 ;;
    esac
done

if [ "$SKIP_ENGINE" = 0 ] || [ ! -x build/engine/flashpod ]; then
    echo "== engine (Python -> PyInstaller)"
    if [ ! -x .venv/bin/python ]; then
        python3 -m venv .venv
    fi
    # Only the dependencies, each pinned to the hashes in requirements.txt
    # (pyinstaller, mutagen and everything they pull in): nothing unpinned is
    # downloaded into the build. pip itself is the venv's own, not upgraded.
    # The engine is built from the source in this repo: an installed copy of
    # flashpod in the venv would shadow it (and pip doesn't reinstall while
    # the version number stays the same).
    .venv/bin/pip install --quiet --require-hashes -r requirements.txt
    .venv/bin/pip uninstall --quiet --yes flashpod 2>/dev/null || true
    (cd "$REPO" && "$HERE/.venv/bin/pyinstaller" --noconfirm --clean --log-level WARN \
        --distpath "$HERE/build/engine" --workpath "$HERE/build/pyinstaller" flashpod.spec)
fi

echo "== app (Swift)"
swift build -c release
BIN="$(swift build -c release --show-bin-path)/FlashBack"

APP=build/FlashBack.app
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/FlashBack"
cp Info.plist "$APP/Contents/Info.plist"
cp build/engine/flashpod "$APP/Contents/Resources/flashpod"
cp "$REPO/flashpod/firmware/firmware.json" "$APP/Contents/Resources/firmware.json"
cp Resources/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"

codesign --sign - --force "$APP/Contents/Resources/flashpod"
codesign --sign - --force "$APP"
echo "Built $APP"

if [ "$ZIP" = 1 ]; then
    VERSION="$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' Info.plist)"
    ZIPFILE="build/FlashBack-$VERSION-macos-$(uname -m).zip"
    rm -f "$ZIPFILE"
    ditto -c -k --keepParent "$APP" "$ZIPFILE"
    echo "Zipped $ZIPFILE"
fi

if [ "$INSTALL" = 1 ]; then
    rm -rf /Applications/FlashBack.app
    ditto "$APP" /Applications/FlashBack.app
    echo "Installed /Applications/FlashBack.app"
fi
