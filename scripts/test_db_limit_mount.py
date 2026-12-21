#!/usr/bin/env python3
"""The 1G database limit on `add`: which iPod class lifts it, which stops
the sync, and when the engine asks for the model (exit 3) instead.

    PYTHONPATH=. python3 scripts/test_db_limit_mount.py

No sudo, no ffmpeg, no device. The 1st-3rd generation firmware shows an
empty library past IPOD_DB_SIZE_LIMIT bytes of iTunesDB; 4G and later
don't have that limit. The limit is shrunk here so a handful of WAVs pass
it. Over --mount the class comes from the volume's SysInfo (a temporary
directory stands in for the volume); over --raw from the firmware on the
card (osos load address; a card image with format-3 or format-2
firmware). --usb-class only stops a sync whose sources disagree; it never
lifts the limit. --model is the user's explicit answer.
"""
import contextlib
import io
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import synth_fixtures  # noqa: E402
from flashpod import card, cli, library  # noqa: E402

fails = []


def check(cond, what):
    print("  %s  %s" % ("ok  " if cond else "FAIL", what))
    if not cond:
        fails.append(what)


def run(*argv, env=None):
    """cli.main() in-process; (exit code, stderr text)."""
    saved_argv, saved_env = sys.argv, dict(os.environ)
    sys.argv = ["flashpod"] + list(argv)
    os.environ.update(env or {})
    err, out = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            try:
                rc = cli.main()
            except SystemExit as e:
                rc = e.code
    finally:
        sys.argv = saved_argv
        os.environ.clear()
        os.environ.update(saved_env)
    return rc, err.getvalue() + out.getvalue()


def tracks_in(mount):
    return len(library_of(mount).tracks)


def library_of(mount):
    from flashpod import itunesdb
    return itunesdb.load(mount)


work = tempfile.mkdtemp(prefix="dblimit-")
songs = []
for i in range(6):
    p = os.path.join(work, "song%d.wav" % i)
    synth_fixtures._wav(p, 0.2, 300 + 40 * i)
    songs.append(p)

#: the whole batch is past this, an empty library is well under it
LIMIT = 1600
library.IPOD_DB_SIZE_LIMIT = LIMIT
os.environ.pop("FLASHPOD_DB_LIMIT", None)


def volume(sysinfo=None):
    mount = tempfile.mkdtemp(prefix="vol-", dir=work)
    rc, out = run("init", "--mount", mount)
    assert rc == 0, out
    if sysinfo:
        with open(os.path.join(mount, "iPod_Control", "Device", "SysInfo"),
                  "w") as f:
            f.write("BoardHwName: iPod Q21\nModelNumStr: %s\n" % sysinfo)
    return mount


print("--mount: SysInfo")
m = volume("M9282")
rc, out = run("add", "--mount", m, *songs)
check(rc == 0 and tracks_in(m) == 6,
      "SysInfo 4G (M9282): the 1G limit isn't applied (rc %s)" % rc)

m = volume("MA079")
rc, out = run("add", "--mount", m, *songs)
check(rc == 3 and "need-model" in out and tracks_in(m) == 0,
      "unknown ModelNumStr counts as no SysInfo: exit 3, nothing written")

m = volume("M9585")
rc, out = run("add", "--mount", m, "--model", "4G", *songs)
check(rc == 0 and tracks_in(m) == 6,
      "SysInfo photo + --model 4G: one class, the sync goes on")

m = volume("M8541")
rc, out = run("add", "--mount", m, "--model", "4G", *songs)
check(rc == 1 and "stopped" in out and tracks_in(m) == 0,
      "SysInfo 1G + --model 4G: stopped, nothing written")
rc, out = run("add", "--mount", m, "--model", "4G", *songs,
              env={"FLASHPOD_DB_LIMIT": "0"})
check(rc == 1 and tracks_in(m) == 0,
      "... and FLASHPOD_DB_LIMIT doesn't lift the stop")

m = volume("M8541")
rc, out = run("add", "--mount", m, *songs)
check(rc == 1 and tracks_in(m) == 0 and "past the" in out,
      "SysInfo 1G: the limit stays (no terminal to ask: nothing added)")

print("--mount: no SysInfo")
m = volume()
rc, out = run("add", "--mount", m, *songs)
check(rc == 3 and "need-model" in out and tracks_in(m) == 0,
      "past the limit, class unknown: exit 3 need-model, nothing written")
rc, out = run("add", "--mount", m, "--model", "4G", *songs)
check(rc == 0 and tracks_in(m) == 6,
      "the same add with --model 4G: the limit isn't applied")

m = volume()
rc, out = run("add", "--mount", m, "--model", "3G", *songs)
check(rc == 1 and tracks_in(m) == 0,
      "--model 3G: the limit stays (3G is PP5002, like 1G/2G)")

m = volume()
rc, out = run("add", "--mount", m, "--usb-class", "4g+", *songs)
check(rc == 3 and tracks_in(m) == 0,
      "--usb-class 4g+ alone doesn't lift the limit: exit 3 (a fresh 4G "
      "asks once)")
rc, out = run("add", "--mount", m, "--usb-class", "4g+", "--model", "4G",
              *songs)
check(rc == 0 and tracks_in(m) == 6, "--usb-class 4g+ and --model 4G: lifted")

m = volume()
rc, out = run("add", "--mount", m, "--usb-class", "4g+", "--model", "2G",
              *songs)
check(rc == 1 and "stopped" in out and tracks_in(m) == 0,
      "--usb-class 4g+ and --model 2G: stopped")

m = volume("M8541")
rc, out = run("add", "--mount", m, "--usb-class", "4g+", *songs)
check(rc == 1 and "stopped" in out, "SysInfo 1G and --usb-class 4g+: stopped")

m = volume("M9282")
rc, out = run("add", "--mount", m, "--usb-class", "4g+", *songs)
check(rc == 0 and tracks_in(m) == 6, "SysInfo 4G and --usb-class 4g+: lifted")

m = volume()
rc, out = run("add", "--mount", m, *songs[:1])
check(rc == 0 and tracks_in(m) == 1,
      "under the limit, no class needed: added without asking")

print("--raw: the firmware's osos")


def card_with(fmt):
    img = os.path.join(work, "card%d-%d.img" % (fmt, len(os.listdir(work))))
    card.create_blank(img, 200 * 1000 * 1000)
    fw = synth_fixtures.write_firmware(img + ".fw", fmt=fmt)
    card.flash(img, fw)
    card.init(img, "iPod")
    return img


img = card_with(3)
rc, out = run("add", "--raw", img, *songs)
check(rc == 0, "osos 4G+ (format 3): the limit isn't applied (rc %s)" % rc)

img = card_with(2)
rc, out = run("add", "--raw", img, "--usb-class", "4g+", *songs)
check(rc == 1 and "stopped" in out,
      "osos PP5002 + --usb-class 4g+: stopped")

img = card_with(3)
with open(img, "r+b") as f:          # no firmware the engine can read
    f.seek(63 * 512)
    f.write(b"\0" * 4096)
rc, out = run("add", "--raw", img, "--usb-class", "4g+", *songs)
check(rc == 3 and "need-model" in out,
      "osos unreadable and only --usb-class 4g+: exit 3")

print()
if fails:
    print("%d FAILED" % len(fails))
    sys.exit(1)
print("ALL ASSERTIONS PASSED")
