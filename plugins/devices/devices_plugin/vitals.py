"""Each device's slow check: its disk, battery, temperature and a coarse CPU and memory reading, apart from the samplers.

── WHY IT IS NOT A SAMPLE ────────────────────────────────────────────────────
CPU and memory move by the second, and are sampled only while the DEVICES section is open
(sampler.py). A disk fills over hours, a battery drains over one, a laptop cooks while nobody has
the section open. So this check keeps a clock of its own, and the rack reads it through routes that
touch no sampler (`plugin.py`, `/vitals`, `/disk`): a closed section still learns that a disk is
full, a battery is draining on its charger, or a laptop is hot. Each check also records a point of
the day's history (history.py), which is what the office's graphs are drawn from.

── WHAT A CHECK COSTS, AND WHEN ONE RUNS ─────────────────────────────────────
A check runs only when a GET asks for a reading newer than the one held, and the asker says how
new: `OPEN_SECONDS` from `/state` (somebody is looking at the rows), `IDLE_SECONDS` from `/vitals`
and `/disk` (the section is closed). No GET, no check: a bridge with no rack page open asks
nothing of anyone.

This machine is read in the GET, in-process: one `statvfs`, the Mach counters `mac.py` reads, and
the battery and sensors (`mac_power.py` on macOS, a handful of sysfs files on Linux), no
subprocess. A compute host is one `ssh … sh -c '<REMOTE_SCRIPT>'` on a thread of its own, so a GET
never waits on a sleeping laptop. A one-shot, not a line on the host's sample stream: that stream
exists only while the section is open, and a `df` that hangs on a dead mount would stall the CPU
and memory readout with it. A one-shot ends by itself, in `CHECK_TIMEOUT_SECONDS` at the latest,
so there is nothing to stop when the plugin closes. On a Linux host the script reads `/proc` and
`/sys` with shell builtins and forks `df` once; on a macOS host it forks a handful of small tools.

── CPU OVER THE GAP BETWEEN POINTS ───────────────────────────────────────────
A one-shot cannot take a delta inside itself without sleeping, so the CPU figure is the delta of
the tick counters between this check and the last history point: the average over exactly the
time that point stands for. A gap longer than `CPU_SPAN_MAX_SECONDS` (nobody had a rack open) is
not averaged over; that point has no CPU. A macOS host reports the summed `ps %cpu` instead
(probe.py says why).

── A FAILED CHECK KEEPS THE LAST READING ─────────────────────────────────────
A host that is asleep, or whose ssh stalls, costs no reading: the last one stays with its age,
`error` says why the newest check failed, and it is tried again after `RETRY_SECONDS` at the
most. A machine that stopped answering because its disk filled still says so.
"""

from __future__ import annotations

import platform
import shlex
import subprocess
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from devices_plugin import mac, mac_power
from devices_plugin import power as power_module
from devices_plugin.disk import DiskReading, parse_df, read_local_disk, used_pct
from devices_plugin.history import History, Point
from devices_plugin.power import Power, Thermal, battery_name, linux_power, linux_thermal, mac_battery, mac_battery_c
from devices_plugin.probe import VM_PREFIX, Reading, Ticks, busy_cores, parse_block

#: How old a reading may be while the section is open. A minute: a cleanup shows before the
#: operator stops watching, for one short ssh a host a minute.
OPEN_SECONDS = 60.0
#: How old a reading may be while the section is closed: often enough to see a battery fall
#: through a quarter of its charge, rare enough to cost one ssh a host every five minutes.
IDLE_SECONDS = 300.0
#: This machine's reading is a few kernel calls, so it is never older than this while anybody asks.
LOCAL_SECONDS = 10.0
#: A failed check is tried again this soon, whatever the asker allows.
RETRY_SECONDS = 300.0
#: The longest a one-shot may take. ssh can stall in its key exchange with no error and no
#: timeout of its own (sampler.py, `FIRST_SAMPLE_SECONDS`).
CHECK_TIMEOUT_SECONDS = 30.0
#: The longest gap a CPU figure is averaged over (module header).
CPU_SPAN_MAX_SECONDS = 3600.0
ERROR_MAX = 200

#: Prefixes of the remote script's lines that carry one reading each (`parse_vitals`).
SUPPLY_PREFIX, ZONE_PREFIX, HWMON_PREFIX, BATTERY_PREFIX = "ps.", "tz.", "hw.", "bat."

#: What a host runs. Linux: `/proc` and `/sys` with builtins only, CPU hwmons named in power.py.
#: macOS: the stream's own tools (probe.py), and `AppleSmartBattery`'s named keys and no other,
#: because that entry also carries the pack's serial number. `exec 2>/dev/null`: a sysfs file a
#: driver refuses to read (EBUSY) is a missing reading, not a line of stderr.
REMOTE_SCRIPT = r"""exec 2>/dev/null
os=$(uname -s)
echo "os=$os $(uname -m)"
if [ "$os" = Linux ]; then
  echo "cores=$(getconf _NPROCESSORS_ONLN || nproc)"
  echo "page_size=$(getconf PAGESIZE)"
  read -r cpu < /proc/stat && echo "cpu=$cpu"
  while read -r key value _; do
    case $key in
      MemTotal:) echo "mem_total_kb=$value" ;;
      MemAvailable:) echo "mem_avail_kb=$value" ;;
      SwapTotal:) echo "swap_total_kb=$value" ;;
      SwapFree:) echo "swap_free_kb=$value"; break ;;
    esac
  done < /proc/meminfo
  for d in /sys/class/power_supply/*; do
    [ -d "$d" ] || continue
    n=${d##*/}
    for f in type scope status online capacity power_now current_now voltage_now; do
      [ -r "$d/$f" ] && read -r v < "$d/$f" && echo "ps.$n.$f=$v"
    done
  done
  for z in /sys/class/thermal/thermal_zone*; do
    read -r t < "$z/type" && read -r v < "$z/temp" && echo "tz.$t=$v"
  done
  for m in /sys/class/hwmon/hwmon*; do
    read -r n < "$m/name" || continue
    case $n in coretemp|k10temp|zenpower|cpu_thermal) ;; *) continue ;; esac
    for i in "$m"/temp*_input; do
      read -r v < "$i" && echo "hw.$n.${i##*/}=$v"
    done
  done
else
  echo "cores=$(sysctl -n hw.logicalcpu)"
  echo "mem_total=$(sysctl -n hw.memsize)"
  echo "cpu_pct=$(ps -A -o %cpu= | awk '{s+=$1} END {printf "%.1f", s}')"
  echo "swap=$(sysctl -n vm.swapusage)"
  vm_stat | sed 's/^/vm:/'
  ioreg -rn AppleSmartBattery -d 1 | sed -nE 's/^[[:space:]|+-]*"(CurrentCapacity|MaxCapacity|IsCharging|ExternalConnected|FullyCharged|InstantAmperage|Amperage|Voltage|Temperature)" = ([A-Za-z0-9-]+)$/bat.\1=\2/p'
fi
echo "df=$(df -Pk -- "$HOME" | tail -n 1)"
"""


@dataclass(frozen=True)
class Vitals:
    """One check of one device. A part is None where the device does not report it."""

    load: Reading | None = None
    disk: DiskReading | None = None
    power: Power | None = None
    thermal: Thermal | None = None


def vitals_argv(alias: str, options: tuple[str, ...], ssh: str = "ssh") -> list[str]:
    """The one-shot's argv. The alias rule is the stream's: owned by sampler.py (`ssh_argv`) — see the note there."""
    return [ssh, *options, "--", alias, "sh", "-c", shlex.quote(REMOTE_SCRIPT)]


def parse_vitals(text: str | None) -> Vitals | None:
    """The remote script's output. None when it held no reading at all (a login banner, a shell that ran nothing)."""
    fields: dict[str, str] = {}
    vm: list[str] = []
    supplies: dict[str, dict[str, str]] = {}
    zones: dict[str, list[str]] = {}
    hwmon: dict[str, list[str]] = {}
    battery: dict[str, str] = {}
    for line in (text or "").splitlines():
        if line.startswith(VM_PREFIX):
            vm.append(line[len(VM_PREFIX) :])
        elif "=" not in line:
            continue
        elif line.startswith((ZONE_PREFIX, HWMON_PREFIX)):
            # A sensor's name may hold anything; its value is a number, so split from the right.
            key, value = line.rsplit("=", 1)
            if line.startswith(ZONE_PREFIX):
                zones.setdefault(key[len(ZONE_PREFIX) :], []).append(value.strip())
            else:
                hwmon.setdefault(key[len(HWMON_PREFIX) :].rsplit(".", 1)[0], []).append(value.strip())
        elif line.startswith(SUPPLY_PREFIX):
            key, value = line.split("=", 1)
            name, _, part = key[len(SUPPLY_PREFIX) :].rpartition(".")
            if name:
                supplies.setdefault(name, {})[part] = value.strip()
        elif line.startswith(BATTERY_PREFIX):
            key, value = line.split("=", 1)
            battery[key[len(BATTERY_PREFIX) :]] = value.strip()
        else:
            key, value = line.split("=", 1)
            fields[key.strip()] = value.strip()
    load = parse_block(fields, vm) if "cores" in fields else None
    disk = parse_df(fields.get("df"))
    if supplies or zones or hwmon:
        power, thermal = linux_power(supplies), linux_thermal(zones, hwmon, battery_name(supplies))
    else:
        power = mac_battery(battery)
        battery_c = mac_battery_c(battery)
        thermal = Thermal(battery_c=battery_c) if battery_c is not None else None
    if load is None and disk is None and power is None and thermal is None:
        return None
    return Vitals(load=load, disk=disk, power=power, thermal=thermal)


def read_local_vitals() -> Vitals:
    """This machine, in-process (module header). Raises OSError when not even its disk reads."""
    try:
        load: Reading | None = mac.read_local()
    except OSError:
        load = None
    system = platform.system()
    if system == "Darwin":
        power, thermal = mac_power.read_local()
    elif system == "Linux":
        power, thermal = power_module.read_linux()
    else:
        power, thermal = None, None
    return Vitals(load=load, disk=read_local_disk(), power=power, thermal=thermal)


def run_one_shot(argv: list[str], timeout: float = CHECK_TIMEOUT_SECONDS) -> str:
    """`argv`'s stdout. Raises SubprocessError on a non-zero exit, with its last stderr line, and
    when it has not ended after `timeout` (`subprocess.run` kills it then)."""
    try:
        # stdin=DEVNULL and a session of its own: owned by sampler.py (`_popen`) — see the note there.
        done = subprocess.run(
            argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=False, start_new_session=True
        )
    except subprocess.TimeoutExpired:
        raise subprocess.SubprocessError(f"no answer in {timeout:g} s: the connection stalled") from None
    if done.returncode != 0:
        lines = [line.strip() for line in done.stderr.splitlines() if line.strip()]
        raise subprocess.SubprocessError(lines[-1] if lines else f"{Path(argv[0]).name} exited ({done.returncode})")
    return done.stdout


def _pct(part: float | None, whole: float | None) -> float | None:
    return round(part * 100 / whole, 1) if part is not None and whole else None


@dataclass
class _Entry:
    """What is held for one device. `alias` None is this machine. Each part keeps its last reading."""

    alias: str | None
    #: Each part's last reading and when it was read: a check that lacked a part leaves its age alone.
    parts: dict[str, tuple[object, float]] = field(default_factory=dict)
    read_at: float | None = None
    tried_at: float | None = None
    error: str | None = None
    checking: bool = False
    #: The CPU counters at the last history point, and its wall-clock time (module header).
    mark: tuple[Ticks, float] | None = None
    cpu_pct: float | None = None


def _thread(name: str, work: Callable[[], None]) -> None:
    threading.Thread(target=work, name=f"devices-vitals-{name}", daemon=True).start()


class VitalsChecker:
    """The last vitals of every device, the checks that renew them, and the day of points they leave (module header)."""

    def __init__(
        self,
        *,
        ssh_options: tuple[str, ...] = (),
        history: History | None = None,
        read_local: Callable[[], Vitals] = read_local_vitals,
        run: Callable[[list[str]], str] = run_one_shot,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        spawn: Callable[[str, Callable[[], None]], None] = _thread,
    ) -> None:
        """Everything past `history` is a seam for tests: `run` returns a one-shot's stdout or raises,
        `spawn` runs a host's check off the caller's thread, `wall` stamps history points."""
        self._ssh_options = ssh_options
        self.history = history if history is not None else History()
        self._read_local = read_local
        self._run = run
        self._clock = clock
        self._wall = wall
        self._spawn = spawn
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}
        self._closed = False

    def want(self, name: str, alias: str | None, max_age: float) -> None:
        """Ask for `name`'s vitals to be no older than `max_age` seconds, and return at once.

        `alias` None is this machine, read here. A host is read on a thread of its own. A check in
        flight, or one recent enough, makes this a no-op. A host re-pointed at another alias
        starts over: the old machine's readings are not the new one's.
        """
        with self._lock:
            entry = self._entries.get(name)
            if entry is None or entry.alias != alias:
                entry = self._entries[name] = _Entry(alias)
            now = self._clock()
            patience = max_age if entry.error is None else min(max_age, RETRY_SECONDS)
            if self._closed or entry.checking or (entry.tried_at is not None and now - entry.tried_at < patience):
                return
            entry.checking, entry.tried_at = True, now
        if alias is None:
            self._check(name, entry, self._read_local)
        else:
            argv = vitals_argv(alias, self._ssh_options)
            self._spawn(name, lambda: self._check(name, entry, lambda: parse_vitals(self._run(argv))))

    def _check(self, name: str, entry: _Entry, read: Callable[[], Vitals | None]) -> None:
        vitals, error = None, None
        try:
            vitals = read()
            if vitals is None:
                error = "the check printed nothing to read"
        except Exception as failure:  # noqa: BLE001 — a failed check costs one reading, never the GET or the thread
            error = (str(failure) or type(failure).__name__)[:ERROR_MAX]
        with self._lock:
            if self._entries.get(name) is not entry:
                return  # re-pointed or forgotten while this check was out: its answer is the old machine's
            entry.error, entry.checking = error, False
            if vitals is None:
                return
            entry.read_at = self._clock()
            for part in ("load", "disk", "power", "thermal"):
                value = getattr(vitals, part)
                if value is not None:
                    entry.parts[part] = (value, entry.read_at)
            point = self._point(entry, vitals)
        if self.history.record(name, entry.alias, point) and vitals.load is not None and vitals.load.ticks is not None:
            with self._lock:
                entry.mark = (vitals.load.ticks, point.t)

    def _point(self, entry: _Entry, vitals: Vitals) -> Point:
        """This check as a history point (lock held); sets the entry's CPU figure (module header)."""
        now = self._wall()
        load = vitals.load
        cpu = None
        if load is not None and load.ticks is not None:
            if entry.mark is not None and now - entry.mark[1] <= CPU_SPAN_MAX_SECONDS:
                cpu = _pct(busy_cores(entry.mark[0], load.ticks, load.cores), load.cores)
        elif load is not None and load.cpu_busy is not None:
            cpu = _pct(load.cpu_busy, load.cores)
        entry.cpu_pct = cpu
        return Point(
            t=now,
            cpu=cpu,
            ram=_pct(load.mem_used, load.mem_total) if load else None,
            swap=float(load.swap_used) if load and load.swap_used is not None else None,
            battery=vitals.power.pct if vitals.power else None,
            disk=used_pct(vitals.disk) if vitals.disk else None,
            temp=vitals.thermal.cpu_c if vitals.thermal else None,
            ac=vitals.power.ac if vitals.power else None,
        )

    # -- reading ---------------------------------------------------------------------------------
    def _part(self, entry: _Entry, part: str) -> tuple[object, float] | tuple[None, None]:
        """A part's last reading and its age in seconds (lock held)."""
        held = entry.parts.get(part)
        return (held[0], round(self._clock() - held[1], 1)) if held else (None, None)

    def disk(self, name: str) -> dict | None:
        """`{"total", "free", "age_s", "error"}`, bytes and seconds: the last disk reading, and why the
        newest check failed if it did. None until a check has ended."""
        with self._lock:
            entry = self._entries.get(name)
            if entry is None:
                return None
            reading, age = self._part(entry, "disk")
            if not isinstance(reading, DiskReading):
                return None if entry.error is None else {"total": None, "free": None, "age_s": None, "error": entry.error}
            return {"total": reading.total, "free": reading.free, "age_s": age, "error": entry.error}

    def snapshot(self, name: str) -> dict:
        """Every part as the routes serve it (README § Route): `power`, `thermal`, `load`, each None
        until a check has read one, and the check's own `age_s` and `error`."""
        rate = self.history.battery_rate(name)
        with self._lock:
            entry = self._entries.get(name)
            if entry is None:
                return {"age_s": None, "error": None, "power": None, "thermal": None, "load": None}
            power, power_age = self._part(entry, "power")
            thermal, thermal_age = self._part(entry, "thermal")
            load, load_age = self._part(entry, "load")
            return {
                "age_s": None if entry.read_at is None else round(self._clock() - entry.read_at, 1),
                "error": entry.error,
                "power": None
                if not isinstance(power, Power)
                else {
                    "pct": power.pct,
                    "status": power.status,
                    "ac": power.ac,
                    "watts": power.watts,
                    "pct_per_h": rate,
                    "age_s": power_age,
                },
                "thermal": None
                if not isinstance(thermal, Thermal)
                else {"cpu_c": thermal.cpu_c, "battery_c": thermal.battery_c, "age_s": thermal_age},
                "load": None
                if not isinstance(load, Reading)
                else {
                    "cores": load.cores,
                    "cpu_pct": entry.cpu_pct,
                    "mem_used": load.mem_used,
                    "mem_total": load.mem_total,
                    "swap_used": load.swap_used,
                    "swap_total": load.swap_total,
                    "age_s": load_age,
                },
            }

    def wall(self) -> float:
        """Now, on the clock history points are stamped with."""
        return self._wall()

    def keep(self, names: Iterable[str]) -> None:
        """Forget every device not named: a host removed from the file takes its readings with it.
        Its history stays until it ages out (history.py), so a hosts file read mid-write costs no day."""
        kept = set(names)
        with self._lock:
            for name in [name for name in self._entries if name not in kept]:
                del self._entries[name]

    def close(self) -> None:
        """No check starts after this; the history is written. One in flight ends by itself (module header)."""
        with self._lock:
            self._closed = True
        self.history.save(force=True)
