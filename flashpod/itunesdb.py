"""Pure-Python classic iTunesDB reader/writer — no libgpod.

Targets pre-2007 iPods only (no checksum/hash in the DB), the same scope
as the rest of flashpod. The parser accepts anything from iTunes-4-era
DBs up to modern libgpod output (it walks the record tree generically and
ignores datasets it doesn't know). The writer emits the old two-dataset
format (tracks + playlists) that gen-1/2 firmware is native to.

Format reference: ipodlinux wiki "ITunesDB" + libgpod's itdb_itunesdb.c.
All integers little-endian; strings UTF-16LE; timestamps are Mac epoch
(seconds since 1904-01-01).
"""

import os
import struct
import time

from . import entropy

MAC_EPOCH_OFFSET = 2082844800  # 1904-01-01 -> 1970-01-01

# mhod string types
MHOD_TITLE, MHOD_LOCATION, MHOD_ALBUM, MHOD_ARTIST, MHOD_GENRE, \
    MHOD_FILETYPE = 1, 2, 3, 4, 5, 6
MHOD_COMPOSER = 12
MHOD_PLAYLIST_POS = 100

STR_MHODS = {MHOD_TITLE, MHOD_LOCATION, MHOD_ALBUM, MHOD_ARTIST,
             MHOD_GENRE, MHOD_FILETYPE, 7, 8, MHOD_COMPOSER}


# The mhit header carries a four-byte type marker at offset 24. Everything
# flashpod has ever written says "\0MP3" regardless of the actual format, and
# that is left alone on purpose: AAC and WAV libraries in the field were built
# with it, and this is not the change to find out what depends on it. FLAC is
# new, so it gets its own -- NUL + a three-character code, the same shape, which
# is also the shape the 1G firmware's own codec tags use ('mp3', 'wav', 'aif',
# 'va', 'mp4' -- three characters and a NUL).
MARKER_MP3 = b"\x00MP3"
MARKER_FLAC = b"\x00FLA"


class Track:
    FIELDS = ("title", "location", "album", "artist", "genre", "filetype",
              "composer")

    def __init__(self):
        self.id = 0
        self.size = 0
        self.tracklen = 0      # ms
        self.track_nr = 0
        self.year = 0
        self.bitrate = 0
        self.samplerate = 0
        self.time_added = entropy.now() + MAC_EPOCH_OFFSET
        self.dbid = entropy.rng().getrandbits(64)
        self.marker = MARKER_MP3        # mhit+24; see the note above
        for f in self.FIELDS:
            setattr(self, f, None)

    def filename_on_ipod(self, mount):
        """':iPod_Control:Music:F12:x.mp3' -> absolute host path."""
        if not self.location:
            return None
        return os.path.join(mount, *self.location.lstrip(":").split(":"))


class Library:
    def __init__(self, name="iPod"):
        self.name = name
        self.tracks = []
        self.dbid = entropy.rng().getrandbits(64)

    def next_track_id(self):
        return max([t.id for t in self.tracks], default=51) + 1


# ----------------------------------------------------------------------------
# Parsing
# ----------------------------------------------------------------------------
def _u32(b, off):
    return struct.unpack_from("<I", b, off)[0]


def _u64(b, off):
    return struct.unpack_from("<Q", b, off)[0]


#: Hard ceilings on the counts a header may claim. A count is data off the
#: card: a damaged one must not drive a loop over millions of phantom
#: records. Real databases stay far below these (the 1G/2G firmware with
#: the library fix lists 32,000 tracks).
MAX_TRACKS = 100000
MAX_MHODS = 1000
MAX_DATASETS = 64
MAX_PLAYLISTS = 100000

#: Smallest well-formed records: an mhod header, the part of an mhit header
#: _parse_mhit reads unconditionally, a dataset header.
_MHOD_MIN = 24
_MHIT_MIN = 64
_MHSD_MIN = 16
_MHYP_MIN = 24


def _record(buf, off, end, what, min_hlen):
    """(hlen, tlen) of the record at ``off``, checked: header no shorter than
    ``min_hlen``, total length positive, no shorter than the header and
    inside ``end``. Raises ValueError otherwise -- a zero length used to
    leave the walk standing on the same record."""
    if off + 12 > end:
        raise ValueError("corrupt iTunesDB: %s at offset %d runs past its "
                         "parent (ends at %d)" % (what, off, end))
    hlen, tlen = _u32(buf, off + 4), _u32(buf, off + 8)
    if hlen < min_hlen or tlen <= 0 or tlen < hlen or off + tlen > end:
        raise ValueError("corrupt iTunesDB: %s at offset %d has header %d "
                         "and length %d (parent ends at %d)"
                         % (what, off, hlen, tlen, end))
    return hlen, tlen


def _count(n, room, per, ceiling, what):
    """``n`` records claimed in ``room`` bytes, each at least ``per`` long."""
    if n > ceiling or n * per > max(0, room):
        raise ValueError("corrupt iTunesDB: %d %s claimed in %d bytes"
                         % (n, what, room))
    return n


def _parse_mhods(buf, off, count, end=None):
    """Parse `count` mhod records at off, inside the parent record ending at
    ``end`` (default: the end of ``buf``); return ({type: value}, new_off)."""
    if end is None:
        end = len(buf)
    out = {}
    _count(count, end - off, _MHOD_MIN, MAX_MHODS, "string records")
    for _ in range(count):
        if buf[off:off + 4] != b"mhod":
            break
        hlen, tlen = _record(buf, off, end, "string record", _MHOD_MIN)
        typ = _u32(buf, off + 12)
        if typ in STR_MHODS:
            if hlen + 16 > tlen:
                raise ValueError("corrupt iTunesDB: string record at offset "
                                 "%d is too short (%d bytes)" % (off, tlen))
            slen = _u32(buf, off + hlen + 4)
            if hlen + 16 + slen > tlen:
                raise ValueError("corrupt iTunesDB: string at offset %d runs "
                                 "past its record" % off)
            data = buf[off + hlen + 16: off + hlen + 16 + slen]
            out[typ] = data.decode("utf-16-le", errors="replace")
        elif typ == MHOD_PLAYLIST_POS:
            if hlen + 4 > tlen:
                raise ValueError("corrupt iTunesDB: position record at "
                                 "offset %d is too short" % off)
            out[typ] = _u32(buf, off + hlen)
        off += tlen
    return out, off


def _parse_mhit(buf, off, end):
    hlen, tlen = _record(buf, off, end, "track", _MHIT_MIN)
    nmhod = _u32(buf, off + 12)
    t = Track()
    t.id = _u32(buf, off + 16)
    t.size = _u32(buf, off + 36)
    t.tracklen = _u32(buf, off + 40)
    t.track_nr = _u32(buf, off + 44)
    t.year = _u32(buf, off + 52)
    t.bitrate = _u32(buf, off + 56)
    t.samplerate = _u32(buf, off + 60) >> 16
    # The type marker and time added, where _mk_mhit writes them. They used
    # to be left at Track()'s defaults, so every save after a load turned
    # FLAC tracks into "\0MP3" ones and dated every track "now" (2026-10-20).
    # A time added of 0 (another writer's DB may hold that there) stays now.
    if hlen >= 28:
        t.marker = bytes(buf[off + 24:off + 28])
    if hlen >= 121:
        added, dbid = _u32(buf, off + 104), _u64(buf, off + 112)
        if added <= 1 and dbid == 0:
            # written by flashpod before 2026-12 (see _mk_mhit): time added
            # at 0x58, dbid at 0x60. Read them from there; the next save
            # moves them where they belong.
            added, dbid = _u32(buf, off + 88), _u64(buf, off + 96)
        if added:
            t.time_added = added
        t.dbid = dbid
    mhods, _ = _parse_mhods(buf, off + hlen, nmhod, off + tlen)
    t.title = mhods.get(MHOD_TITLE)
    t.location = mhods.get(MHOD_LOCATION)
    t.album = mhods.get(MHOD_ALBUM)
    t.artist = mhods.get(MHOD_ARTIST)
    t.genre = mhods.get(MHOD_GENRE)
    t.filetype = mhods.get(MHOD_FILETYPE)
    t.composer = mhods.get(MHOD_COMPOSER)
    return t, off + tlen


def parse(path):
    """Parse an iTunesDB file into a Library."""
    with open(path, "rb") as f:
        return parse_bytes(f.read())


def parse_bytes(buf):
    """Parse raw iTunesDB bytes into a Library (used by the raw-device path,
    which reads the DB through the userspace FAT driver rather than a file).

    Raises ValueError for a database whose structure doesn't hold together
    -- a dataset or track record missing where the headers say it is, a
    length of zero or running off the end, or a count no buffer that size
    could hold. Such a DB used to parse as an EMPTY library
    (the walk just stopped at the first unexpected bytes), and the next `add`
    then rewrote it with only the new tracks, silently dropping every
    existing entry (found 2026-10-16). Callers treat ValueError as a corrupt
    database (CorruptLibrary), which offers a rebuild from the files instead.
    Only the master playlist's name is read from the playlist dataset, but
    its records must hold together too."""
    try:
        return _parse_bytes(buf)
    except (struct.error, IndexError) as exc:
        raise ValueError("corrupt iTunesDB: %s" % exc)


def _parse_bytes(buf):
    if buf[0:4] != b"mhbd":
        raise ValueError("not an iTunesDB (no mhbd header)")
    if len(buf) < 24:
        raise ValueError("corrupt iTunesDB: %d bytes is shorter than its "
                         "header" % len(buf))
    lib = Library()
    lib.dbid = _u64(buf, 24) if len(buf) >= 32 else 0
    hlen = _u32(buf, 4)
    nchildren = _u32(buf, 20)
    if not 24 <= hlen <= len(buf):
        raise ValueError("corrupt iTunesDB: header length %d (file is %d "
                         "bytes)" % (hlen, len(buf)))
    _count(nchildren, len(buf) - hlen, _MHSD_MIN, MAX_DATASETS, "datasets")
    off = hlen
    tracks_seen = False
    for i in range(nchildren):
        if buf[off:off + 4] != b"mhsd":
            raise ValueError("corrupt iTunesDB: dataset %d of %d missing at "
                             "offset %d" % (i + 1, nchildren, off))
        sd_hlen, sd_tlen = _record(buf, off, len(buf),
                                   "dataset %d" % (i + 1), _MHSD_MIN)
        sd_type = _u32(buf, off + 12)
        if sd_type == 1:
            _parse_tracks(buf, off + sd_hlen, lib, off + sd_tlen)
            tracks_seen = True
        elif sd_type == 2:
            _parse_playlists(buf, off + sd_hlen, lib, off + sd_tlen)
        off += sd_tlen
    if not tracks_seen:
        raise ValueError("corrupt iTunesDB: no track dataset")
    return lib


def _parse_tracks(buf, off, lib, end):
    if buf[off:off + 4] != b"mhlt":
        raise ValueError("corrupt iTunesDB: no track list at offset %d" % off)
    hlen, ntracks = _u32(buf, off + 4), _u32(buf, off + 8)
    if hlen < 12 or off + hlen > end:
        raise ValueError("corrupt iTunesDB: track list header at offset %d "
                         "has length %d" % (off, hlen))
    off += hlen
    _count(ntracks, end - off, _MHIT_MIN, MAX_TRACKS, "tracks")
    for i in range(ntracks):
        if buf[off:off + 4] != b"mhit":
            raise ValueError("corrupt iTunesDB: track %d of %d missing at "
                             "offset %d" % (i + 1, ntracks, off))
        track, off = _parse_mhit(buf, off, end)
        lib.tracks.append(track)


def _parse_playlists(buf, off, lib, end):
    """Only the master playlist's name is interesting to us."""
    if buf[off:off + 4] != b"mhlp":
        return
    hlen, nlists = _u32(buf, off + 4), _u32(buf, off + 8)
    if hlen < 12 or off + hlen > end:
        raise ValueError("corrupt iTunesDB: playlist list header at offset "
                         "%d has length %d" % (off, hlen))
    off += hlen
    _count(nlists, end - off, _MHYP_MIN, MAX_PLAYLISTS, "playlists")
    for _ in range(nlists):
        if buf[off:off + 4] != b"mhyp":
            break
        p_hlen, p_tlen = _record(buf, off, end, "playlist", _MHYP_MIN)
        nmhod = _u32(buf, off + 12)
        is_master = _u32(buf, off + 20) != 0
        mhods, _ = _parse_mhods(buf, off + p_hlen, nmhod, off + p_tlen)
        if is_master and MHOD_TITLE in mhods:
            lib.name = mhods[MHOD_TITLE]
        off += p_tlen


# ----------------------------------------------------------------------------
# Writing (old two-dataset format, native to gen-1/2 firmware)
# ----------------------------------------------------------------------------
def _mk_string_mhod(typ, text):
    data = text.encode("utf-16-le")
    body = struct.pack("<IIII", 1, len(data), 0, 0) + data
    return b"mhod" + struct.pack("<III", 24, 24 + 16 + len(data), typ) + \
        struct.pack("<II", 0, 0) + body


def _mk_pos_mhod(position):
    return b"mhod" + struct.pack("<III", 24, 24 + 20, MHOD_PLAYLIST_POS) + \
        struct.pack("<II", 0, 0) + struct.pack("<IIIII", position, 0, 0, 0, 0)


def _mk_mhit(track):
    mhods = b""
    nmhod = 0
    for typ, field in ((MHOD_TITLE, "title"), (MHOD_LOCATION, "location"),
                       (MHOD_ALBUM, "album"), (MHOD_ARTIST, "artist"),
                       (MHOD_GENRE, "genre"), (MHOD_FILETYPE, "filetype"),
                       (MHOD_COMPOSER, "composer")):
        val = getattr(track, field)
        if val:
            mhods += _mk_string_mhod(typ, val)
            nmhod += 1
    HLEN = 156  # iTunes-4.x-era mhit header
    hdr = bytearray(HLEN)
    hdr[0:4] = b"mhit"
    struct.pack_into("<III", hdr, 4, HLEN, HLEN + len(mhods), nmhod)
    struct.pack_into("<II", hdr, 16, track.id, 1)            # id, visible
    hdr[24:28] = getattr(track, "marker", MARKER_MP3)         # type marker
    struct.pack_into("<I", hdr, 32, track.time_added)        # time modified
    struct.pack_into("<III", hdr, 36, track.size, track.tracklen,
                     track.track_nr)
    struct.pack_into("<II", hdr, 52, track.year, track.bitrate)
    struct.pack_into("<I", hdr, 60, (track.samplerate & 0xFFFF) << 16)
    # Offsets as libgpod's mk_mhit and iTunes write them. Up to 2026-12 this
    # wrote time added at 0x58 (really "last played"), the dbid at 0x60 (really
    # disc number + number of discs... and DRM user id at 0x64) and 1 at 0x68
    # (time added's low byte). 1G/2G firmware ignores those fields; the 4G's
    # Apple firmware took the random "DRM user id" for a protected track and
    # restarted in a loop (seen on a 4G 20 GB, firmware 3.1.1, MP3s only).
    struct.pack_into("<I", hdr, 104, track.time_added)       # 0x68 time added
    struct.pack_into("<Q", hdr, 112, track.dbid)             # 0x70 dbid
    hdr[120] = 0                                             # 0x78 checked (0 = yes)
    return bytes(hdr) + mhods


def _mk_mhyp(name, track_ids, master):
    mhods = _mk_string_mhod(MHOD_TITLE, name)
    items = b""
    now = entropy.now() + MAC_EPOCH_OFFSET
    for pos, tid in enumerate(track_ids, 1):
        pos_mhod = _mk_pos_mhod(pos)
        item = b"mhip" + struct.pack("<IIIIIII", 76, 76 + len(pos_mhod),
                                     1, 0, pos, tid, now)
        item += bytes(76 - len(item)) + pos_mhod
        items += item
    HLEN = 108
    hdr = bytearray(HLEN)
    hdr[0:4] = b"mhyp"
    struct.pack_into("<IIII", hdr, 4, HLEN,
                     HLEN + len(mhods) + len(items), 1, len(track_ids))
    struct.pack_into("<I", hdr, 20, 1 if master else 0)
    struct.pack_into("<I", hdr, 24, now)
    struct.pack_into("<Q", hdr, 28, entropy.rng().getrandbits(64))
    return bytes(hdr) + mhods + items


def _mk_mhsd(sd_type, payload):
    return b"mhsd" + struct.pack("<III", 96, 96 + len(payload), sd_type) + \
        bytes(96 - 16) + payload


def serialize(lib):
    tracks = b"".join(_mk_mhit(t) for t in lib.tracks)
    mhlt = b"mhlt" + struct.pack("<II", 92, len(lib.tracks)) + bytes(92 - 12)
    sd1 = _mk_mhsd(1, mhlt + tracks)

    mpl = _mk_mhyp(lib.name, [t.id for t in lib.tracks], master=True)
    mhlp = b"mhlp" + struct.pack("<II", 92, 1) + bytes(92 - 12)
    sd2 = _mk_mhsd(2, mhlp + mpl)

    HLEN = 104
    hdr = bytearray(HLEN)
    hdr[0:4] = b"mhbd"
    struct.pack_into("<IIIII", hdr, 4, HLEN, HLEN + len(sd1) + len(sd2),
                     1, 0x0b, 2)                  # unk=1, version(4.7), 2 sds
    struct.pack_into("<Q", hdr, 24, lib.dbid)
    return bytes(hdr) + sd1 + sd2


# ----------------------------------------------------------------------------
# Mountpoint-level operations
# ----------------------------------------------------------------------------
def db_path(mount):
    return os.path.join(mount, "iPod_Control", "iTunes", "iTunesDB")


def load(mount):
    return parse(db_path(mount))


def save(lib, mount):
    tmp = db_path(mount) + ".new"
    with open(tmp, "wb") as f:
        f.write(serialize(lib))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, db_path(mount))


def init_ipod(mount, name="iPod"):
    """Create the iPod_Control structure + an empty DB (like itdb_init_ipod)."""
    for sub in ["iTunes", "Device"] + ["Music/F%02d" % i for i in range(50)]:
        os.makedirs(os.path.join(mount, "iPod_Control", sub), exist_ok=True)
    save(Library(name), mount)


def copy_to_ipod(mount, src, ext=None, progress=None):
    """Copy a music file into a Music/F## dir; return its ':'-style
    location. Spreads across F dirs; name collision-proofed.

    `progress(done_bytes, total_bytes)` is called periodically during the
    copy (throttled to ~4x/sec) so callers can show movement — important on
    FireWire iPods, where the safe block-queue settings make writes slow and
    a silent copy looks like a hang."""
    music = os.path.join(mount, "iPod_Control", "Music")
    fdirs = sorted(d for d in os.listdir(music) if d.startswith("F"))
    if not fdirs:
        raise OSError("no Music/F## directories (run init?)")
    fdir = entropy.rng().choice(fdirs)
    ext = ext or os.path.splitext(src)[1] or ".mp3"
    while True:
        name = "fp%06d%s" % (entropy.rng().randrange(10 ** 6), ext.lower())
        dst = os.path.join(music, fdir, name)
        if not os.path.exists(dst):
            break
    total = os.path.getsize(src)
    done = 0
    last = 0.0
    timing = os.environ.get("FLASHPOD_TIMING")
    t0 = time.monotonic()
    # copy with modest buffers; shutil.copyfile is fine on a sane host but
    # the FireWire iPod path likes small sequential writes
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        t_open = time.monotonic()
        chunk = fin.read(1 << 16)
        t_first = time.monotonic()
        while chunk:
            fout.write(chunk)
            done += len(chunk)
            if progress:
                now = time.monotonic()
                if now - last >= 0.25:
                    progress(done, total)
                    last = now
            chunk = fin.read(1 << 16)
        if progress:
            progress(done, total)        # final 100% before the (slow) flush
        t_stream = time.monotonic()
        fout.flush()
        os.fsync(fout.fileno())
        t_sync = time.monotonic()
    if timing:
        import sys
        print("[timing] %s: open %.2fs  first-read %.2fs  stream %.2fs  "
              "fsync %.2fs"
              % (os.path.basename(src), t_open - t0, t_first - t_open,
                 t_stream - t_first, t_sync - t_stream), file=sys.stderr)
    return ":".join(["", "iPod_Control", "Music", fdir, name])
