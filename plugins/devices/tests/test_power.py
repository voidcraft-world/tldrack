"""What a battery and a temperature reading mean (power.py), and this Mac's in-process readers (mac_power.py).
Every fixture value is invented."""

import platform

import pytest

from devices_plugin import mac_power
from devices_plugin.power import (
    Power,
    Thermal,
    battery_name,
    linux_power,
    linux_thermal,
    mac_battery,
    mac_battery_c,
    read_linux_supplies,
    read_linux_temps,
)

CHARGER = {"type": "Mains", "online": "1"}
UNPLUGGED = {"type": "Mains", "online": "0"}


def battery(**fields):
    return {"type": "Battery", "capacity": "50", **fields}


# ── Linux ────────────────────────────────────────────────────────────────────────────────────────


def test_a_battery_draining_on_its_charger_says_both():
    """The case the readout exists for: plugged in, and losing anyway."""
    power = linux_power({"ADP1": CHARGER, "BAT0": battery(status="Discharging", power_now="9500000")})
    assert power == Power(pct=50.0, status="discharging", ac=True, watts=-9.5)


def test_power_is_current_times_voltage_where_the_driver_gives_no_power():
    power = linux_power({"BAT0": battery(status="Charging", current_now="2000000", voltage_now="12500000")})
    assert power.watts == 25.0 and power.ac is None


def test_a_signed_current_reads_by_its_status_not_its_sign():
    assert linux_power({"BAT0": battery(status="Discharging", current_now="-1000000", voltage_now="10000000")}).watts == -10.0


@pytest.mark.parametrize(
    "status, expected",
    [("Full", "full"), ("Not charging", "not_charging"), ("Unknown", "unknown"), ("", "unknown")],
)
def test_a_battery_at_rest_moves_no_power(status, expected):
    power = linux_power({"AC": UNPLUGGED, "BAT0": battery(status=status, power_now="300000")})
    assert (power.status, power.watts, power.ac) == (expected, 0.0, False)


def test_a_peripheral_or_a_supply_with_no_charge_is_not_the_battery():
    supplies = {
        "apple_mfi_fastcharge": {"type": "Battery"},
        "hid-mouse": battery(scope="Device", capacity="90"),
    }
    assert linux_power(supplies) is None and battery_name(supplies) is None
    supplies["macsmc-battery"] = battery(capacity="28")
    assert linux_power(supplies).pct == 28.0 and battery_name(supplies) == "macsmc-battery"


def test_charge_and_temperature_use_the_same_first_system_battery():
    supplies = {"BAT2": battery(capacity="75"), "BAT0": battery(scope="Device"), "BAT1": battery(capacity="30")}
    zones = {"BAT0": ["32000"], "BAT1": ["34000"], "BAT2": ["36000"]}
    assert linux_power(supplies).pct == 30.0
    assert linux_thermal(zones, {}, battery_name(supplies)).battery_c == 34.0


def test_the_cpu_is_its_package_sensors_never_another_zone():
    zones = {"acpitz": ["105000"], "x86_pkg_temp": ["74000"], "BAT0": ["40200"]}
    hwmon = {"coretemp": ["71000", "69000"], "nvme": ["36000"]}
    assert linux_thermal(zones, hwmon, "BAT0") == Thermal(cpu_c=71.0, battery_c=40.2)
    assert linux_thermal(zones, {}, "BAT0") == Thermal(cpu_c=74.0, battery_c=40.2)
    assert linux_thermal({"acpitz": ["105000"]}, {}, None) is None


def test_a_t2_mac_battery_reads_from_its_hwmon_too():
    assert linux_thermal({}, {"macsmc_battery": ["32500"]}, "macsmc-battery") == Thermal(battery_c=32.5)


@pytest.mark.parametrize("value", ["-5000", "0", "200000", "garbage"], ids=["below zero", "zero", "boiling past", "not a number"])
def test_a_broken_sensor_is_no_reading(value):
    assert linux_thermal({}, {"coretemp": [value]}, None) is None


def test_this_machines_sysfs_is_read_by_field(tmp_path):
    (tmp_path / "power_supply" / "BAT0").mkdir(parents=True)
    for field, value in {"type": "Battery", "capacity": "61", "status": "Charging", "power_now": "5000000"}.items():
        (tmp_path / "power_supply" / "BAT0" / field).write_text(value + "\n")
    (tmp_path / "power_supply" / "BAT0" / "serial_number").write_text("never read\n")
    zone = tmp_path / "thermal" / "thermal_zone0"
    zone.mkdir(parents=True)
    (zone / "type").write_text("x86_pkg_temp\n")
    (zone / "temp").write_text("55000\n")
    monitor = tmp_path / "hwmon" / "hwmon0"
    monitor.mkdir(parents=True)
    (monitor / "name").write_text("coretemp\n")
    (monitor / "temp1_input").write_text("57000\n")
    supplies = read_linux_supplies(tmp_path / "power_supply")
    assert supplies == {"BAT0": {"type": "Battery", "capacity": "61", "status": "Charging", "power_now": "5000000"}}
    assert read_linux_temps(tmp_path) == ({"x86_pkg_temp": ["55000"]}, {"coretemp": ["57000"]})


# ── macOS ────────────────────────────────────────────────────────────────────────────────────────

APPLE_SILICON = {"CurrentCapacity": 80, "MaxCapacity": 100, "Voltage": 12500, "Temperature": 3068}


@pytest.mark.parametrize(
    "flags, amps, status, ac",
    [
        ({"IsCharging": True, "ExternalConnected": True}, 1500, "charging", True),
        ({"FullyCharged": True, "ExternalConnected": True}, 0, "full", True),
        ({"ExternalConnected": True}, 0, "not_charging", True),
        ({"ExternalConnected": True, "IsCharging": True}, -900, "discharging", True),
        ({"ExternalConnected": False}, -900, "discharging", False),
    ],
    ids=["charging", "full", "held at a limit", "draining on its charger", "on battery"],
)
def test_a_mac_battery_reads_its_flags_and_its_current(flags, amps, status, ac):
    power = mac_battery({**APPLE_SILICON, **flags, "InstantAmperage": amps})
    assert (power.pct, power.status, power.ac) == (80.0, status, ac)
    assert power.watts == round(amps * 12.5 / 1000, 1)


def test_an_intel_mac_reads_its_charge_in_milliamp_hours():
    assert mac_battery({"CurrentCapacity": 3000, "MaxCapacity": 6000, "ExternalConnected": "No"}).pct == 50.0


def test_ioreg_text_and_its_unsigned_negative_read_like_the_registry():
    power = mac_battery({**APPLE_SILICON, "ExternalConnected": "Yes", "IsCharging": "No", "Amperage": str(2**64 - 1000)})
    assert (power.status, power.watts) == ("discharging", -12.5)


def test_no_charge_reading_is_no_battery():
    assert mac_battery({}) is None and mac_battery({"CurrentCapacity": 5, "MaxCapacity": 0}) is None


def test_the_pack_temperature_is_in_hundredths():
    assert mac_battery_c(APPLE_SILICON) == 30.7 and mac_battery_c({}) is None


def test_the_hottest_die_is_the_cpu():
    readings = [("PMU tdie1", 61.2), ("PMU tdie9", 64.04), ("PMU tdev7", 80.0), ("NAND CH0 temp", 41.0), ("PMU tdie3", -1.0)]
    assert mac_power.cpu_celsius(readings) == 64.0
    assert mac_power.cpu_celsius([("gas gauge battery", 33.0)]) is None


def test_the_battery_entry_is_read_by_its_named_keys_only():
    assert "Serial" not in mac_power.BATTERY_KEYS and "BatteryData" not in mac_power.BATTERY_KEYS


@pytest.mark.skipif(platform.system() != "Darwin", reason="this Mac's registry")
def test_this_mac_reads_without_a_subprocess(monkeypatch):
    import subprocess

    def refuse(*_args, **_kwargs):
        raise AssertionError("a subprocess")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    power, thermal = mac_power.read_local()
    assert power is None or 0 <= power.pct <= 100
    assert thermal is None or thermal.cpu_c is None or 0 < thermal.cpu_c < 150
