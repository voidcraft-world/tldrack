"""IOKit and CoreFoundation, bound once through ctypes: what this Mac's GPU, battery and sensors are read with.

Every reader here is a registry or event-system call in-process, tens of microseconds, never a fork
(`mac.py` says why nothing on this machine forks). Each binds lazily and answers None on a Mac
without the frameworks or the symbols: a readout goes missing, never the plugin.

`Frameworks` owns the argtypes, the CF helpers that read a value out (a number, a boolean, a
dictionary's entry) and a CFString cache, so `mac_gpu.py` and `mac_power.py` never repeat them.
"""

from __future__ import annotations

import ctypes
import ctypes.util
from functools import lru_cache

# <CoreFoundation/CFString.h>, <CoreFoundation/CFNumber.h>, <IOKit/IOKitLib.h>
CF_STRING_ENCODING_UTF8 = 0x08000100
CF_NUMBER_SINT64 = 4
CF_NUMBER_SINT32 = 3
IO_MAIN_PORT_DEFAULT = 0
KERN_SUCCESS = 0

io_object_t = ctypes.c_uint32


class Frameworks:
    """The two frameworks with every signature this plugin calls, and the CF readers over them."""

    def __init__(self) -> None:
        iokit = ctypes.CDLL(ctypes.util.find_library("IOKit") or "/System/Library/Frameworks/IOKit.framework/IOKit")
        cf = ctypes.CDLL(
            ctypes.util.find_library("CoreFoundation") or "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        iokit.IOServiceMatching.restype = ctypes.c_void_p
        iokit.IOServiceMatching.argtypes = [ctypes.c_char_p]
        iokit.IOServiceNameMatching.restype = ctypes.c_void_p
        iokit.IOServiceNameMatching.argtypes = [ctypes.c_char_p]
        iokit.IOServiceGetMatchingServices.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(io_object_t)]
        iokit.IOServiceGetMatchingService.restype = io_object_t
        iokit.IOServiceGetMatchingService.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        iokit.IOIteratorNext.restype = io_object_t
        iokit.IOIteratorNext.argtypes = [io_object_t]
        iokit.IOObjectRelease.argtypes = [io_object_t]
        iokit.IORegistryEntryCreateCFProperty.restype = ctypes.c_void_p
        iokit.IORegistryEntryCreateCFProperty.argtypes = [io_object_t, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFDictionaryGetValue.restype = ctypes.c_void_p
        cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p]
        cf.CFNumberCreate.restype = ctypes.c_void_p
        cf.CFNumberCreate.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p]
        cf.CFBooleanGetValue.restype = ctypes.c_bool
        cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
        cf.CFGetTypeID.restype = ctypes.c_ulong
        cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
        cf.CFNumberGetTypeID.restype = ctypes.c_ulong
        cf.CFBooleanGetTypeID.restype = ctypes.c_ulong
        cf.CFDictionaryGetTypeID.restype = ctypes.c_ulong
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        self.iokit, self.cf = iokit, cf
        self.number_type = cf.CFNumberGetTypeID()
        self.boolean_type = cf.CFBooleanGetTypeID()
        self.dictionary_type = cf.CFDictionaryGetTypeID()
        self._strings: dict[bytes, int] = {}

    def string(self, text: bytes) -> int:
        """A CFString that lives as long as the process: keys are a handful of constants, made once each."""
        made = self._strings.get(text)
        if made is None:
            made = self._strings[text] = self.cf.CFStringCreateWithCString(None, text, CF_STRING_ENCODING_UTF8)
        return made

    def value_of(self, value: int | None) -> int | bool | None:
        """A CF number as an int, a CF boolean as a bool; anything else (absent, a string, data) is None."""
        if not value:
            return None
        kind = self.cf.CFGetTypeID(value)
        if kind == self.boolean_type:
            return bool(self.cf.CFBooleanGetValue(value))
        if kind != self.number_type:
            return None
        out = ctypes.c_int64(0)
        return out.value if self.cf.CFNumberGetValue(value, CF_NUMBER_SINT64, ctypes.byref(out)) else None

    def dictionary_value(self, dictionary: int, key: bytes) -> int | bool | None:
        """`dictionary[key]` read by `value_of`. The value is borrowed: nothing to release."""
        return self.value_of(self.cf.CFDictionaryGetValue(dictionary, self.string(key)))

    def property_value(self, entry: int, key: bytes) -> int | bool | None:
        """A registry entry's top-level property, read by `value_of`, and released."""
        value = self.iokit.IORegistryEntryCreateCFProperty(entry, self.string(key), None, 0)
        if not value:
            return None
        try:
            return self.value_of(value)
        finally:
            self.cf.CFRelease(value)


@lru_cache(maxsize=1)
def frameworks() -> Frameworks | None:
    try:
        return Frameworks()
    except (OSError, AttributeError):  # no framework, or one without these symbols: every readout reads absent
        return None
