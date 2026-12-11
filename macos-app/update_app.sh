#!/bin/sh
# Updates this clone from GitHub, builds FlashBack and installs it as the
# only copy: /Applications/FlashBack.app (the build/ copy is removed).
#
#   ./update_app.sh            newest main
#   ./update_app.sh BRANCH     a branch, e.g. a pull request's
set -eu
cd "$(dirname "$0")"
BRANCH="${1:-main}"

git fetch origin "$BRANCH"
git checkout -q -B "$BRANCH" FETCH_HEAD
echo "== building $BRANCH at $(git log -1 --format='%h %s')"

osascript -e 'quit app "FlashBack"' 2>/dev/null || true
./build_app.sh --install
rm -rf build/FlashBack.app
echo "== installed /Applications/FlashBack.app ($BRANCH)"
