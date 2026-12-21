#!/usr/bin/env python3
"""`rm` deletes only under iPod_Control/Music, whatever the iTunesDB says.

    PYTHONPATH=. python3 scripts/test_rm_path.py

A track's location is data read off the card. Over a mount it was joined
onto the mount point as-is, so ``:..:..:outside.txt`` deleted a file next
to the volume. Now the location is split after its leading colons, any
empty, ``.`` or ``..`` part is refused, it must sit under
iPod_Control/Music, and its real path must stay there (a symlink can't lead
out). The ordinary location still deletes its file. The same parts check
guards the raw path (RawTarget). No ffmpeg, no device.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from flashpod.target import MountTarget, music_location_parts  # noqa: E402

fails = []


def check(cond, what):
    print("  %s  %s" % ("ok  " if cond else "FAIL", what))
    if not cond:
        fails.append(what)


def refused(t, loc):
    try:
        t.remove_location(loc)
    except OSError:
        return True
    return False


with tempfile.TemporaryDirectory() as root:
    mount = os.path.join(root, "IPOD")
    music = os.path.join(mount, "iPod_Control", "Music", "F00")
    os.makedirs(music)
    song = os.path.join(music, "file.mp3")
    open(song, "w").close()
    outside = os.path.join(root, "outside.txt")
    open(outside, "w").close()
    inside_other = os.path.join(mount, "keep.txt")
    open(inside_other, "w").close()
    t = MountTarget(mount)

    print("rm over a mount")
    t.remove_location(":iPod_Control:Music:F00:file.mp3")
    check(not os.path.exists(song), "the ordinary location deletes its file")
    for loc in (":..:..:outside.txt", ":..:outside.txt",
                ":iPod_Control:Music:..:..:..:outside.txt",
                ":iPod_Control:Music:F00:..:..:..:keep.txt", ":keep.txt",
                ":iPod_Control::Music:F00:x.mp3", ":iPod_Control:Music:.:x",
                ":iPod_Control:Music"):
        check(refused(t, loc), "refuses %s" % loc)
    check(os.path.exists(outside), "the file next to the volume is still there")
    check(os.path.exists(inside_other), "a file on the volume outside Music stays")

    link = os.path.join(music, "link.mp3")
    os.symlink(outside, link)
    check(refused(t, ":iPod_Control:Music:F00:link.mp3"),
          "refuses a symlink that leads out of Music")
    check(os.path.exists(outside), "... and its target stays")

print("the location parts (raw path)")
check(music_location_parts(":iPod_Control:Music:F01:fp000001.mp3")
      == ["iPod_Control", "Music", "F01", "fp000001.mp3"],
      "splits after the leading colon")
for loc in (":..:x", ":iPod_Control:Music:F00:a/b", "::iPod_Control:Music::x"):
    try:
        music_location_parts(loc)
        check(False, "refuses %r" % loc)
    except OSError:
        check(True, "refuses %r" % loc)

print()
if fails:
    print("%d FAILED" % len(fails))
    sys.exit(1)
print("ALL ASSERTIONS PASSED")
