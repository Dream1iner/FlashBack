"""macOS backend.

Uses ``diskutil`` (with its ``-plist`` output) for enumeration, info, and
unmount/eject, and the BSD ``mount`` command for mounted-filesystem
detection. Raw I/O goes through the unbuffered character device
``/dev/rdiskN`` wrapped in :class:`AlignedRawIO`, since macOS raw devices
require sector-aligned access.

Hardware-tested target: a FireWire-equipped Mac running OS X 10.8+, which
is the native environment for these iPods. Python 3.6 compatible.
"""

import os
import plistlib
import subprocess
import sys

from .base import Platform, AlignedRawIO, Unsupported, SECTOR


def _diskutil_plist(args):
    """Run `diskutil <verb> -plist [operands]` and parse its plist stdout.

    ``-plist`` has to sit immediately after the verb, not at the end of the
    line: `list` and `info` read a trailing argument as the device to act on,
    so appending the flag makes diskutil look for a disk named "-plist" and
    fail ("Could not find disk for -plist"). Only the bare `list` form
    survives being appended, since it has no operand to be confused with.
    """
    out = subprocess.run(["diskutil", args[0], "-plist"] + list(args[1:]),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if out.returncode != 0 or not out.stdout:
        raise OSError("diskutil %s failed: %s"
                      % (" ".join(args), out.stderr.decode("utf-8", "replace").strip()))
    # plistlib.loads exists on 3.4+; fall back to readPlistFromString on ancient builds
    if hasattr(plistlib, "loads"):
        return plistlib.loads(out.stdout)
    return plistlib.readPlistFromString(out.stdout)            # noqa: pragma


def _diskutil_info(dev):
    return _diskutil_plist(["info", dev])


def _whole_disk(dev):
    """/dev/disk2s1 -> disk2 ; /dev/disk2 -> disk2 ; disk2 -> disk2."""
    name = os.path.basename(dev)
    if name.startswith("disk") and "s" in name[4:]:
        name = "disk" + name[4:].split("s", 1)[0]
    return name


def _granted_fd(dev):
    """A descriptor for ``dev``'s whole disk that the caller already holds.

    The Mac app gets one from macOS's authopen (the system's Touch ID or
    password dialog, for that one disk only) and passes it to flashpod as
    FLASHPOD_RAW_FD, with FLASHPOD_RAW_DEV naming the disk. With it flashpod
    needs no root: every raw open of that disk goes through the descriptor.
    Returns the fd number, or None."""
    fd = os.environ.get("FLASHPOD_RAW_FD")
    want = os.environ.get("FLASHPOD_RAW_DEV")
    if not fd or not want:
        return None
    if _bsd_whole(dev) != _bsd_whole(want):
        return None
    try:
        return int(fd)
    except ValueError:
        return None


def _apfs_stores(info):
    """The physical-store disks named by a diskutil info plist, if any."""
    out = set()
    for st in info.get("APFSPhysicalStores") or []:
        node = st.get("APFSPhysicalStore") if isinstance(st, dict) else st
        if node:
            out.add(_whole_disk(node))
    return out


def _system_whole_disks():
    """Every whole disk backing the running system.

    ``diskutil info /`` reports ``ParentWholeDisk`` as the **synthesized APFS
    container** (e.g. ``disk1``), not the physical drive underneath it. So on
    any APFS Mac — which is every Mac since 10.13 — matching on that
    identifier alone leaves the real boot disk (``disk0``) looking like an
    ordinary attached disk. That bit us twice: detection offered to raw-probe
    the system SSD (forcing a pointless sudo prompt on every run), and
    validate_target's "refusing: backs the running system" guard did not fire
    for ``/dev/disk0``. Resolve the container's physical stores too, and check
    membership against the whole set.
    """
    out = set()
    try:
        info = _diskutil_info("/")
    except OSError:
        return out
    parent = info.get("ParentWholeDisk") or ""
    if parent:
        out.add(_whole_disk(parent))
    out |= _apfs_stores(info)
    # The volume plist usually names the stores directly; when it doesn't, the
    # container's own plist does.
    for disk in list(out):
        try:
            out |= _apfs_stores(_diskutil_info("/dev/" + disk))
        except OSError:
            continue
    return out


def _bsd_whole(dev):
    """/dev/rdisk6s2, /dev/disk6, rdisk6, disk6 -> disk6."""
    name = os.path.basename(dev)
    if name.startswith("rdisk"):
        name = name[1:]
    return _whole_disk(name)


def _fd_live(fd):
    import fcntl
    try:
        fcntl.fcntl(fd, fcntl.F_GETFD)
        return True
    except (OSError, ValueError):
        return False


def _env_fd():
    """FLASHPOD_RAW_FD as a live descriptor number with FLASHPOD_RAW_DEV set
    beside it, else None."""
    fd = os.environ.get("FLASHPOD_RAW_FD")
    if not fd or not os.environ.get("FLASHPOD_RAW_DEV"):
        return None
    try:
        fd = int(fd)
    except ValueError:
        return None
    return fd if _fd_live(fd) else None


def _fd_is_disk(fd, bsd):
    """Whether descriptor ``fd`` is open on whole disk ``bsd`` (its raw or
    buffered node): compared by device number, not by what the environment
    says."""
    try:
        have = os.fstat(fd).st_rdev
    except OSError:
        return False
    for node in ("/dev/r" + bsd, "/dev/" + bsd):
        try:
            if os.stat(node).st_rdev == have:
                return True
        except OSError:
            continue
    return False


def external_physical_disks():
    """Whole-disk ids of the attached external physical disks: the same set
    as `diskutil list external physical` (what the Mac app lists). Disk
    images and synthesized APFS containers are not in it. Older diskutil
    without those filters: every physical disk that isn't Internal."""
    try:
        pl = _diskutil_plist(["list", "external", "physical"])
        return list(pl.get("WholeDisks") or [])
    except OSError:
        pass
    try:
        pl = _diskutil_plist(["list"])
    except OSError:
        return []
    out = []
    for d in pl.get("WholeDisks") or []:
        try:
            info = _diskutil_info("/dev/" + d)
        except OSError:
            continue
        if info.get("Internal", info.get("DeviceInternal", True)):
            continue
        if str(info.get("VirtualOrPhysical") or "").lower() == "virtual":
            continue
        out.append(d)
    return out


def _hdiutil_images():
    """`hdiutil info -plist`'s images, or [] when it can't be run."""
    try:
        out = subprocess.run(["hdiutil", "info", "-plist"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError:
        return []
    if out.returncode != 0 or not out.stdout:
        return []
    try:
        pl = plistlib.loads(out.stdout)
    except Exception:                    # noqa: BLE001 - any parse failure
        return []
    return list(pl.get("images") or [])


def image_facts(bsd, images):
    """What diskallow.image_rule needs about the disk image that ``bsd``
    belongs to, from ``images`` (`hdiutil info -plist`'s list), or None
    when no attached image has this disk. See scripts/fixtures/hdiutil/
    for the captured plists these keys come from."""
    for img in images:
        ents = img.get("system-entities") or []
        devs = [os.path.basename(str(e.get("dev-entry") or "")) for e in ents]
        if bsd not in devs:
            continue
        path = str(img.get("image-path") or "")
        alias = str(img.get("image-alias") or "")
        # The attach's whole disk: the shortest dev-entry, which every other
        # entry of the attach (its partitions) extends. Synthesized APFS
        # containers are separate attaches of their own whole disk, with a
        # content-hint naming the container.
        whole = min(devs, key=len) if devs else ""
        ent = ents[devs.index(bsd)]
        hint = str(ent.get("content-hint") or "")
        return {
            "owner_uid": img.get("owner-uid"),
            "path": path,
            "local": bool(path.startswith("/")
                          and "://" not in path and "://" not in alias
                          and not img.get("image-url")),
            "writeable": bool(img.get("writeable")),
            "image_type": str(img.get("image-type") or ""),
            "raw_class": _raw_image_class(img),
            "whole": bsd == whole and "apfs" not in hint.lower(),
            "content_hint": hint,
        }
    return None


def _raw_image_class(img):
    """Whether hdiutil reports ``img`` as attached through the raw image
    class (diskimage-class=CRawDiskImage), from the captured plist's keys."""
    return str(img.get("image-type") or "").lower() in _RAW_IMAGE_TYPES


#: hdiutil's image-type for a CRawDiskImage attach: "read/write" in the
#: captured plist (scripts/fixtures/hdiutil/rw-info.plist). A UDIF image
#: says "UDIF read-only compressed (zlib)" and the like (ro-info.plist);
#: the system's cryptexes carry no image-type at all.
_RAW_IMAGE_TYPES = ("read/write",)


def disk_facts(bsd, info=None, images=None, sector0=False):
    """Everything diskallow.decide uses about whole disk ``bsd``, read
    without root (``info`` is its `diskutil info -plist` when the caller
    has it). ``sector0=True`` adds sector 0 when this process may read it:
    through the descriptor the Mac app handed over for this disk, or as
    root."""
    from . import macos_iokit
    if info is None:
        try:
            info = _diskutil_info("/dev/" + bsd)
        except OSError:
            info = {}
    io = {}
    try:
        io = macos_iokit.disk_facts(bsd)
    except Exception:                    # noqa: BLE001 - unknown stays unknown
        io = {}
    bus = str(info.get("BusProtocol") or info.get("Bus") or "").strip()
    virtual = str(info.get("VirtualOrPhysical") or "").lower() == "virtual"
    facts = {
        "id": bsd,
        "size": int(info.get("TotalSize") or info.get("Size") or 0),
        "bus": bus,
        "internal": info.get("Internal", info.get("DeviceInternal")),
        "solid_state": info.get("SolidState"),
        "removable_media": info.get("RemovableMedia",
                                    info.get("Removable")),
        "media_name": str(info.get("MediaName")
                          or info.get("IORegistryEntryName") or "").strip(),
        "virtual": virtual,
        "apfs_container": bool(info.get("APFSPhysicalStores"))
        or str(info.get("Content") or "") == "Apple_APFS_Container",
        "system": bsd in _system_whole_disks(),
        "usb_vendor": io.get("usb_vendor"),
        "usb_product": io.get("usb_product"),
        "io_classes": io.get("io_classes") or [],
        "lun_count": io.get("lun_count"),
        "max_lun": io.get("max_lun"),
        "icon": str((info.get("IOKitIcon") or {}).get("IOBundleResourceFile")
                    or "") if isinstance(info.get("IOKitIcon"), dict) else "",
        "image": None,
        "sector0": None,
    }
    if virtual or bus.lower() == "disk image":
        imgs = images if images is not None else _hdiutil_images()
        facts["image"] = image_facts(bsd, imgs) or {}
    if sector0:
        facts["sector0"] = _read_sector0(bsd)
    return facts


def _read_sector0(bsd):
    """Sector 0 of ``bsd`` if this process may read it, else None."""
    fd = _env_fd()
    if fd is not None and _fd_is_disk(fd, bsd):
        try:
            return os.pread(fd, SECTOR, 0)
        except OSError:
            return None
    if os.geteuid() != 0:
        return None
    try:
        raw = os.open("/dev/r" + bsd, os.O_RDONLY)
    except OSError:
        return None
    try:
        return os.pread(raw, SECTOR, 0)
    except OSError:
        return None
    finally:
        os.close(raw)


def _json_snapshot(snap):
    """diskallow.snapshot with JSON-safe values (lists stay lists)."""
    return {k: (list(v) if isinstance(v, tuple) else v)
            for k, v in snap.items()}


class MacOSPlatform(Platform):
    name = "macos"

    # -- privilege --------------------------------------------------------
    def is_admin(self):
        # A disk handed over by the Mac app (see _granted_fd) is enough --
        # when the descriptor is really open and names its disk. Which disk
        # isn't known yet here; validate_target and open_raw check that.
        return os.geteuid() == 0 or _env_fd() is not None

    def privilege_hint(self):
        return "Run with sudo to write to a disk."

    # -- device discovery / selection -------------------------------------
    def _external_disks(self):
        """External whole disks the filter doesn't deny, as (id, info):
        the same set and the same decision as `flashpod disks --json`."""
        from .. import diskallow
        images = None
        out = []
        for d in external_physical_disks():
            try:
                info = _diskutil_info("/dev/" + d)
            except OSError:
                continue
            facts = disk_facts(d, info, images)
            decision, _why = diskallow.decide(facts)
            if decision == diskallow.DENY:
                continue
            info = dict(info)
            info["FlashpodDecision"] = decision
            out.append((d, info))
        return out

    def disks_report(self):
        """`flashpod disks`: every external physical whole disk with the
        filter's decision. Not root: no sector 0 is read."""
        from .. import diskallow
        out = []
        for d in external_physical_disks():
            try:
                info = _diskutil_info("/dev/" + d)
            except OSError:
                continue
            facts = disk_facts(d, info)
            decision, why = diskallow.decide(facts)
            out.append({
                "id": d,
                "decision": decision,
                "reasons": why,
                "size": facts["size"],
                "mediaName": facts["media_name"],
                "busProtocol": facts["bus"],
                "removableMedia": facts["removable_media"],
                "usbVendor": facts["usb_vendor"],
                "usbProduct": facts["usb_product"],
                "lunCount": facts["lun_count"],
                "snapshot": _json_snapshot(diskallow.snapshot(facts)),
            })
        return out

    def choose_device(self):
        from .. import ipod_flash
        color = ipod_flash.color

        def render(disks):
            print(color("\nAttached external disks:\n", ipod_flash.C_CYN),
                  file=sys.stderr)
            for i, (d, info) in enumerate(disks):
                size = int(info.get("TotalSize") or info.get("Size") or 0)
                name = (info.get("MediaName") or info.get("IORegistryEntryName")
                        or "").strip() or "disk"
                tag = "" if info.get("FlashpodDecision") != "confirm" \
                    else "  (needs CARD READER confirmation)"
                print("  [%d] /dev/%-7s  %10s  %s%s" %
                      (i, d, ipod_flash.fmt_size(size), name, tag),
                      file=sys.stderr)
            print(file=sys.stderr)

        def to_path(item):
            d, info = item
            size = int(info.get("TotalSize") or info.get("Size") or 0)
            return ("/dev/" + d) if size else None   # 0 = empty reader slot

        return ipod_flash.pick_device(
            self._external_disks, render, to_path,
            "No external disks found. Plug in the card reader and retry.")

    def device_sectors(self, dev):
        # real file/image -> just its size
        if os.path.isfile(dev):
            return os.path.getsize(dev) // SECTOR
        try:
            info = _diskutil_info(dev)
            total = int(info.get("TotalSize") or info.get("Size") or 0)
            if total:
                return total // SECTOR
        except (OSError, ValueError):
            pass
        try:
            with open(dev, "rb") as f:
                return f.seek(0, os.SEEK_END) // SECTOR
        except OSError:
            return 0

    def device_mountpoints(self, dev):
        disk = _whole_disk(dev)
        out = []
        for d, mp, _fs in self.mounted_filesystems():
            base = os.path.basename(d)
            if base == disk or base.startswith(disk + "s"):
                out.append((d, mp))
        return out

    def partition_node(self, dev, index):
        # Always 'sN' here -- macOS has no 'pN' nodes at all, so the Linux
        # convention silently yields a path that can never exist.
        return "%ss%d" % (dev, index)

    def fat_mount_cmd(self, part, mnt):
        # mount(8) on macOS will not probe an unmounted FAT slice; name the
        # filesystem or it fails with "unknown special file or file system".
        return ["mount", "-t", "msdos", part, mnt]

    def validate_target(self, dev, dry_run):
        from .. import ipod_flash
        color, red = ipod_flash.color, ipod_flash.C_RED
        if not (os.path.exists(dev) or os.path.exists("/dev/r" + os.path.basename(dev))):
            sys.exit(color("no such device: " + dev, red))
        name = os.path.basename(dev)
        if name.startswith("disk") and "s" in name[4:]:
            sys.exit(color("refusing a partition (%s); pass the whole disk "
                           "(/dev/%s)." % (dev, _whole_disk(dev)), red))
        # never the boot disk — including the physical store under an APFS
        # container, which ParentWholeDisk alone does not name.
        if _whole_disk(dev) in _system_whole_disks():
            sys.exit(color("refusing: %s backs the running system." % dev, red))
        self.check_write_admission(dev, assume_yes=self._assume_yes,
                                   dry_run=dry_run)

    #: set by ipod_flash.flash / cmd_fix_end before validate_target
    _assume_yes = False

    def check_write_admission(self, dev, assume_yes=False, dry_run=False):
        """The disk filter (flashpod.diskallow), at the moment of writing.

        deny: refused. allow: written. confirm: written only with
        ``--confirmed-reader diskN`` AND the Mac app's live descriptor for
        that same disk (FLASHPOD_RAW_FD), or -- on a terminal, without
        --yes -- after the user types CARD READER diskN. A bare --yes
        never writes a confirm disk. A handed-over descriptor must be this
        disk's: otherwise nothing is opened behind its back."""
        from .. import diskallow
        from .. import ipod_flash
        color, red = ipod_flash.color, ipod_flash.C_RED
        bsd = _bsd_whole(dev)
        if os.environ.get("FLASHPOD_RAW_FD"):
            fd = _env_fd()
            if fd is None or _granted_fd(dev) is None or \
                    not _fd_is_disk(fd, bsd):
                sys.exit(color(
                    "refusing: the disk access handed over (FLASHPOD_RAW_FD "
                    "for %s) is not a live descriptor of %s."
                    % (os.environ.get("FLASHPOD_RAW_DEV") or "?", bsd), red))
        pair = self._confirmed_pair(bsd)
        facts = disk_facts(bsd, sector0=True)
        decision, why = diskallow.write_check(facts)
        what = "%s (%s, %s)" % (bsd, facts["media_name"] or "no name",
                                ipod_flash.fmt_size(facts["size"]))
        if decision == diskallow.DENY:
            sys.exit(color("refusing %s: %s." % (what, "; ".join(why)), red))
        if decision == diskallow.ALLOW or pair:
            return
        # confirm
        print(color("\n  %s is not known to be an iPod or a card reader: %s."
                    % (what, "; ".join(why)), ipod_flash.C_YEL),
              file=sys.stderr)
        if dry_run:
            print("  (dry run: a real run asks you to type CARD READER %s)"
                  % bsd, file=sys.stderr)
            return
        if assume_yes or not sys.stdin.isatty():
            sys.exit(color(
                "refusing %s without a typed confirmation: run it on a "
                "terminal without --yes and type CARD READER %s, or use the "
                "FlashBack app." % (bsd, bsd), red))
        print("  Continue only if it is a card reader with a card in it -- "
              "not a USB stick,\n  not a drive.", file=sys.stderr)
        want = "CARD READER %s" % bsd
        try:
            got = input(color('  Type "%s" to continue: ' % want, red)).strip()
        except (EOFError, KeyboardInterrupt):
            got = ""
        if got != want:
            sys.exit("Confirmation did not match. Aborted.")

    def _confirmed_pair(self, bsd):
        """True when --confirmed-reader names ``bsd`` and the Mac app's live
        descriptor is open on that same disk. --confirmed-reader without
        that descriptor is an error, not a skipped confirmation."""
        want = self.confirmed_reader
        if not want:
            return False
        from .. import ipod_flash
        fd = _env_fd()
        if (_bsd_whole(want) != bsd or fd is None
                or _bsd_whole(os.environ.get("FLASHPOD_RAW_DEV", "")) != bsd
                or not _fd_is_disk(fd, bsd)):
            sys.exit(ipod_flash.color(
                "--confirmed-reader %s needs the disk access FlashBack hands "
                "over for that same disk (a live FLASHPOD_RAW_FD of %s)."
                % (want, bsd), ipod_flash.C_RED))
        return True

    # -- mutation around the raw write ------------------------------------
    def unmount_all(self, dev, dry):
        """`diskutil unmountDisk`; raises OSError with diskutil's reason
        when it fails (a busy volume), so nothing is written under a mount."""
        if dry:
            return
        res = subprocess.run(["diskutil", "unmountDisk",
                              "/dev/" + _whole_disk(dev)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if res.returncode != 0:
            why = res.stdout.decode("utf-8", "replace").strip()
            if self.device_mountpoints(dev):
                raise OSError("diskutil unmountDisk %s failed: %s"
                              % (_whole_disk(dev), why))
            # nothing is left mounted, whatever diskutil's exit code says
            # (an iPod can power down as its last volume goes): say so and
            # go on
            print("flashpod: diskutil unmountDisk %s: %s (nothing is left "
                  "mounted)" % (_whole_disk(dev), why or "failed"),
                  file=sys.stderr)

    def wipe_signatures(self, dev, dry):
        return  # the raw zeroing in write_layout is enough on macOS

    def reread_partition_table(self, dev):
        # macOS re-probes on its own; nudge it so /Volumes repopulates.
        subprocess.run(["diskutil", "list", "/dev/" + _whole_disk(dev)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def flush_buffers(self, dev):
        subprocess.run(["sync"])

    def eject(self, dev, dry):
        if dry:
            return
        fd = _granted_fd(dev)
        if fd is not None:
            # our handed-over descriptor would keep the disk busy
            try:
                os.close(fd)
            except OSError:
                pass
            os.environ.pop("FLASHPOD_RAW_FD", None)
        subprocess.run(["sync"])
        subprocess.run(["diskutil", "eject", "/dev/" + _whole_disk(dev)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def eject_checked(self, dev):
        """diskutil reports *why* it won't eject — "Disk in use by process ..."
        or the name of the dissenting process — which is the useful half of the
        answer, so pass it back rather than discarding it as eject() does."""
        subprocess.run(["sync"])
        res = subprocess.run(["diskutil", "eject", "/dev/" + _whole_disk(dev)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        detail = res.stdout.decode("utf-8", "replace").strip()
        if res.returncode != 0:
            return False, detail
        # diskutil is synchronous, but confirm rather than trust the exit code:
        # this answers "is it safe to unplug?", and a stale mount makes that a lie.
        return (not self.device_mountpoints(dev)), detail

    def open_raw(self, dev, mode):
        # plain image file: open directly; real disk: use the raw char device
        if os.path.isfile(dev):
            return open(dev, mode)
        fd = _granted_fd(dev)
        if fd is None and os.environ.get("FLASHPOD_RAW_FD"):
            # Access was handed over for one disk: never open another (or
            # this one) behind its back, even as root.
            raise PermissionError(
                "disk access was handed over for %s, not %s"
                % (os.environ.get("FLASHPOD_RAW_DEV") or "another disk", dev))
        if fd is not None:
            # A dup per open: AlignedRawIO seeks before every read and write,
            # so handles sharing the file offset don't disturb each other.
            dup = os.dup(fd)
            try:
                return AlignedRawIO(os.fdopen(dup, mode, buffering=0))
            except Exception:
                os.close(dup)
                raise
        raw_name = dev if os.path.basename(dev).startswith("rdisk") \
            else "/dev/r" + os.path.basename(dev)
        return AlignedRawIO(open(raw_name, mode, buffering=0))

    def raw_read_node(self, dev):
        """/dev/disk2 → /dev/rdisk2 (unbuffered): reads must dodge the buffer
        cache, whose read-ahead the FireWire bridge zeroes. Files pass through."""
        if os.path.isfile(dev):
            return dev
        base = os.path.basename(dev)
        if base.startswith("rdisk"):
            return dev
        return "/dev/r" + base

    def _bus_protocol(self, dev):
        """diskutil's BusProtocol for a device ('USB', 'FireWire', ...) or ''."""
        if not dev or os.path.isfile(dev):
            return ""
        try:
            info = _diskutil_info("/dev/" + _whole_disk(dev))
        except OSError:
            return ""
        return str(info.get("BusProtocol") or "").strip()

    def raw_max_xfer(self, device=None):
        """Safe transfer size in sectors, for reads AND writes — decided by the
        device's **transport**, not by the OS.

        The gen-1 iPod FireWire bridge corrupts raw transfers larger than one
        sector in both directions (proven the hard way: single-sector
        round-trips fine, 8-sector reads come back zeroed, 8-sector writes
        corrupt), and larger writes wouldn't help anyway since the bridge is
        bandwidth-limited to ~270 KiB/s. None of that applies to a USB iPod or
        card reader, which has no bridge in the path — and capping those at one
        sector costs a factor of ~7 on writes (measured on a 3G over USB:
        1.3 MiB/s at 1 sector vs 9.5 MiB/s at 128, with 64 KiB reads and writes
        both verifying byte-for-byte).

        Unknown transport falls back to the fragile value: guessing low is slow,
        guessing high corrupts. FLASHPOD_RAW_MAX_XFER still overrides."""
        bus = self._bus_protocol(device).lower()
        if not bus or "firewire" in bus or "1394" in bus:
            return 1
        return 128

    def fat_disk_candidates(self):
        """Every whole disk except the one backing the running system, as
        unbuffered ``/dev/rdiskN`` nodes for the caller to probe.

        Deliberately does NOT pre-filter on bus, label, or diskutil's partition
        "Content" — those proved unreliable on 10.8 (a misparsed Content made
        the iPod invisible). Our own FAT driver is the judge: open_raw_fat walks
        the MBR and rejects non-FAT disks, and the real iPod test is whether the
        FAT holds iPod_Control/iTunes/iTunesDB. Probing a non-iPod disk is a
        couple of harmless sector reads."""
        try:
            pl = _diskutil_plist(["list"])
        except OSError:
            return []
        boot = _system_whole_disks()
        out = []
        for d in pl.get("WholeDisks") or []:
            if not d or d in boot:
                continue
            desc = d
            try:
                info = _diskutil_info("/dev/" + d)
                if not int(info.get("TotalSize") or info.get("Size") or 0):
                    # size 0 = an empty multi-slot-reader slot or a collapsed
                    # FireWire bridge — nothing to probe, and reads can hang.
                    # (Positive skip only: if diskutil errored we keep the
                    # disk, same trust rule as everywhere else.)
                    continue
                media = str(info.get("MediaName")
                            or info.get("IORegistryEntryName") or "").strip()
                bus = str(info.get("BusProtocol") or info.get("Bus") or "").strip()
                desc = ", ".join(b for b in (media, bus) if b) or d
            except OSError:
                pass
            out.append(("/dev/r" + d, desc))
        return out

    # -- sync-path mount detection ----------------------------------------
    def mounted_filesystems(self):
        """Parse `mount`:  /dev/disk2s2 on /Volumes/IPOD (msdos, local, ...)."""
        out = []
        res = subprocess.run(["mount"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if res.returncode != 0:
            return out
        for line in res.stdout.decode("utf-8", "replace").splitlines():
            if " on " not in line:
                continue
            dev, rest = line.split(" on ", 1)
            mp, _, tail = rest.rpartition(" (")
            fstype = tail.split(",", 1)[0].strip(") ") if tail else ""
            out.append((dev.strip(), mp.strip(), fstype))
        return out
