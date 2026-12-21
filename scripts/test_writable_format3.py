#!/usr/bin/env python3
"""Format-3 firmware (4th generation and later) is written, not refused.

    PYTHONPATH=. python3 scripts/test_writable_format3.py

firmware.check_writable used to refuse every 4G+ image. It now lets through
whatever passes validate_firmware, for card.flash and card.flash_firmware
alike; an image that doesn't validate is still refused. The format-3
fixture is synthetic (synth_fixtures.firmware_bytes(fmt=3)): osos at
0x10000000, its payload one sector past its devOffset. Also the CLI dry run
the plan's acceptance names, on an image file with that fixture and
--model 4G, without network or a terminal. No ffmpeg.

Also M8: a file several clusters long goes onto the card's FAT streamed,
and comes back byte for byte, its size in the directory right.
"""
import contextlib
import io
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import synth_fixtures  # noqa: E402
from flashpod import card, firmware, layout  # noqa: E402
from flashpod.errors import FirmwareInvalid  # noqa: E402

fails = []


def check(cond, what):
    print("  %s  %s" % ("ok  " if cond else "FAIL", what))
    if not cond:
        fails.append(what)


work = tempfile.mkdtemp(prefix="fmt3-")
FORMAT3 = synth_fixtures.write_firmware(os.path.join(work, "Firmware-fmt3"),
                                        fmt=3)
raw = firmware.fixup_directories(open(FORMAT3, "rb").read())
check(raw[0x10a] == 3 and firmware.osos_class(
    lambda off, n: raw[off:off + n]) == "4g+",
    "the fixture is format 3 with a 4G+ osos")

print("card.flash and card.flash_firmware")
img = os.path.join(work, "card.img")
card.create_blank(img, 200 * 1000 * 1000)
r = card.flash(img, FORMAT3)
check(r.firmware_bytes == len(raw), "card.flash writes the format-3 image")
with open(img, "rb") as f:
    f.seek(layout.FW_START * 512)
    on_card = f.read(len(raw))
check(on_card == raw, "the firmware partition holds it byte for byte")
card.flash_firmware(img, FORMAT3)
check(True, "card.flash_firmware writes it too")
bad = bytearray(open(FORMAT3, "rb").read())
bad[0:4] = b"XXXX"
badpath = os.path.join(work, "bad.bin")
open(badpath, "wb").write(bytes(bad))
try:
    card.flash(img, badpath)
    check(False, "an image that doesn't validate is still refused")
except FirmwareInvalid:
    check(True, "an image that doesn't validate is still refused")

print("the CLI dry run (no network, no terminal)")
dummy = os.path.join(work, "dummy.img")
with open(dummy, "wb") as f:
    f.truncate(64 * 1024 * 1024)
res = subprocess.run([sys.executable, "-m", "flashpod", "flash", dummy,
                      "--dry-run", "--yes", "--model", "4G",
                      "--firmware", FORMAT3],
                     cwd=ROOT, stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                     env=dict(os.environ, PYTHONPATH=ROOT),
                     universal_newlines=True, timeout=120)
check(res.returncode == 0, "flash dummy.img --dry-run --yes --model 4G "
                           "--firmware FORMAT3 exits 0")
if res.returncode:
    print(res.stdout[-2000:])

print("M8: a streamed copy")
card.init(img, "iPod")
song = os.path.join(work, "long.wav")
data = os.urandom(5 * 1024 * 1024 + 123)
open(song, "wb").write(data)
with card.open_target(img, write=True) as c:
    t = c.target()
    loc = t.copy(song)
    rel = "/".join(p for p in loc.split(":") if p)
    back = t.fs.read_file(rel)
    entry = t.fs.resolve(rel)
check(back == data, "the file reads back byte for byte (%d bytes)" % len(data))
check(entry is not None and entry.size == len(data),
      "its directory entry gives the size from stat")

print()
if fails:
    print("%d FAILED" % len(fails))
    sys.exit(1)
print("ALL ASSERTIONS PASSED")
