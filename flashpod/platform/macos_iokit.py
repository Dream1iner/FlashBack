"""IOKit facts about a disk, by its BSD name, read without root.

What platform/macos.py's disk facts need and diskutil doesn't give: the
USB vendor and product id of the device above the disk, the IOKit class of
every ancestor, and how many logical units the USB mass-storage device
has. Read through ctypes from IOKit and CoreFoundation, so nothing new has
to be installed (no PyObjC). Every function returns None or an empty
result when it can't tell: the caller treats unknown as unknown, never as
a match.
"""

import ctypes

_IOKIT = "/System/Library/Frameworks/IOKit.framework/IOKit"
_CF = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"

kCFStringEncodingUTF8 = 0x08000100
kCFNumberSInt64Type = 4
kIORegistryIterateRecursively = 1

_lib = []


def _libs():
    if _lib:
        return _lib[0]
    try:
        iokit = ctypes.cdll.LoadLibrary(_IOKIT)
        cf = ctypes.cdll.LoadLibrary(_CF)
    except OSError:
        _lib.append(None)
        return None
    vp, u32 = ctypes.c_void_p, ctypes.c_uint32
    iokit.IOBSDNameMatching.restype = vp
    iokit.IOBSDNameMatching.argtypes = [u32, u32, ctypes.c_char_p]
    iokit.IOServiceGetMatchingService.restype = u32
    iokit.IOServiceGetMatchingService.argtypes = [u32, vp]
    iokit.IOObjectGetClass.restype = ctypes.c_int
    iokit.IOObjectGetClass.argtypes = [u32, ctypes.c_char_p]
    iokit.IOObjectConformsTo.restype = ctypes.c_bool
    iokit.IOObjectConformsTo.argtypes = [u32, ctypes.c_char_p]
    iokit.IORegistryEntryGetParentEntry.restype = ctypes.c_int
    iokit.IORegistryEntryGetParentEntry.argtypes = [u32, ctypes.c_char_p,
                                                     ctypes.POINTER(u32)]
    iokit.IORegistryEntryCreateCFProperty.restype = vp
    iokit.IORegistryEntryCreateCFProperty.argtypes = [u32, vp, vp, u32]
    iokit.IORegistryEntryCreateIterator.restype = ctypes.c_int
    iokit.IORegistryEntryCreateIterator.argtypes = [u32, ctypes.c_char_p, u32,
                                                    ctypes.POINTER(u32)]
    iokit.IOIteratorNext.restype = u32
    iokit.IOIteratorNext.argtypes = [u32]
    iokit.IOObjectRelease.restype = ctypes.c_int
    iokit.IOObjectRelease.argtypes = [u32]
    cf.CFStringCreateWithCString.restype = vp
    cf.CFStringCreateWithCString.argtypes = [vp, ctypes.c_char_p, u32]
    cf.CFRelease.argtypes = [vp]
    cf.CFGetTypeID.restype = ctypes.c_ulong
    cf.CFGetTypeID.argtypes = [vp]
    cf.CFNumberGetTypeID.restype = ctypes.c_ulong
    cf.CFBooleanGetTypeID.restype = ctypes.c_ulong
    cf.CFDictionaryGetTypeID.restype = ctypes.c_ulong
    cf.CFNumberGetValue.restype = ctypes.c_bool
    cf.CFNumberGetValue.argtypes = [vp, ctypes.c_int, vp]
    cf.CFBooleanGetValue.restype = ctypes.c_bool
    cf.CFBooleanGetValue.argtypes = [vp]
    cf.CFDictionaryGetValue.restype = vp
    cf.CFDictionaryGetValue.argtypes = [vp, vp]
    _lib.append((iokit, cf))
    return _lib[0]


def _cfstr(cf, s):
    return cf.CFStringCreateWithCString(None, s.encode("utf-8"),
                                        kCFStringEncodingUTF8)


def _to_py(cf, ref):
    """A CFNumber or CFBoolean as int/bool; anything else None."""
    if not ref:
        return None
    t = cf.CFGetTypeID(ref)
    if t == cf.CFNumberGetTypeID():
        v = ctypes.c_int64()
        if cf.CFNumberGetValue(ref, kCFNumberSInt64Type, ctypes.byref(v)):
            return v.value
        return None
    if t == cf.CFBooleanGetTypeID():
        return bool(cf.CFBooleanGetValue(ref))
    return None


def _prop(libs, entry, key, subkey=None):
    iokit, cf = libs
    k = _cfstr(cf, key)
    try:
        ref = iokit.IORegistryEntryCreateCFProperty(entry, k, None, 0)
    finally:
        cf.CFRelease(k)
    if not ref:
        return None
    try:
        if subkey is not None:
            if cf.CFGetTypeID(ref) != cf.CFDictionaryGetTypeID():
                return None
            sk = _cfstr(cf, subkey)
            try:
                return _to_py(cf, cf.CFDictionaryGetValue(ref, sk))
            finally:
                cf.CFRelease(sk)
        return _to_py(cf, ref)
    finally:
        cf.CFRelease(ref)


def _class(iokit, entry):
    buf = ctypes.create_string_buffer(128)
    if iokit.IOObjectGetClass(entry, buf) != 0:
        return ""
    return buf.value.decode("utf-8", "replace")


def _count_luns(libs, entry):
    """IOSCSILogicalUnitNub objects below ``entry``, or None if unreadable."""
    iokit, _cf = libs
    it = ctypes.c_uint32()
    if iokit.IORegistryEntryCreateIterator(entry, b"IOService",
                                           kIORegistryIterateRecursively,
                                           ctypes.byref(it)) != 0:
        return None
    n = 0
    try:
        while True:
            obj = iokit.IOIteratorNext(it.value)
            if not obj:
                break
            if iokit.IOObjectConformsTo(obj, b"IOSCSILogicalUnitNub"):
                n += 1
            iokit.IOObjectRelease(obj)
    finally:
        iokit.IOObjectRelease(it.value)
    return n


def disk_facts(bsd):
    """IOKit facts for whole disk ``bsd`` ("disk6"): a dict with
    ``io_classes`` (the disk's IOMedia class first, then each ancestor's),
    ``usb_vendor``, ``usb_product``, ``lun_count``, ``max_lun``,
    ``removable`` (IOMedia's Removable). Empty when IOKit isn't there or
    the disk isn't found."""
    libs = _libs()
    if not libs:
        return {}
    iokit, _cf = libs
    match = iokit.IOBSDNameMatching(0, 0, bsd.encode("utf-8"))
    if not match:
        return {}
    media = iokit.IOServiceGetMatchingService(0, match)   # consumes match
    if not media:
        return {}
    out = {"io_classes": [], "usb_vendor": None, "usb_product": None,
           "lun_count": None, "max_lun": None,
           "removable": _prop(libs, media, "Removable")}
    entry = media
    held = []
    try:
        for _depth in range(64):
            out["io_classes"].append(_class(iokit, entry))
            if out["usb_vendor"] is None:
                vid = _prop(libs, entry, "idVendor")
                pid = _prop(libs, entry, "idProduct")
                if vid is not None and pid is not None:
                    out["usb_vendor"], out["usb_product"] = vid, pid
            if out["max_lun"] is None:
                out["max_lun"] = _prop(libs, entry,
                                       "USB Mass Storage Characteristics",
                                       "Max Logical Unit Number")
            if out["lun_count"] is None and \
                    iokit.IOObjectConformsTo(entry, b"IOUSBMassStorageDriver"):
                out["lun_count"] = _count_luns(libs, entry)
            parent = ctypes.c_uint32()
            if iokit.IORegistryEntryGetParentEntry(entry, b"IOService",
                                                   ctypes.byref(parent)) != 0:
                break
            held.append(parent.value)
            entry = parent.value
    finally:
        for obj in held:
            iokit.IOObjectRelease(obj)
        iokit.IOObjectRelease(media)
    return out
