#!/bin/sh
# Capture what macOS reports for a writable raw image attached the way
# scripts/simulate_card.py attaches it (hdiutil attach -imagekey
# diskimage-class=CRawDiskImage -nomount), plus a read-only UDZO DMG for
# contrast. The disk-admission rule for images (flashpod/diskallow.py) is
# built from this output; nothing in it is guessed.
#
# Output goes to $OUT (default ./hdiutil-capture). In CI each file is also
# emitted, gzipped and base64'd, as a ::notice annotation so it can be read
# back through the check-runs API.
set -eu
OUT=${OUT:-hdiutil-capture}
mkdir -p "$OUT"
TMP=$(mktemp -d)
IMG="$TMP/flashpod-sim-card.img"
python3 -c "open('$IMG','wb').truncate(2*1000*1000*1000)"

attach_out=$(sudo hdiutil attach -imagekey diskimage-class=CRawDiskImage -nomount "$IMG")
node=$(echo "$attach_out" | awk '/^\/dev\//{print $1; exit}')
bsd=${node#/dev/}
echo "writable raw image attached as $node"
sudo hdiutil info -plist > "$OUT/rw-info.plist"
diskutil info -plist "$node" > "$OUT/rw-diskutil.plist"
ioreg -r -c IOMedia -l -w0 -n "$bsd" > "$OUT/rw-ioreg-media.txt" || true
ioreg -p IOService -t -w0 -l -r -n "$bsd" > "$OUT/rw-ioreg-tree.txt" || true
diskutil list -plist external physical > "$OUT/rw-list-external-physical.plist"
sudo hdiutil detach "$node" || sudo hdiutil detach -force "$node"

# Read-only compressed DMG with a GUID/APFS-ish layout, attached unmounted.
hdiutil create -size 20m -fs HFS+ -volname ROCAP -layout GPTSPUD "$TMP/rw.dmg" >/dev/null
hdiutil convert "$TMP/rw.dmg" -format UDZO -o "$TMP/ro.dmg" >/dev/null
ro_out=$(hdiutil attach -noverify -nomount "$TMP/ro.dmg")
ro_node=$(echo "$ro_out" | awk '/^\/dev\//{print $1; exit}')
echo "read-only dmg attached as $ro_node"
hdiutil info -plist > "$OUT/ro-info.plist"
diskutil info -plist "$ro_node" > "$OUT/ro-diskutil.plist"
hdiutil detach "$ro_node" || hdiutil detach -force "$ro_node"
rm -rf "$TMP"

diskutil list -plist external > "$OUT/list-external.plist" || true
for f in "$OUT"/*; do
  echo "==== $(basename "$f")"
  cat "$f"
done

if [ -n "${GITHUB_ACTIONS:-}" ]; then
  for f in "$OUT"/*; do
    b=$(gzip -9c "$f" | base64 | tr -d '\n')
    echo "::notice title=capture $(basename "$f")::$b"
  done
fi
