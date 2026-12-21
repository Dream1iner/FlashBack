#!/usr/bin/env python3
"""The disk filter: which attached disks flashpod writes (allow), writes only
after a typed confirmation (confirm), or never writes (deny).

    PYTHONPATH=. python3 scripts/test_disk_allow.py

Runs anywhere (no disk is touched): flashpod.diskallow is pure, and the
macOS pieces are driven with stand-in facts. Covers, from the fixes plan:

* the predicate: a plain card reader ("Storage Device", no reader words),
  one with a reader class or SD icon, a branded one, a multi-slot one, a
  fixed one, USB sticks (DataTraveler, Ultra, Extreme) and a USB SSD
  without SolidState are all confirm -- no reader is allowed by its class
  or its LUNs until one has been checked with ioreg; an SSD with SolidState
  is deny; the iPod by its USB id is allow; FireWire is allow only with an
  Apple/iPod name; flashpod's whole partition table allows, one entry at
  sector 63 doesn't;
* disk images, from the plists captured on a macOS runner
  (scripts/fixtures/hdiutil/): the writable raw image simulate_card.py
  attaches is allow; the read-only UDIF DMG, the system's cryptexes and
  their synthesized APFS containers are not; an image with a URL isn't;
  APFS's "Virtual" is no reason to allow;
* `flashpod disks --json` lists exactly `diskutil list external physical`
  (an attached image is not in it);
* writing: deny refuses; confirm refuses a bare --yes and a non-terminal
  run; --confirmed-reader without the app's live descriptor of that disk
  is an error; with it, confirm is written; a handed-over descriptor for
  another disk refuses;
* M5: is_admin needs a live FLASHPOD_RAW_FD and FLASHPOD_RAW_DEV; open_raw
  never opens another disk while one is handed over;
* M6: a failed `diskutil unmountDisk` with a volume still mounted raises.
"""
import io
import json
import os
import plistlib
import sys
import tempfile
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from flashpod import diskallow, layout  # noqa: E402
from flashpod.platform import macos  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "hdiutil")
fails = []


def check(cond, what):
    print("  %s  %s" % ("ok  " if cond else "FAIL", what))
    if not cond:
        fails.append(what)


def facts(**kw):
    base = {"size": 31 * 10 ** 9, "bus": "USB", "internal": False,
            "solid_state": None, "removable_media": True,
            "media_name": "Storage Device", "usb_vendor": 0x0BDA,
            "usb_product": 0x0129, "io_classes": ["IOMedia"],
            "lun_count": 1, "icon": "", "system": False,
            "apfs_container": False, "virtual": False, "image": None,
            "sector0": None}
    base.update(kw)
    return base


def decision(**kw):
    return diskallow.decide(facts(**kw))[0]


def mbr(entries):
    s = bytearray(512)
    for i, (typ, start, count) in enumerate(entries):
        off = 446 + 16 * i
        s[off + 4] = typ
        s[off + 8:off + 12] = start.to_bytes(4, "little")
        s[off + 12:off + 16] = count.to_bytes(4, "little")
    s[510:512] = b"\x55\xaa"
    return bytes(s)


def t_predicate():
    print("the predicate")
    C, A, D = diskallow.CONFIRM, diskallow.ALLOW, diskallow.DENY
    check(decision() == C, "plain one-slot reader 'Storage Device' -> confirm")
    check(decision(io_classes=["IOMedia", "AppleUSBCardReader"]) == C,
          "reader with AppleUSBCardReader class -> confirm (no ioreg check yet)")
    check(decision(icon="SD.icns") == C, "reader with SD.icns -> confirm")
    check(decision(media_name="Transcend") == C, "branded reader -> confirm")
    check(decision(lun_count=4) == C, "multi-slot reader, 4 LUNs -> confirm")
    check(decision(lun_count=None) == C, "LUNs unread -> confirm, not allow")
    check(decision(removable_media=False) == C, "fixed reader -> confirm")
    check(decision(bus="SD", io_classes=["IOMedia", "AppleSDXC"]) == C,
          "built-in slot (predicate only) -> confirm")
    check(decision(media_name="Extreme", removable_media=False) == C,
          "fixed USB stick Extreme -> confirm")
    for name in ("DataTraveler 3.0", "Ultra", "SanDisk 3.2Gen1"):
        check(decision(media_name=name) == C, "USB stick %s -> confirm" % name)
    check(decision(solid_state=True) == D, "USB SSD with SolidState -> deny")
    check(decision(media_name="Samsung T7") == C,
          "USB SSD without SolidState -> confirm")
    check(decision(usb_vendor=0x05AC, usb_product=0x1203,
                   icon="Removable.icns") == A, "iPod 05ac:1203 -> allow")
    check(decision(usb_vendor=0x05AC, usb_product=0x1209) == A,
          "iPod 5G 05ac:1209 -> allow")
    check(decision(usb_vendor=0x05AC, usb_product=0x8406) == C,
          "an Apple reader that isn't an iPod -> confirm")
    check(decision(bus="FireWire", media_name="Apple iPod",
                   usb_vendor=None, usb_product=None) == A,
          "FireWire + iPod name -> allow")
    check(decision(bus="FireWire", media_name="WD My Book",
                   usb_vendor=None, usb_product=None) == D,
          "FireWire HDD without an iPod name -> deny")
    fw = facts(bus="FireWire", media_name="Apple iPod",
               sector0=mbr([(0x83, 2048, 10 ** 6)]))
    check(diskallow.write_check(fw)[0] == D,
          "FireWire iPod name but no iPod layout at write time -> deny")
    full = mbr([(0x00, layout.FW_START, layout.FW_BLOCKS),
                (0x0B, layout.DATA_START, 10 ** 6)])
    check(decision(sector0=full) == A, "flashpod's whole table -> allow")
    check(decision(sector0=mbr([(0x00, 63, 65536)])) == C,
          "one 0x00 entry at 63 alone -> not allow")
    check(decision(size=0) == D, "empty slot (size 0) -> deny")
    check(decision(internal=True) == D, "internal disk -> deny")
    check(decision(system=True) == D, "system disk -> deny")
    check(decision(apfs_container=True) == D, "APFS container -> deny")
    check(decision(virtual=True, bus="", image=None) == D,
          "Virtual without an image -> deny, never allow")
    check(decision(usb_vendor=0x05AC, usb_product=0x1203,
                   solid_state=True) == D, "deny wins over allow")


def _images(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return plistlib.load(f)["images"]


def _info(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return plistlib.load(f)


def t_images():
    print("disk images, from the captured plists")
    rw = _images("rw-info.plist")
    img = macos.image_facts("disk7", rw)
    check(img is not None and diskallow.image_rule(img),
          "the CI writable raw image (disk7) passes the image rule")
    f = facts(bus="Disk Image", virtual=True, image=img,
              media_name="Disk Image", usb_vendor=None, usb_product=None)
    check(diskallow.decide(f)[0] == diskallow.ALLOW,
          "... and is allow as a whole disk")
    info = _info("rw-diskutil.plist")
    check(info.get("BusProtocol") == "Disk Image"
          and info.get("VirtualOrPhysical") == "Virtual",
          "diskutil calls it Disk Image / Virtual")
    user = [dict(i, **{"owner-uid": 501}) for i in rw]
    check(not diskallow.image_rule(macos.image_facts("disk7", user)),
          "the same image attached by a user, not root -> not allow")
    for d in ("disk3", "disk4", "disk5", "disk6"):
        i = macos.image_facts(d, rw)
        check(i is not None and not diskallow.image_rule(i),
              "the system cryptex %s (read-only, or its APFS container) -> "
              "not allow" % d)
    ro = _images("ro-info.plist")
    i = macos.image_facts("disk7", ro)
    check(i is not None and not diskallow.image_rule(i),
          "the read-only UDIF GUID DMG -> not allow")
    i = macos.image_facts("disk7s1", ro)
    check(i is not None and not diskallow.image_rule(i),
          "a partition of an image -> not allow")
    url = [dict(x, **{"image-path": "https://example.com/card.img"})
           for x in rw]
    check(not diskallow.image_rule(macos.image_facts("disk7", url)),
          "an image with a URL -> not allow")
    check(diskallow.decide(facts(bus="Disk Image", virtual=True,
                                 image={}))[0] == diskallow.DENY,
          "an image hdiutil doesn't list -> deny")


def t_disks_json():
    print("flashpod disks --json")
    from flashpod import cli
    with open(os.path.join(FIX, "rw-list-external-physical.plist"), "rb") as f:
        ext_phys = plistlib.load(f)
    saved = macos._diskutil_plist, macos.disk_facts, macos._diskutil_info
    calls = []

    def fake_plist(args):
        calls.append(tuple(args))
        if tuple(args) == ("list", "external", "physical"):
            return ext_phys
        raise OSError("unexpected diskutil %r" % (args,))
    macos._diskutil_plist = fake_plist
    try:
        plat = macos.MacOSPlatform()
        saved_cur = cli.platform.current
        cli.platform.current = lambda: plat
        out = io.StringIO()
        with redirect_stdout(out):
            rc = cli.cmd_disks(as_json=True)
        cli.platform.current = saved_cur
        doc = json.loads(out.getvalue())
        check(rc == 0 and doc["format"] == diskallow.FORMAT,
              "answers with format %d" % diskallow.FORMAT)
        check(doc["disks"] == [],
              "an attached image (not in external physical) isn't listed")
        check(calls == [("list", "external", "physical")],
              "one `diskutil list external physical`, nothing else: %r"
              % calls)
        # two disks: an iPod and a reader; the SSD is listed as deny
        ext_phys = {"WholeDisks": ["disk6", "disk8", "disk9"]}
        infos = {"disk6": facts(usb_vendor=0x05AC, usb_product=0x1203,
                                media_name="IPOD 4G"),
                 "disk8": facts(),
                 "disk9": facts(solid_state=True, media_name="T7")}
        macos._diskutil_info = lambda dev: {}
        macos.disk_facts = lambda d, info=None, images=None, sector0=False: \
            dict(infos[d], id=d)
        out = io.StringIO()
        cli.platform.current = lambda: plat
        with redirect_stdout(out):
            cli.cmd_disks(as_json=True)
        cli.platform.current = saved_cur
        got = {d["id"]: d["decision"]
               for d in json.loads(out.getvalue())["disks"]}
        check(got == {"disk6": "allow", "disk8": "confirm", "disk9": "deny"},
              "iPod allow, reader confirm, SSD deny: %r" % got)
        picked = [d for d, _ in plat._external_disks()]
        check(picked == ["disk6", "disk8"],
              "the CLI picker offers allow and confirm, not deny: %r" % picked)
    finally:
        macos._diskutil_plist, macos.disk_facts, macos._diskutil_info = saved


class _Exit(Exception):
    pass


def _admit(plat, dev, the_facts, **kw):
    """check_write_admission with stand-in facts; 'ok' or the exit text."""
    saved = macos.disk_facts, macos._system_whole_disks
    macos.disk_facts = lambda d, info=None, images=None, sector0=False: \
        dict(the_facts, id=d)
    macos._system_whole_disks = lambda: set()
    try:
        plat.check_write_admission(dev, **kw)
        return "ok"
    except SystemExit as e:
        return str(e.code)
    finally:
        macos.disk_facts, macos._system_whole_disks = saved


def t_write_gate():
    print("writing: the gate at the moment of the write")
    plat = macos.MacOSPlatform()
    stdin = sys.stdin
    sys.stdin = io.StringIO("")              # not a terminal
    try:
        for k in ("FLASHPOD_RAW_FD", "FLASHPOD_RAW_DEV"):
            os.environ.pop(k, None)
        r = _admit(plat, "/dev/disk8", facts(solid_state=True))
        check(r != "ok" and "refusing" in r, "deny refuses: %s" % r[:60])
        r = _admit(plat, "/dev/disk8", facts(), assume_yes=True)
        check(r != "ok", "confirm + bare --yes refuses")
        r = _admit(plat, "/dev/disk8", facts())
        check(r != "ok", "confirm without a terminal refuses")
        r = _admit(plat, "/dev/disk6", facts(usb_vendor=0x05AC,
                                             usb_product=0x1203),
                   assume_yes=True)
        check(r == "ok", "allow (iPod) with --yes is written")
        r = _admit(plat, "/dev/disk8", facts(), dry_run=True)
        check(r == "ok", "confirm in a dry run only explains")

        # --confirmed-reader without a descriptor: an error
        plat.confirmed_reader = "disk8"
        try:
            plat._confirmed_pair("disk8")
            check(False, "--confirmed-reader without FLASHPOD_RAW_FD errors")
        except SystemExit:
            check(True, "--confirmed-reader without FLASHPOD_RAW_FD errors")

        tmp = tempfile.NamedTemporaryFile()
        fd = os.dup(tmp.fileno())
        os.environ["FLASHPOD_RAW_FD"] = str(fd)
        os.environ["FLASHPOD_RAW_DEV"] = "/dev/disk8"
        saved = macos._fd_is_disk
        try:
            macos._fd_is_disk = lambda f, bsd: f == fd and bsd == "disk8"
            r = _admit(plat, "/dev/disk8", facts(), assume_yes=True)
            check(r == "ok", "confirm + --confirmed-reader + live fd of that "
                             "disk is written")
            plat.confirmed_reader = "disk9"
            r = _admit(plat, "/dev/disk8", facts(), assume_yes=True)
            check(r != "ok", "--confirmed-reader for another disk errors")
            plat.confirmed_reader = None
            r = _admit(plat, "/dev/disk8", facts(), assume_yes=True)
            check(r != "ok", "the app's fd alone (no --confirmed-reader) "
                             "doesn't pass confirm with --yes")
            r = _admit(plat, "/dev/disk9", facts(usb_vendor=0x05AC,
                                                 usb_product=0x1203))
            check(r != "ok", "a descriptor handed over for disk8 refuses a "
                             "write to disk9")
            os.close(fd)
            plat.confirmed_reader = "disk8"
            try:
                plat._confirmed_pair("disk8")
                check(False, "--confirmed-reader with a dead fd errors")
            except SystemExit:
                check(True, "--confirmed-reader with a dead fd errors")
        finally:
            macos._fd_is_disk = saved
            plat.confirmed_reader = None
            for k in ("FLASHPOD_RAW_FD", "FLASHPOD_RAW_DEV"):
                os.environ.pop(k, None)
            tmp.close()
    finally:
        sys.stdin = stdin


def t_is_admin_and_open_raw():
    print("M5: is_admin and open_raw with a handed-over disk")
    plat = macos.MacOSPlatform()
    euid = os.geteuid
    macos.os.geteuid = lambda: 501
    tmp = tempfile.NamedTemporaryFile()
    try:
        fd = os.dup(tmp.fileno())
        os.environ["FLASHPOD_RAW_FD"] = str(fd)
        os.environ.pop("FLASHPOD_RAW_DEV", None)
        check(not plat.is_admin(), "a fd without FLASHPOD_RAW_DEV isn't admin")
        os.environ["FLASHPOD_RAW_DEV"] = "/dev/disk8"
        check(plat.is_admin(), "a live fd with FLASHPOD_RAW_DEV is")
        try:
            plat.open_raw("/dev/disk9", "rb")
            check(False, "open_raw refuses another disk while one is handed over")
        except PermissionError:
            check(True, "open_raw refuses another disk while one is handed over")
        os.close(fd)
        check(not plat.is_admin(), "a dead fd isn't admin")
    finally:
        macos.os.geteuid = euid
        for k in ("FLASHPOD_RAW_FD", "FLASHPOD_RAW_DEV"):
            os.environ.pop(k, None)
        tmp.close()


def t_unmount():
    print("M6: a failed unmountDisk is not swallowed")
    plat = macos.MacOSPlatform()

    class R:
        returncode = 1
        stdout = b"Unmount of disk8 failed: at least one volume could not be unmounted"
    saved = macos.subprocess.run
    macos.subprocess.run = lambda *a, **k: R()
    plat.device_mountpoints = lambda dev: [("/dev/disk8s2", "/Volumes/IPOD")]
    try:
        plat.unmount_all("/dev/disk8", False)
        check(False, "raises while a volume stays mounted")
    except OSError as e:
        check("could not be unmounted" in str(e),
              "raises while a volume stays mounted, with diskutil's reason")
    plat.device_mountpoints = lambda dev: []
    try:
        plat.unmount_all("/dev/disk8", False)
        check(True, "goes on when nothing is left mounted")
    except OSError:
        check(False, "goes on when nothing is left mounted")
    finally:
        macos.subprocess.run = saved


print("disk filter")
for t in (t_predicate, t_images, t_disks_json, t_write_gate,
          t_is_admin_and_open_raw, t_unmount):
    try:
        t()
    except Exception as exc:          # noqa: BLE001 - report and go on
        import traceback
        traceback.print_exc()
        fails.append("%s: %s" % (t.__name__, exc))
print()
if fails:
    print("%d FAILED" % len(fails))
    sys.exit(1)
print("ALL ASSERTIONS PASSED")
