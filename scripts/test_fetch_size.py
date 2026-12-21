#!/usr/bin/env python3
"""One firmware download path, and it stops at the catalog's size.

    PYTHONPATH=. python3 scripts/test_fetch_size.py

No network: entries point at file:// URLs, the cache is a temporary
directory. catalog.fetch is the only download code (the CLI's
ensure_firmware calls it and keeps its own messages). A download is cut off
and deleted once it passes the entry's ``size`` (or 64 MiB when an entry
has none); a download of the right size and checksum is cached; a bad
cached copy is fetched again. The CLI has no second downloader left.
"""
import hashlib
import io
import os
import sys
import tempfile
from contextlib import redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from flashpod import catalog, cli  # noqa: E402

fails = []


def check(cond, what):
    print("  %s  %s" % ("ok  " if cond else "FAIL", what))
    if not cond:
        fails.append(what)


work = tempfile.mkdtemp(prefix="fetch-")
os.environ["XDG_CACHE_HOME"] = os.path.join(work, "cache")
payload = os.urandom(300000)
src = os.path.join(work, "iPod_test.bin.gz")
with open(src, "wb") as f:
    f.write(payload)
sha = hashlib.sha256(payload).hexdigest()
url = "file://" + src


def entry(**kw):
    e = {"file": "iPod_test.bin.gz", "url": url, "sha256": sha,
         "size": len(payload)}
    e.update(kw)
    return e


print("the size cap")
try:
    catalog.fetch(entry(size=100000), {})
    check(False, "a download past the catalog size is stopped")
except catalog.FirmwareUnavailable as e:
    check(e.details.get("reason") == "too_large",
          "a download past the catalog size is stopped (%s)" % e)
part = os.path.join(catalog._firmware_cache_dir(), "iPod_test.bin.gz")
check(not os.path.exists(part) and not os.path.exists(part + ".part"),
      "... and nothing is left in the cache")
check(catalog.download_limit({"file": "x"}) == 64 << 20,
      "no size in the entry: the cap is 64 MiB")

print("a good download")
path = catalog.fetch(entry(), {})
check(os.path.exists(path) and open(path, "rb").read() == payload,
      "cached and verified")
with open(path, "wb") as f:
    f.write(b"broken")
said = []
path = catalog.fetch(entry(), {}, say=lambda r, d: said.append(r))
check("cached_checksum" in said and open(path, "rb").read() == payload,
      "a bad cached copy is fetched again: %r" % said)

print("the CLI goes through catalog.fetch")
check(not hasattr(cli, "_download"), "cli._download is gone")
os.remove(path)
err = io.StringIO()
with redirect_stderr(err):
    got = cli.ensure_firmware(entry(size=1000), "")
check(got is None and "stopped and deleted" in err.getvalue(),
      "ensure_firmware reports the stopped download")
err = io.StringIO()
with redirect_stderr(err):
    got = cli.ensure_firmware(entry(), "")
check(got and "verified and cached" in err.getvalue(),
      "ensure_firmware downloads and says so")

print()
if fails:
    print("%d FAILED" % len(fails))
    sys.exit(1)
print("ALL ASSERTIONS PASSED")
