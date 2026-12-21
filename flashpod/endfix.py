"""Pull a FAT32 data partition back from the disk's last reported sector.

Some iPods report one sector more than they have (a 4th generation over USB
reports 39063024 sectors; sector 39063023 fails to read). When the music
partition runs to that reported end, macOS reads the missing sector while
mounting, the iPod refuses, and macOS resets the device: it connects and
drops off a few seconds later. Windows and Linux allow for this; macOS doesn't.

``fix_end`` shrinks the partition IN PLACE so it ends ``layout.TAIL_RESERVE``
sectors before the reported end, the same margin a fresh flash leaves. It
stays FAT32; nothing is reformatted and no file moves. It refuses when a file
occupies one of the clusters that would be cut off. Order of writes: the
filesystem (boot sector, its backup, FSInfo) first, the partition table last,
so a write cut short leaves a filesystem smaller than its partition, which is
harmless.
"""

import struct

from . import layout

SECTOR = 512
_FAT_TYPES = (0x0B, 0x0C)
_FREE_UNKNOWN = 0xFFFFFFFF


class EndFixError(Exception):
    pass


def _read(f, lba, count=1):
    f.seek(lba * SECTOR)
    data = f.read(count * SECTOR)
    if len(data) < count * SECTOR:
        raise EndFixError("short read at sector %d" % lba)
    return bytearray(data)


def _write(f, lba, data):
    f.seek(lba * SECTOR)
    f.write(bytes(data))


def plan(f, total_sectors, tail=layout.TAIL_RESERVE):
    """Work out the change without writing. Returns a dict; ``needed`` False
    when the partition already ends early enough."""
    mbr = _read(f, 0)
    if mbr[510:512] != b"\x55\xaa":
        raise EndFixError("no partition table (MBR) on this disk")
    for i in range(4):
        off = 446 + 16 * i
        if mbr[off + 4] in _FAT_TYPES:
            start, length = struct.unpack_from("<II", mbr, off + 8)
            break
    else:
        raise EndFixError("no FAT32 partition in the partition table")

    limit = total_sectors - tail            # first sector the partition may not use
    new_length = limit - start
    if start + length <= limit:
        return {"needed": False, "start": start, "length": length,
                "end": start + length, "limit": limit}
    if new_length <= 0:
        raise EndFixError("the FAT32 partition starts inside the last %d sectors" % tail)

    boot = _read(f, start)
    if boot[82:87] != b"FAT32" or boot[510:512] != b"\x55\xaa":
        raise EndFixError("the partition does not hold a FAT32 filesystem")
    bps, spc, reserved, nfats = struct.unpack_from("<HBHB", boot, 11)
    if bps != SECTOR:
        raise EndFixError("unsupported sector size %d" % bps)
    tot32, = struct.unpack_from("<I", boot, 32)
    fatsz, = struct.unpack_from("<I", boot, 36)
    fsinfo_sec, backup_sec = struct.unpack_from("<HH", boot, 48)
    data_start = reserved + nfats * fatsz
    # The filesystem must fit the partition the table gives it: a tot32
    # larger than the partition (or zero) means the table and the boot
    # sector disagree, and shrinking either would be a guess.
    if not tot32 or tot32 > length:
        raise EndFixError("the filesystem's size (%d sectors) doesn't match "
                          "its partition (%d sectors); nothing was changed"
                          % (tot32, length))
    if nfats < 1 or not fatsz or data_start >= tot32:
        raise EndFixError("the FAT32 boot sector is damaged; nothing was "
                          "changed")

    new_total = min(tot32, new_length)
    old_clusters = (tot32 - data_start) // spc
    new_clusters = (new_total - data_start) // spc
    if new_clusters < 65525:
        raise EndFixError("the partition would be too small to stay FAT32")

    # every cluster that would be cut off must be free in the first FAT
    in_use = []
    first, last = new_clusters + 2, old_clusters + 1      # cluster numbers
    if last >= first:
        fat_start = start + reserved
        lo, hi = first * 4 // SECTOR, last * 4 // SECTOR
        fat = _read(f, fat_start + lo, hi - lo + 1)
        # Every copy of the FAT must agree on the clusters to be cut off: a
        # second copy that says otherwise is a damaged filesystem, and
        # checking only the first would trust whichever is wrong.
        for copy in range(1, nfats):
            other = _read(f, fat_start + copy * fatsz + lo, hi - lo + 1)
            if other != fat:
                raise EndFixError(
                    "the two copies of the FAT disagree at the end of the "
                    "card; nothing was changed (check the card with a disk "
                    "utility first)")
        base = lo * SECTOR
        for c in range(first, last + 1):
            entry, = struct.unpack_from("<I", fat, c * 4 - base)
            if entry & 0x0FFFFFFF:
                in_use.append(c)
    if in_use:
        raise EndFixError(
            "%d cluster(s) at the end of the card hold data (first: %d). "
            "Nothing was changed: shortening now would cut off music files."
            % (len(in_use), in_use[0]))

    return {"needed": True, "start": start, "length": length,
            "new_length": new_length, "end": start + length, "limit": limit,
            "total": tot32, "new_total": new_total,
            "dropped_clusters": max(0, old_clusters - new_clusters),
            "new_clusters": new_clusters,
            "fsinfo": fsinfo_sec, "backup": backup_sec}


def fix_end(f, total_sectors, dry_run=False, tail=layout.TAIL_RESERVE):
    """Apply ``plan``. Returns the plan dict (with ``applied``)."""
    p = plan(f, total_sectors, tail)
    p["applied"] = False
    if not p["needed"] or dry_run:
        return p
    start = p["start"]

    # 1. filesystem: total sectors in the boot sector and its backup copy,
    #    then FSInfo (and its backup) -- the dropped clusters were all free.
    if p["new_total"] != p["total"]:
        boots = [0]
        if p["backup"] not in (0, 0xFFFF):
            boots.append(p["backup"])
        for rel in boots:
            sec = _read(f, start + rel)
            if sec[510:512] != b"\x55\xaa":
                continue
            struct.pack_into("<I", sec, 32, p["new_total"])
            _write(f, start + rel, sec)
        infos = []
        if p["fsinfo"] not in (0, 0xFFFF):
            infos.append(p["fsinfo"])
            if p["backup"] not in (0, 0xFFFF):
                infos.append(p["backup"] + p["fsinfo"])
        max_cluster = p["new_clusters"] + 1
        for rel in infos:
            fsi = _read(f, start + rel)
            if fsi[0:4] != b"RRaA" or fsi[484:488] != b"rrAa":
                continue
            free, nxt = struct.unpack_from("<II", fsi, 488)
            if free != _FREE_UNKNOWN:
                free = max(0, free - p["dropped_clusters"])
            if nxt != _FREE_UNKNOWN and nxt > max_cluster:
                nxt = _FREE_UNKNOWN
            struct.pack_into("<II", fsi, 488, free, nxt)
            _write(f, start + rel, fsi)

    # 2. partition table last
    mbr = _read(f, 0)
    for i in range(4):
        off = 446 + 16 * i
        if mbr[off + 4] in _FAT_TYPES and struct.unpack_from("<I", mbr, off + 8)[0] == start:
            struct.pack_into("<I", mbr, off + 12, p["new_length"])
            mbr[off + 5:off + 8] = b"\xfe\xff\xff"      # LBA only, as flashpod writes
            break
    _write(f, 0, mbr)
    f.flush()
    p["applied"] = True
    return p
