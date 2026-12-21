#!/bin/sh
# Updates this clone from GitHub, builds FlashBack and installs it as the
# only copy: /Applications/FlashBack.app (the build/ copy is removed).
#
#   ./update_app.sh            newest main
#   ./update_app.sh BRANCH     a branch, e.g. a pull request's
set -eu
cd "$(dirname "$0")"
BRANCH="${1:-main}"

# Never over local work: a changed, staged or untracked file stops it here,
# before anything moves (`git status --porcelain` lists all three).
if [ -n "$(git status --porcelain)" ]; then
    echo "update_app.sh: this clone has local changes; nothing was updated." >&2
    echo "  Commit or stash them first (git status shows them)." >&2
    exit 1
fi

git fetch origin "$BRANCH"
if git show-ref --verify --quiet "refs/heads/$BRANCH"; then
    # an existing branch only moves forward: a branch that went its own way
    # stops here instead of being reset to GitHub's
    git checkout -q "$BRANCH"
    if ! git merge -q --ff-only FETCH_HEAD; then
        echo "update_app.sh: local $BRANCH has commits GitHub's doesn't; nothing was built." >&2
        exit 1
    fi
else
    git checkout -q -b "$BRANCH" FETCH_HEAD
fi
echo "== building $BRANCH at $(git log -1 --format='%h %s')"

osascript -e 'quit app "FlashBack"' 2>/dev/null || true
./build_app.sh --install
rm -rf build/FlashBack.app
echo "== installed /Applications/FlashBack.app ($BRANCH)"
