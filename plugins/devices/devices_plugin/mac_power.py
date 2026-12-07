"""This Mac's battery and temperatures, read in-process: the I/O Registry and the HID sensor hub.

THE BATTERY is `AppleSmartBattery`'s registry entry, the one `ioreg -rn AppleSmartBattery` and
`pmset -g batt` print. Only the named keys below are read, each on its own: that entry also carries
the pack's serial number, which must never reach a route.

THE CPU'S TEMPERATURE is the HID event system's thermal sensors (usage page 0xff00, usage 5): the
same sensors menu-bar monitors read, with no root and no `powermetrics`. On Apple silicon the SoC's
dies report as `PMU tdie<N>`; the hottest is the CPU's number. A Mac whose sensors use other names
(an Intel Mac reads its temperatures from the SMC, which needs more than this) reports none. The
event-system calls are not public API: every failure reads as "no temperature", never an error.
The pack's own temperature is the battery entry's `Temperature`, as on a remote Mac (vitals.py).

What each number means and how the rack reads it: vitals.py.
"""

from __future__ import annotations

import ctypes
import threading
from functools import lru_cache

from devices_plugin.iokit import IO_MAIN_PORT_DEFAULT, CF_NUMBER_SINT32, CF_STRING_ENCODING_UTF8, Frameworks, frameworks
from devices_plugin.power import Power, Thermal, mac_battery, mac_battery_c

BATTERY_SERVICE = b"AppleSmartBattery"
#: Every key `mac_battery` reads, and no other (module header: the serial).
BATTERY_KEYS = (
    "CurrentCapacity",
    "MaxCapacity",
    "IsCharging",
    "ExternalConnected",
    "FullyCharged",
    "InstantAmperage",
    "Amperage",
    "Voltage",
    "Temperature",
)

#: <IOKit/hidsystem/IOHIDEventTypes.h>: a temperature event, and its one float field.
HID_TEMPERATURE_EVENT = 15
HID_TEMPERATURE_FIELD = HID_TEMPERATURE_EVENT << 16
#: The vendor page and usage Apple's thermal sensors publish under.
HID_SENSOR_PAGE, HID_SENSOR_USAGE = 0xFF00, 5
CPU_SENSOR_PREFIX = "PMU tdie"


def battery_values(fw: Frameworks | None = None) -> dict[str, int | bool | None]:
    """`BATTERY_KEYS` off this Mac's battery entry; empty on a Mac without one (a desktop) or without the frameworks."""
    fw = fw or frameworks()
    if fw is None:
        return {}
    # The matching dictionary is consumed by the call: it is never released here.
    entry = fw.iokit.IOServiceGetMatchingService(IO_MAIN_PORT_DEFAULT, fw.iokit.IOServiceNameMatching(BATTERY_SERVICE))
    if not entry:
        return {}
    try:
        return {key: fw.property_value(entry, key.encode()) for key in BATTERY_KEYS}
    finally:
        fw.iokit.IOObjectRelease(entry)


class _Sensors:
    """One HID event-system client, made once and asked again on each read: making it is most of a read's cost."""

    def __init__(self, fw: Frameworks) -> None:
        iokit, cf = fw.iokit, fw.cf
        v = ctypes.c_void_p
        iokit.IOHIDEventSystemClientCreate.restype = v
        iokit.IOHIDEventSystemClientCreate.argtypes = [v]
        iokit.IOHIDEventSystemClientSetMatching.argtypes = [v, v]
        iokit.IOHIDEventSystemClientCopyServices.restype = v
        iokit.IOHIDEventSystemClientCopyServices.argtypes = [v]
        iokit.IOHIDServiceClientCopyProperty.restype = v
        iokit.IOHIDServiceClientCopyProperty.argtypes = [v, v]
        iokit.IOHIDServiceClientCopyEvent.restype = v
        iokit.IOHIDServiceClientCopyEvent.argtypes = [v, ctypes.c_int64, ctypes.c_int32, ctypes.c_int64]
        iokit.IOHIDEventGetFloatValue.restype = ctypes.c_double
        iokit.IOHIDEventGetFloatValue.argtypes = [v, ctypes.c_int32]
        cf.CFDictionaryCreate.restype = v
        cf.CFDictionaryCreate.argtypes = [v, ctypes.POINTER(v), ctypes.POINTER(v), ctypes.c_long, v, v]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetCount.argtypes = [v]
        cf.CFArrayGetValueAtIndex.restype = v
        cf.CFArrayGetValueAtIndex.argtypes = [v, ctypes.c_long]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFStringGetCString.argtypes = [v, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        self.fw = fw
        self.lock = threading.Lock()
        page, usage = ctypes.c_int32(HID_SENSOR_PAGE), ctypes.c_int32(HID_SENSOR_USAGE)
        keys = (v * 2)(fw.string(b"PrimaryUsagePage"), fw.string(b"PrimaryUsage"))
        values = (v * 2)(
            cf.CFNumberCreate(None, CF_NUMBER_SINT32, ctypes.byref(page)),
            cf.CFNumberCreate(None, CF_NUMBER_SINT32, ctypes.byref(usage)),
        )
        key_callbacks = v.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")
        value_callbacks = v.in_dll(cf, "kCFTypeDictionaryValueCallBacks")
        matching = cf.CFDictionaryCreate(
            None, keys, values, 2, ctypes.addressof(key_callbacks), ctypes.addressof(value_callbacks)
        )
        for value in values:
            cf.CFRelease(value)  # the dictionary retains its own
        self.client = iokit.IOHIDEventSystemClientCreate(None)
        if not self.client:
            cf.CFRelease(matching)
            raise OSError("no HID event system client")
        iokit.IOHIDEventSystemClientSetMatching(self.client, matching)
        cf.CFRelease(matching)
        self.services: int | None = None
        self.wanted: list[tuple[str, int]] = []

    def _wanted(self) -> list[tuple[str, int]]:
        """The sensors `fold_sensors` reads, named once and retained (lock held): listing every sensor and
        naming each is most of a read's cost, and the set does not change while the machine runs."""
        if self.services is None:
            iokit, cf = self.fw.iokit, self.fw.cf
            services = iokit.IOHIDEventSystemClientCopyServices(self.client)
            if not services:
                return []
            self.services = services  # retained for the process's life, like the client
            product = self.fw.string(b"Product")
            # One service per name: the hub lists most sensors twice, and each read is a round trip to the PMU.
            named: dict[str, int] = {}
            for index in range(cf.CFArrayGetCount(services)):
                service = cf.CFArrayGetValueAtIndex(services, index)
                name = _name(self.fw, iokit.IOHIDServiceClientCopyProperty(service, product)) if service else ""
                if _wanted_sensor(name):
                    named.setdefault(name, service)
            self.wanted = list(named.items())
        return self.wanted

    def read(self) -> list[tuple[str, float]]:
        """`(sensor name, °C)` of every CPU-die sensor that answered."""
        iokit, cf = self.fw.iokit, self.fw.cf
        found: list[tuple[str, float]] = []
        with self.lock:
            for name, service in self._wanted():
                event = iokit.IOHIDServiceClientCopyEvent(service, HID_TEMPERATURE_EVENT, 0, 0)
                if not event:
                    continue
                try:
                    found.append((name, iokit.IOHIDEventGetFloatValue(event, HID_TEMPERATURE_FIELD)))
                finally:
                    cf.CFRelease(event)
        return found


def _wanted_sensor(name: str) -> bool:
    return name.startswith(CPU_SENSOR_PREFIX)


def _name(fw: Frameworks, value: int | None) -> str:
    """A copied CFString as text, and released."""
    if not value:
        return ""
    try:
        buffer = ctypes.create_string_buffer(128)
        return (
            buffer.value.decode("utf-8", "replace")
            if fw.cf.CFStringGetCString(value, buffer, 128, CF_STRING_ENCODING_UTF8)
            else ""
        )
    finally:
        fw.cf.CFRelease(value)


@lru_cache(maxsize=1)
def _sensors() -> _Sensors | None:
    fw = frameworks()
    if fw is None:
        return None
    try:
        return _Sensors(fw)
    except (OSError, AttributeError, ValueError):  # a macOS without these symbols: no temperatures
        return None


def cpu_celsius(readings: list[tuple[str, float]]) -> float | None:
    """The hottest die (module header); a reading outside 0–150 °C is a broken sensor."""
    dies = [value for name, value in readings if name.startswith(CPU_SENSOR_PREFIX) and 0 < value < 150]
    return round(max(dies), 1) if dies else None


def read_cpu_celsius() -> float | None:
    sensors = _sensors()
    if sensors is None:
        return None
    try:
        return cpu_celsius(sensors.read())
    except OSError:
        return None


def read_local() -> tuple[Power | None, Thermal | None]:
    """This Mac's battery and temperatures: one registry entry and one sensor pass, no subprocess."""
    values = battery_values()
    cpu_c, battery_c = read_cpu_celsius(), mac_battery_c(values)
    thermal = Thermal(cpu_c=cpu_c, battery_c=battery_c) if cpu_c is not None or battery_c is not None else None
    return mac_battery(values), thermal
