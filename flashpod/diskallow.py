"""Which attached disks flashpod may write to: allow, confirm or deny.

One function decides, for the CLI and for the Mac app alike (the app asks
through ``flashpod disks --json`` and keeps no copy of these rules). It
works on *facts* gathered without root -- diskutil, IOKit, hdiutil -- plus,
only when the caller already has access, the disk's sector 0. Gathering
them is the platform's job (platform/macos.py); nothing here touches a disk.

    allow    an iPod (Apple's USB id, or FireWire with an Apple/iPod name),
             a card already laid out by flashpod, or the writable image
             scripts/simulate_card.py attaches in CI
    confirm  any other external disk with media in it: a card reader, but
             just as well a USB stick or an SSD that hides what it is.
             Written only after a typed confirmation (CARD READER diskN)
    deny     internal, solid-state, system, APFS container, empty slot,
             FireWire disk that isn't an iPod, any other disk image

``deny`` wins over ``allow``. There is deliberately no automatic allow for
a card reader by its IOKit class (AppleUSBCardReader, AppleSDXC, SD.icns)
or by its number of LUNs: no reader has been checked with ioreg yet, and a
one-slot USB reader looks like a USB stick on every field macOS gives
without root. Names are never used to allow.
"""

import struct

from . import layout

FORMAT = 1

ALLOW = "allow"
CONFIRM = "confirm"
DENY = "deny"

APPLE_VENDOR = 0x05AC
IPOD_PRODUCTS = range(0x1200, 0x1300)

#: Fields of a disk's facts that the app's confirmation is bound to: if any
#: of them changes between the typed confirmation and the write, the
#: confirmation no longer holds.
SNAPSHOT_KEYS = ("id", "size", "bus", "usb_vendor", "usb_product",
                 "removable_media", "lun_count", "io_classes")


def snapshot(facts):
    return {k: facts.get(k) for k in SNAPSHOT_KEYS}


def is_ipod_usb(facts):
    return (facts.get("usb_vendor") == APPLE_VENDOR
            and facts.get("usb_product") in IPOD_PRODUCTS)


def _is_firewire(bus):
    bus = (bus or "").lower()
    return "firewire" in bus or "1394" in bus


def _apple_ipod_name(facts):
    name = " ".join(str(facts.get(k) or "") for k in
                    ("media_name", "device_vendor", "device_model")).lower()
    return "ipod" in name or "apple" in name


def flashpod_table(sector0):
    """True when ``sector0`` holds the whole partition table flashpod
    writes (layout.build_mbr_layout): the signature, a type 0x00 firmware
    partition at sector 63 of 65536 sectors, and a type 0x0B data partition
    from 65599. One entry alone is not enough: plenty of foreign tables
    start a partition at 63."""
    if not sector0 or len(sector0) < 512 or sector0[510:512] != b"\x55\xaa":
        return False
    fw_type = sector0[446 + 4]
    fw_start, fw_len = struct.unpack_from("<II", sector0, 446 + 8)
    data_type = sector0[462 + 4]
    data_start, data_len = struct.unpack_from("<II", sector0, 462 + 8)
    return (fw_type == 0x00 and fw_start == layout.FW_START
            and fw_len == layout.FW_BLOCKS
            and data_type == 0x0B and data_start == layout.DATA_START
            and data_len > 0)


def ipod_layout(sector0):
    """True when ``sector0`` looks like an iPod's own disk: flashpod's
    table, an MBR whose first partition is the type 0x00 firmware partition
    (a Windows-formatted iPod), or an Apple partition map (a Mac-formatted
    one, "ER" at sector 0)."""
    if not sector0 or len(sector0) < 512:
        return False
    if flashpod_table(sector0):
        return True
    if sector0[0:2] == b"ER":
        return True
    if sector0[510:512] != b"\x55\xaa":
        return False
    start, count = struct.unpack_from("<II", sector0, 446 + 8)
    return sector0[446 + 4] == 0x00 and start > 0 and count > 0


def image_rule(image):
    """Whether ``image`` -- this disk's entry from ``hdiutil info -plist``,
    as platform.macos.image_facts reduces it -- is the writable raw image
    scripts/simulate_card.py attaches (``hdiutil attach -imagekey
    diskimage-class=CRawDiskImage -nomount`` of a local file), and this
    disk is that attach's whole disk.

    The keys come from the captured plist (scripts/fixtures/hdiutil/
    rw-info.plist, made by scripts/capture_hdiutil_plist.sh on a macOS
    runner), not from guesses. What that attach shows, and the read-only
    DMG (ro-info.plist) and the system's cryptex images don't:

    * ``image-path`` a local file, no URL;
    * ``writeable`` true;
    * ``image-type`` "read/write" -- the raw class (a UDIF image names its
      format, a cryptex has none);
    * ``owner-uid`` 0 -- CI attaches it with sudo; an image a user attached
      for themselves is theirs, not a test card;
    * this disk is the attach's whole disk (the shortest ``dev-entry``),
      not a partition and not an APFS container."""
    if not image:
        return False
    return bool(image.get("local") and image.get("writeable") is True
                and image.get("raw_class") and image.get("whole")
                and image.get("owner_uid") == 0)


def decide(facts):
    """``(decision, reasons)`` for one whole disk. ``facts`` keys (all
    optional, None when unknown): ``size`` (bytes), ``bus`` (diskutil
    BusProtocol), ``internal``, ``solid_state``, ``removable_media``,
    ``media_name``, ``usb_vendor``, ``usb_product``, ``io_classes`` (the
    IOKit classes above the disk), ``lun_count``, ``icon``, ``system``
    (backs the running system), ``apfs_container``, ``virtual`` (diskutil
    VirtualOrPhysical), ``image`` (image_facts of a disk image, else None),
    ``sector0`` (bytes, only when the caller had access)."""
    reasons = []
    size = facts.get("size") or 0
    bus = facts.get("bus") or ""

    # -- deny: never written as a device ---------------------------------
    if size <= 0:
        return DENY, ["no media (size 0: an empty reader slot?)"]
    if facts.get("system"):
        return DENY, ["it backs the running system"]
    if facts.get("apfs_container"):
        return DENY, ["it is an APFS container"]
    if facts.get("internal"):
        return DENY, ["it is an internal disk"]
    if facts.get("solid_state"):
        return DENY, ["it is a solid-state drive"]
    is_image = (facts.get("image") is not None
                or bus.strip().lower() == "disk image")
    if is_image:
        if image_rule(facts.get("image")):
            return ALLOW, ["the writable raw image of a CI simulated card"]
        return DENY, ["it is a disk image (only the CI simulated card's "
                      "writable image is written)"]
    if facts.get("virtual"):
        # not an image hdiutil knows: a synthesized volume of some kind
        return DENY, ["it is a virtual disk"]
    if _is_firewire(bus):
        if _apple_ipod_name(facts):
            return ALLOW, ["a FireWire iPod"]
        return DENY, ["a FireWire disk that isn't an iPod"]

    # -- allow -------------------------------------------------------------
    if is_ipod_usb(facts):
        return ALLOW, ["an iPod (USB id %04x:%04x)"
                       % (facts["usb_vendor"], facts["usb_product"])]
    if flashpod_table(facts.get("sector0")):
        return ALLOW, ["already laid out as an iPod card by flashpod"]

    # -- confirm: media present, but nothing says what it is ---------------
    reasons.append("an external disk that may be a card reader, a USB stick "
                   "or a drive: nothing macOS reports tells them apart")
    return CONFIRM, reasons


def write_check(facts, phase="write"):
    """For a write that is about to happen: ``decide`` plus the rules that
    need sector 0. A FireWire disk is written only when it already carries
    an iPod layout (it is otherwise a drive with an Apple-ish name).
    Returns ``(decision, reasons)``."""
    decision, reasons = decide(facts)
    if (decision == ALLOW and _is_firewire(facts.get("bus"))
            and facts.get("sector0") is not None
            and not ipod_layout(facts["sector0"])):
        return DENY, ["a FireWire disk without an iPod partition layout"]
    return decision, reasons
