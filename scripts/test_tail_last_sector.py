#!/usr/bin/env python3
"""A flash never touches the disk's last reported sector.

    PYTHONPATH=. python3 scripts/test_tail_last_sector.py

A 4th generation iPod over USB reports one sector more than it has. On macOS
one write to that sector makes the iPod refuse, macOS reset the USB device,
and the disk vanish a few seconds later, which a flash then hit at the
firmware verify ("OSError: [Errno 6] Device not configured"). The tail wipe
in layout.write_layout_body must stop one sector short, and still zero the
34 before it (the old GPT backup area).
"""
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from flashpod import layout  # noqa: E402

SECTOR = layout.SECTOR


class PhantomEnd(io.BytesIO):
    """A disk whose last reported sector doesn't exist: any access fails."""
    def __init__(self, total):
        super().__init__(b"\xaa" * ((total - 1) * SECTOR))
        self.total = total
        self.touched_last = False

    def _check(self, n):
        if self.tell() + n > (self.total - 1) * SECTOR:
            self.touched_last = True
            raise OSError(6, "Device not configured")

    def write(self, b):
        self._check(len(b))
        return super().write(b)


def main():
    total = layout.DATA_START + 200000
    f = PhantomEnd(total)
    warn = layout.write_layout_body(f, b"\x11" * 4096, total, layout.DATA_START)
    ok = True
    if f.touched_last or warn:
        print("FAIL: the last reported sector was written (%s)" % warn)
        ok = False
    data = f.getvalue()
    tail = data[(total - 35) * SECTOR:(total - 1) * SECTOR]
    if tail != b"\x00" * (34 * SECTOR):
        print("FAIL: the 34 sectors before the last one were not zeroed")
        ok = False
    if data[(total - 36) * SECTOR:(total - 35) * SECTOR] != b"\xaa" * SECTOR:
        print("FAIL: the wipe reached further back than 34 sectors")
        ok = False
    print("ALL ASSERTIONS PASSED" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
