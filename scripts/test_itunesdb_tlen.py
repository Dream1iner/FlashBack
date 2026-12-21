#!/usr/bin/env python3
"""A damaged iTunesDB is refused quickly, from its bytes alone.

    PYTHONPATH=. python3 scripts/test_itunesdb_tlen.py

No ffmpeg and no music: the databases are built with itunesdb.serialize and
then broken. Each must raise ValueError (CorruptLibrary to the callers)
within a second, never loop or read past the buffer: a record length of 0
(mhod, mhit, mhsd, mhyp), a length shorter than the header or past the
parent, a string length past its record, and counts (datasets, tracks,
string records, playlists) no buffer that size could hold. struct.error
from a truncated database comes out as ValueError too. The intact database
still parses.
"""
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from flashpod import itunesdb  # noqa: E402
from flashpod.itunesdb import Track  # noqa: E402

fails = []


def check(cond, what):
    print("  %s  %s" % ("ok  " if cond else "FAIL", what))
    if not cond:
        fails.append(what)


def library(n=3):
    lib = itunesdb.Library("iPod")
    for i in range(n):
        t = Track()
        t.id = i + 1
        t.title, t.artist, t.album = "Song %d" % i, "Artist", "Album"
        t.location = ":iPod_Control:Music:F00:fp%06d.mp3" % i
        t.size, t.tracklen, t.filetype = 1000, 1000, "MPEG audio file"
        lib.tracks.append(t)
    return lib


good = itunesdb.serialize(library())
lib = itunesdb.parse_bytes(good)
check(len(lib.tracks) == 3 and lib.tracks[1].title == "Song 1",
      "the intact database parses")


def first(magic, start=0):
    return good.index(magic, start)


def broken(off, value, fmt="<I"):
    b = bytearray(good)
    struct.pack_into(fmt, b, off, value)
    return bytes(b)


def refused(buf, what):
    t0 = time.monotonic()
    try:
        itunesdb.parse_bytes(buf)
        ok = False
    except ValueError:
        ok = True
    except Exception as exc:          # noqa: BLE001
        print("    raised %s: %s" % (type(exc).__name__, exc))
        ok = False
    check(ok and time.monotonic() - t0 < 1.0, what)


mhit = first(b"mhit")
mhod = first(b"mhod", mhit)
mhsd = first(b"mhsd")
mhyp = first(b"mhyp")
refused(broken(mhod + 8, 0), "mhod total length 0")
refused(broken(mhit + 8, 0), "mhit total length 0")
refused(broken(mhsd + 8, 0), "mhsd total length 0")
refused(broken(mhyp + 8, 0), "mhyp total length 0")
refused(broken(mhod + 8, 8), "mhod length shorter than its header")
refused(broken(mhit + 8, 10 ** 6), "mhit length past its dataset")
refused(broken(mhod + 24 + 4, 10 ** 6), "string length past its record")
refused(broken(20, 10 ** 6), "a million datasets claimed")
refused(broken(first(b"mhlt") + 8, 10 ** 6), "a million tracks claimed")
refused(broken(mhit + 12, 10 ** 6), "a million string records claimed")
refused(broken(first(b"mhlp") + 8, 10 ** 6), "a million playlists claimed")
refused(good[:mhod + 10], "a database cut inside a record")
refused(good[:mhit + 30], "a database cut inside a track header")

print()
if fails:
    print("%d FAILED" % len(fails))
    sys.exit(1)
print("ALL ASSERTIONS PASSED")
