#!/usr/bin/env python3
"""fix-end checks both FAT copies and the filesystem's size first.

    PYTHONPATH=. python3 scripts/test_endfix_fat2.py

A synthetic card image (MBR + FAT32, made by flashpod.card), with the disk
reported a little smaller than the partition so fix-end has work to do.
endfix.plan must refuse, writing nothing, when the second FAT disagrees
with the first over the clusters that would be cut off, and when the boot
sector's total sectors (tot32) is larger than the partition in the MBR. An
intact card still gets its plan and its fix.
"""
import os
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import synth_fixtures  # noqa: E402
from flashpod import card, endfix  # noqa: E402

fails = []


def check(cond, what):
    print("  %s  %s" % ("ok  " if cond else "FAIL", what))
    if not cond:
        fails.append(what)


work = tempfile.mkdtemp(prefix="endfix-")
fw = synth_fixtures.write_firmware(os.path.join(work, "fw.bin"))
SIZE = 400 * 1000 * 1000


def fresh():
    img = os.path.join(work, "card%d.img" % len(os.listdir(work)))
    card.create_blank(img, SIZE)
    card.flash(img, fw)
    return img


def geometry(f):
    f.seek(0)
    mbr = f.read(512)
    start, length = struct.unpack_from("<II", mbr, 462 + 8)
    f.seek(start * 512)
    boot = f.read(512)
    _bps, _spc, reserved, nfats = struct.unpack_from("<HBHB", boot, 11)
    fatsz, = struct.unpack_from("<I", boot, 36)
    return start, length, reserved, nfats, fatsz


def reported(img):
    # the disk reports less than it holds: the partition now overhangs
    start, length = None, None
    with open(img, "rb") as f:
        start, length, *_ = geometry(f)
    return start + length + 1024     # less than end + TAIL_RESERVE


print("an intact card")
img = fresh()
with open(img, "r+b") as f:
    p = endfix.plan(f, reported(img))
    check(p["needed"], "the plan shortens the partition")

print("the second FAT disagrees at the end")
img = fresh()
total = reported(img)
with open(img, "r+b") as f:
    start, length, reserved, nfats, fatsz = geometry(f)
    check(nfats == 2, "the card has two FATs")
    # copy 2's entry for the last cluster, which fix-end would cut off
    f.seek(start * 512)
    boot = f.read(512)
    spc = boot[13]
    tot32, = struct.unpack_from("<I", boot, 32)
    last = (tot32 - (reserved + nfats * fatsz)) // spc + 1
    f.seek((start + reserved + fatsz) * 512 + last * 4)
    f.write(struct.pack("<I", 0x0FFFFFFF))
    f.flush()
    before = open(img, "rb").read(512)
    try:
        endfix.fix_end(f, total)
        check(False, "refused")
    except endfix.EndFixError as e:
        check("disagree" in str(e), "refused: %s" % e)
check(open(img, "rb").read(512) == before, "the MBR is untouched")

print("tot32 larger than the partition")
img = fresh()
total = reported(img)
with open(img, "r+b") as f:
    start, length, *_ = geometry(f)
    f.seek(start * 512 + 32)
    f.write(struct.pack("<I", length + 100))
    f.flush()
    try:
        endfix.plan(f, total)
        check(False, "refused")
    except endfix.EndFixError as e:
        check("doesn't match" in str(e), "refused: %s" % e)

print()
if fails:
    print("%d FAILED" % len(fails))
    sys.exit(1)
print("ALL ASSERTIONS PASSED")
