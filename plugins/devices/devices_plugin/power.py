"""What a device's battery and temperature readings mean: pure parsers, plus this machine's Linux reader.

── A BATTERY IS A LEVEL, A DIRECTION AND A RATE ──────────────────────────────
`pct` is the charge the OS shows (Linux's `capacity`, macOS's CurrentCapacity of MaxCapacity).
`status` is which way it moves: charging, discharging, full, or not_charging (on the charger and
holding). `ac` is whether a charger is connected at all, so `discharging` with `ac` true is the case
this readout exists for: a laptop whose charger cannot keep up with its load, draining while it
looks plugged in. `watts` is the battery's own flow, positive into it, negative out of it: how fast,
where the driver says (`power_now`, or `current_now` times `voltage_now`; a Mac's amperage times
voltage). A driver that reports none leaves it None, and the rate over time (vitals.py
`pct_per_h`) still says how fast it moves.

On Linux only a supply of type Battery with a `capacity` and no `scope` of Device counts: a
mouse or a phone on USB publishes a Battery too.

── A TEMPERATURE IS THE HOTTEST CPU SENSOR ───────────────────────────────────
`cpu_c` is the hottest CPU package or die sensor in °C: a Linux `coretemp`/`k10temp`/`zenpower`
hwmon, else the `x86_pkg_temp` or `cpu-thermal` zone; on a Mac the SoC's dies (`mac_power.py`). A
zone of another kind (`acpitz`, a chipset, a drive) is never taken for the CPU. `battery_c` is the
pack's own sensor where one is published. A reading outside 0–150 °C is a broken sensor, not heat.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

STATUSES = ("charging", "discharging", "full", "not_charging", "unknown")
LINUX_STATUS = {"Charging": "charging", "Discharging": "discharging", "Full": "full", "Not charging": "not_charging"}
#: Supplies that charge the battery when online.
CHARGER_TYPES = ("Mains", "USB", "USB_C", "USB_PD", "USB_PD_DRP", "Wireless")
CPU_HWMON = ("coretemp", "k10temp", "zenpower", "cpu_thermal")
CPU_ZONES = ("x86_pkg_temp", "cpu-thermal", "cpu_thermal", "soc_thermal")
#: The supply fields a Linux reading needs, and no other.
SUPPLY_FIELDS = ("type", "scope", "status", "online", "capacity", "power_now", "current_now", "voltage_now")
#: A Mac's amperage this far below zero is the battery feeding the machine, whatever the flags say.
DRAIN_MA = -50
SANE_C = (0.0, 150.0)


@dataclass(frozen=True)
class Power:
    """One battery (module header)."""

    pct: float
    status: str = "unknown"
    ac: bool | None = None
    watts: float | None = None


@dataclass(frozen=True)
class Thermal:
    """The hottest CPU sensor and the battery pack's, °C; None where the device has none."""

    cpu_c: float | None = None
    battery_c: float | None = None


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _celsius(milli: object) -> float | None:
    value = _number(milli)
    if value is None:
        return None
    celsius = value / 1000
    return round(celsius, 1) if SANE_C[0] < celsius < SANE_C[1] else None


# ── Linux ────────────────────────────────────────────────────────────────────────────────────────


def linux_power(supplies: Mapping[str, Mapping[str, str]]) -> Power | None:
    """`/sys/class/power_supply/<name>/<field>` by name and field, as a battery; None without one."""
    batteries = [
        fields
        for _name, fields in sorted(supplies.items())
        if fields.get("type") == "Battery" and _number(fields.get("capacity")) is not None and fields.get("scope") != "Device"
    ]
    if not batteries:
        return None
    battery = batteries[0]
    chargers = [fields for fields in supplies.values() if fields.get("type") in CHARGER_TYPES and "online" in fields]
    ac = any(fields.get("online") == "1" for fields in chargers) if chargers else None
    status = LINUX_STATUS.get(battery.get("status", ""), "unknown")
    power_uw = _number(battery.get("power_now"))
    current_ua, voltage_uv = _number(battery.get("current_now")), _number(battery.get("voltage_now"))
    flow = (
        abs(power_uw) / 1e6
        if power_uw is not None
        else abs(current_ua * voltage_uv) / 1e12
        if current_ua is not None and voltage_uv is not None
        else None
    )
    sign = {"charging": 1, "discharging": -1}.get(status, 0)
    watts = None if flow is None else round(flow * sign, 1) + 0.0  # + 0.0: a full battery's -0.0 reads 0.0
    return Power(pct=min(max(_number(battery["capacity"]) or 0.0, 0.0), 100.0), status=status, ac=ac, watts=watts)


def linux_thermal(zones: Mapping[str, list[str]], hwmon: Mapping[str, list[str]], battery: str | None) -> Thermal | None:
    """`zones` is millidegrees by thermal-zone type, `hwmon` by hwmon name; `battery` the battery supply's name."""
    cpu = [c for name in CPU_HWMON for c in map(_celsius, hwmon.get(name, [])) if c is not None]
    if not cpu:
        cpu = [c for name in CPU_ZONES for c in map(_celsius, zones.get(name, [])) if c is not None]
    pack: list[float] = []
    if battery:
        for source in (zones.get(battery, []), hwmon.get(battery.replace("-", "_"), [])):
            pack += [c for c in map(_celsius, source) if c is not None]
    if not cpu and not pack:
        return None
    return Thermal(cpu_c=max(cpu) if cpu else None, battery_c=max(pack) if pack else None)


def battery_name(supplies: Mapping[str, Mapping[str, str]]) -> str | None:
    """The name of the supply `linux_power` reads, for its thermal zone."""
    for name, fields in sorted(supplies.items()):
        if fields.get("type") == "Battery" and _number(fields.get("capacity")) is not None and fields.get("scope") != "Device":
            return name
    return None


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="ascii", errors="replace").strip()
    except OSError:  # a field the driver does not publish, or one it refuses to read (EBUSY, EIO)
        return None


def read_linux_supplies(root: Path = Path("/sys/class/power_supply")) -> dict[str, dict[str, str]]:
    supplies: dict[str, dict[str, str]] = {}
    for supply in sorted(root.glob("*")) if root.is_dir() else []:
        fields = {field: value for field in SUPPLY_FIELDS if (value := _read(supply / field)) is not None}
        if fields:
            supplies[supply.name] = fields
    return supplies


def read_linux_temps(sys: Path = Path("/sys/class")) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """(thermal zones by type, CPU hwmon temperatures by name), millidegrees as the kernel prints them."""
    zones: dict[str, list[str]] = {}
    for zone in sorted((sys / "thermal").glob("thermal_zone*")):
        kind, value = _read(zone / "type"), _read(zone / "temp")
        if kind and value is not None:
            zones.setdefault(kind, []).append(value)
    hwmon: dict[str, list[str]] = {}
    for monitor in sorted((sys / "hwmon").glob("hwmon*")):
        name = _read(monitor / "name")
        if not name:
            continue
        for sensor in sorted(monitor.glob("temp*_input")):
            if (value := _read(sensor)) is not None:
                hwmon.setdefault(name, []).append(value)
    return zones, hwmon


def read_linux() -> tuple[Power | None, Thermal | None]:
    """This machine on Linux: a few small sysfs reads, no subprocess."""
    supplies = read_linux_supplies()
    zones, hwmon = read_linux_temps()
    return linux_power(supplies), linux_thermal(zones, hwmon, battery_name(supplies))


# ── macOS ────────────────────────────────────────────────────────────────────────────────────────


def _signed64(value: object) -> int | None:
    """`ioreg` prints a negative amperage as its unsigned 64-bit pattern. Read as an integer: a float
    holds 53 bits, and the pattern's low ones are the reading."""
    if isinstance(value, bool):
        return None
    try:
        number = int(value) if isinstance(value, int) else int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number - 2**64 if number >= 2**63 else number


def _flag(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return {"yes": True, "no": False}.get(value.strip().lower())
    return None


def mac_battery(values: Mapping[str, object]) -> Power | None:
    """`AppleSmartBattery`'s keys (`mac_power.BATTERY_KEYS`): numbers, and booleans or `Yes`/`No`."""
    current, maximum = _number(values.get("CurrentCapacity")), _number(values.get("MaxCapacity"))
    if current is None or not maximum:
        return None
    charging, external, full = (_flag(values.get(key)) for key in ("IsCharging", "ExternalConnected", "FullyCharged"))
    # The instant reading where it is live; a gauge that has not sampled it reads 0, and the averaged one stands in.
    instant, averaged = _signed64(values.get("InstantAmperage")), _signed64(values.get("Amperage"))
    amps = instant or (averaged if averaged is not None else instant)
    volts = _number(values.get("Voltage"))
    if amps is not None and amps < DRAIN_MA:
        status = "discharging"
    elif full:
        status = "full"
    elif charging:
        status = "charging"
    elif external:
        status = "not_charging"
    else:
        status = "discharging"
    watts = round(amps * volts / 1e6, 1) + 0.0 if amps is not None and volts else None
    return Power(pct=round(min(max(current * 100 / maximum, 0.0), 100.0), 1), status=status, ac=external, watts=watts)


def mac_battery_c(values: Mapping[str, object]) -> float | None:
    """The pack's temperature: AppleSmartBattery's `Temperature`, in hundredths of a degree."""
    value = _number(values.get("Temperature"))
    return _celsius(value * 10) if value is not None else None
