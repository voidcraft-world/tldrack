# devices/

A tldrack plugin that feeds the rack's **DEVICES** section: CPU and memory for this machine and for
every compute host you list, as `2.2/10 · 22%` cores busy and `21.4/32 GB · 67%` memory used. Where a
device reports them, the GPU's utilisation sits on the CPU row and swap on the memory row, so a device
stays two rows tall. A device whose disk is running out grows a third row, `DISK 884/995 GB · 89%`, and
only then: with a quarter or more of the disk left, nothing about it is drawn. A laptop's battery and its CPU's
temperature work the same way: a `BATT` row appears while the battery is low or draining (on its charger
too: the charger that cannot keep up with the load), and a `TEMP` row while the CPU runs hot. A closed
section says the worst of these in its head. The head draws one icon per device: a laptop for a machine
with a battery, a desktop for one without, a cloud for a rented one, and a dashed box until a check has read it.
Green is up, grey is connecting, amber with a dot needs a look, red and struck through is down. Every check
also leaves a point of a day's history, which the agent office draws as each machine's graphs of CPU, memory,
swap, battery, disk and temperature.
This machine also says what KIND of work holds its CPU: tests, agents' browsers, builds, file watching and more.
Optionally, which tmux session holds the memory here, who holds your resource lease, what each host is
running, and the machines you rent, with what they cost.

**Off by default.** On, it opens one long-lived ssh stream to each compute host while the section is
on screen, so nothing happens until you turn it on (§ Settings).

The hosts are the public core's `hosts.json`: each entry names an ssh alias from your own
`~/.ssh/config`. Where the file lives and what it holds is owned by the core
(`voidcraft_world_bridge/local_llm/hosts.py`). It is read on every request, so a host added to it
shows up on the next poll.

## Settings

The `plugins.devices` object of the operator's `settings.json` (where that file lives, and how plugins
read it: `plugins/README.md`). Read once, when the bridge loads the plugin; restart the bridge after a
change. While `enabled` is not `true`, no other key is read.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `enabled` | boolean | `false` | `true` turns the plugin on. Only a JSON `true` counts; a non-boolean is reported in the bridge log |
| `lease` | string | none | Absolute path (or `~/…`) to a Python file whose `status()` returns your resource lease's readout. Adds `lease` to this machine's row |
| `jobs` | list of strings | none | A command that prints what a host runs, one JSON line per sample. Adds `jobs` to each host's row |
| `test_gate` | list of strings | none | A command that prints what your test gate did, as one JSON line. Adds `test_gate` to this machine's row, while the TEST GATE switch is on |
| `cloud` | object of three lists | none | The commands that list, start and stop the machines you rent. Adds `cloud` to `/state` and `/vitals`, and a row per machine that is up, while the CLOUD MACHINES switch is on |
| `daemons` | list of strings | none | Command-line substrings of long-lived services that are never counted as orphans |
| `causes` | object of lists | none | Command-line substrings, by cause, that decide what kind of work a process is before the plugin's own rules do |

```json
{"plugins": {"devices": {
  "enabled": true,
  "jobs": ["~/.local/bin/host-jobs", "--json", "--every", "{seconds}", "--host", "{host}"],
  "daemons": ["my-mcp-service"],
  "causes": {"tests": ["my-test-runner"], "files": ["my-indexer"]}
}}}
```

A key that fails validation is logged once at load and left at its default. Every default does less.

### `enabled`

**Off** means nothing runs: no sampler, no thread, no subprocess, no file read, at load or on request.
The plugin stays loaded (so the bridge does not log a load failure), advertises no routes on
`/snapshot`, logs `devices: off (set plugins.devices.enabled in settings.json)` once at load, and answers
every request with

```json
404 {"error": "off", "enabled": false, "plugin": "devices", "hint": "set plugins.devices.enabled in settings.json"}
```

That is the same status a bridge without the plugin answers, so the rack's DEVICES section does not
appear.

### `lease`

A resource lease is your own scheme for sharing one machine between jobs: each job takes a ticket for
a slot (a GPU's memory budget, a login, the CPU) before it runs. This plugin has no lease of its own.
Name a Python file that defines `status()`, returning the readout in the shape of
`schemas/src/resource-lease.ts` `LeaseStatusSchema`; the plugin loads the file once and calls
`status()` every 10 s on its own sampling thread, never on a request. The path must be absolute, so it
names the same file whatever directory the bridge was started from.

Loading the file runs it inside the bridge: the same trust you give every plugin directory you list in
`plugins.json`. A file that fails to load, or has no callable `status`, is logged and costs the readout,
never the plugin. A `status()` that raises keeps the last good answer.

### `jobs`

A command this machine runs once per compute host, for as long as that host's row is sampled. It is
run directly, never through a shell, so a word is never re-split. Two placeholders are replaced in
whichever words carry them:

| Placeholder | Becomes |
|---|---|
| `{host}` | the host's name in `hosts.json` (required: a command that does not name the host cannot be per host) |
| `{seconds}` | the sample window, 10 |

The first word is resolved when the plugin loads: as given when it is a path, otherwise on the bridge's
`PATH`. A bridge started from a desktop launcher often has a shorter `PATH` than your shell, so an
absolute path is the reliable form.

The command prints one JSON object per line, one line per sample:

```jsonc
// values invented
{"window_s": 10, "jobs": [
  {"key": "nightly-build", "label": "NIGHTLY BUILD", "state": "running" | "held" | "idle",
   "procs": 7, "cores": 7.9, "rss": 123456789, "age_s": 960,
   "groups": [{"name": "compile", "count": 6, "state": "running", "cores": 7.8, "rss": 98765432}],
   "groups_more": 0}]}
```

`cores` is cores busy over the window, `rss` is bytes, `age_s` is seconds since the job started,
`groups` folds a job's processes by a safe name, and `groups_more` counts the groups left out. A line
that is not such an object (a banner, a warning) is skipped. Each row is rebuilt from exactly these
fields, text clipped to 120 characters and an unknown `state` read as `idle`, so nothing else the
command prints reaches the route. Still, **never put a command line or a secret in `key`, `label` or a
group `name`**: they are shown to any client the bridge admits. When the command exits, its last
stderr line becomes the row's `jobs.error` until it samples again.

### `test_gate`

A test gate is your own tool that agents ask for tests: it reuses a pass, joins a run in progress, runs the
file, or leaves it for a later full run. This plugin has no gate of its own. It takes two yeses: this command,
and **Test gate readout** on the Settings page, which is off until you switch it on and applies at once.

The command is run directly, never through a shell, and its first word is resolved as `jobs`' is. While DEVICES
is on screen it runs at most every 30 s, with 20 s to answer. The last line it prints is one JSON object:

```jsonc
// values invented
{"days": 3, "runs": 12, "files": 100, "ran": 20, "reused": 70, "joined": 2, "left": 8, "saved_s": 900,
 "jobs": 9, "waited": 1, "waited_s": 4.5, "reuse_off": null}
```

| Field | Meaning |
|---|---|
| `days`, `runs` | the span counted, and how often the gate was asked in it |
| `files` | test files asked for, required. `ran`, `reused` (a pass on the same inputs), `joined` (another run had it) and `left` (for a later full run) split it |
| `saved_s` | test seconds the reused passes did not spend |
| `jobs`, `waited`, `waited_s` | jobs queued for a core, how many had to wait, and for how long in all |
| `reuse_off` | why no pass is reused at the moment, or `null`. Drawn amber |

A count you leave out is not drawn, and any other field is dropped. A command that fails puts its last stderr
line in `test_gate.error`.

### `cloud`

A machine you rent by the hour, started and stopped by a tool of your own. This plugin knows no provider and holds no
credential. It takes two yeses: these commands, and **Cloud machines** on the Settings page, which is off until you
switch it on and applies at once. Without both, no command runs and no route has a new key.

```json
{"plugins": {"devices": {"enabled": true, "cloud": {
  "list": ["~/.local/bin/my-cloud", "list", "--json"],
  "start": ["~/.local/bin/my-cloud", "start"],
  "stop": ["~/.local/bin/my-cloud", "stop"]
}}}}
```

All three or none: one that does not validate drops the setting, because a machine that can be started here must be one
that can be seen and stopped here. Each is run directly, never through a shell, and its first word is resolved as
`jobs`' is.

**`list`** prints one JSON object, whole or on its last line, and has 60 s to answer. The shape is owned by
`schemas/src/cloud-host.ts` `CloudListSchema`:

```jsonc
// values invented
{"machines": [
  {"name": "rented-0", "provider": "example", "state": "live", "type": "large", "region": "north", "ssh": "rented-0",
   "started_at": "2026-01-02T03:04:05Z", "ends_at": "2026-01-02T05:04:05Z", "reclaim_at": null,
   "usd_per_h": 0.5, "usd_spent": 0.25}],
 "usd_limit": 10, "usd_total": 1.5, "can_start": false, "why_not": "one is running"}
```

| Field | Meaning |
|---|---|
| `name` | required, and shaped like an ssh alias: letters, digits, `.`, `_` and `-`. An object with a machine that has none is refused whole, so that no machine is left out in silence |
| `state` | `off`, `launching`, `live`, `reclaiming` (the provider takes it back at `reclaim_at`), `stopping` or `failed`. Any other word reads as `failed` |
| `ssh` | the alias in your ssh configuration that reaches it, or `null` |
| `started_at`, `ends_at`, `reclaim_at` | ISO 8601 with a zone. A time without one reads as `null` |
| `usd_per_h`, `usd_spent` | its price, and what it has cost since `started_at` |
| `usd_limit`, `usd_total` | the most you let it all spend, and what is spent |
| `can_start`, `why_not` | whether `start` would be allowed now, and why not. Only a JSON `true` allows it |

A field you leave out is `null`, and any other field is dropped. It is read at most every 15 s while DEVICES is open, and
once a minute while DEVICES is closed, a rack page is open and a machine is not `off`.

A machine that is `live` or `reclaiming` and has an `ssh` alias is sampled like any other host, `jobs` included, and its
row says `"cloud": true`. It is **never written to `hosts.json`**: other tools pick a host from that file to run work on.
If the file already has its name, that host keeps the row.

**In DEVICES** every machine `list` names has a row and a cloud icon, off or not, with one line on it:
`LIVE 42m · $0.61/h · $1.10 of $5`. `launching` counts up and `reclaiming` counts down to `reclaim_at`. A price or a sum
that is `null` reads `$—`. START is on the first machine that is `off`, STOP on the first that is not, and each takes two
presses: an armed START names the most it can cost, which is `usd_limit` less `usd_total`, or says that the limit is not
known. START is disabled, with the reason under it, while `can_start` is false or the limit is spent. A press that is
refused or fails says why there too. A `list` that names no machine gets one row to start from.

**`start` and `stop`** run on `POST /plugin/devices/cloud/start` and `/stop`, exactly as written here: a request that
carries an argument is refused. They spend your money, so they are yours alone: a request must carry the decision secret
the bridge hands its own page (`bridge/tldrack/decision_secret.py`), and an agent's shell is refused. One runs at a time, for 30 minutes at the most, and holds a restart of the bridge while
it does. **The rack sets no limit on what a start may cost.** The limit is your command's to keep: it should refuse, exit
non-zero and say why on stderr, whatever `can_start` said a moment ago. Its last stderr line is shown to any client the
bridge admits, as are the fields above, so keep an account id or an address out of them.

### `daemons`

This machine's row ranks memory by tmux session and counts **orphans**: agent CLIs and MCP servers that
launchd (or init) adopted after their session went away, which nothing on screen owns. Long-lived
services are adopted on purpose and are not strays: the tmux server and Codex's `app-server` are
excluded by name already. List any service of your own here (an MCP server you run as a daemon, for
instance) and a process whose command line contains one of these strings is never counted.

### `causes`

This machine's row splits its busy cores by **cause**. A process is what its own program says it is, and otherwise what
its parents are (`causes.py` has the rules):

| Cause | On screen | What it is |
|---|---|---|
| `tests` | TESTS | a test runner and everything it starts, except a browser |
| `browsers` | BROWSERS | an agent's browser: automation flags, a downloaded test build, a throwaway profile, or started by a tool |
| `builds` | BUILDS | type checks, linters, compilers, bundlers, language servers |
| `files` | FILES | file watching and indexing: Spotlight, `fseventsd`, Watchman and the like |
| `agents` | AGENTS | agent CLIs, their MCP servers, and what they run that is none of the above |
| `tldrack` | TLDRACK | the bridge, what it runs, ttyd and tmux |
| `apps` | APPS | the apps you opened, your own browser among them |
| `other` | OTHER | what no rule names, the system itself, and what no process accounts for |

The rules know common tools. Name yours here: a process whose command line contains one of a cause's strings is that
cause, whatever started it. The first cause that matches wins, in the order you list them. A cause that is not in the
table, or whose value is not a list of 1–32 non-empty strings, is reported in the bridge log and ignored; the rest still count.

**What is missed.** CPU is counted as the growth of each process's CPU time between two samples 10 s apart, a mean over
the last minute. A process that starts and ends between two samples is seen only through its parent, which inherits its
time when it ends: it is counted as its parent's cause, so a 3-second `pytest` run by an agent reads as `agents`. The last
seconds of a longer run keep its own cause, up to the rate it was last running at. On macOS a parent that belongs to another
user (`launchd` among them) cannot be asked, so what its ended children used is in no process. That part, and the kernel's
own time, is `unseen`, inside `other`.

## Route

`GET http://127.0.0.1:<status-port>/plugin/devices/state`. Responses only ever gain keys.

```jsonc
// values invented
{"version": 1, "sample_s": 2, "devices": [
  {"name": "local", "local": true, "state": "up", "os": "Darwin arm64", "cores": 10,
   "cpu_busy": 2.2, "mem_used": 22977224704, "mem_total": 34359738368,
   "swap_used": 2147483648, "swap_total": 4294967296, "swap_rate": 0,
   "gpu_pct": 38.0, "gpu_mem_used": 9663676416, "gpu_mem_total": null, "age_s": 0.8, "error": null,
   "disk": {"total": 2000398934016, "free": 1203257483264, "age_s": 12.4, "error": null},
   "power": {"pct": 41.0, "status": "discharging", "ac": true, "watts": -9.5, "pct_per_h": -18.2, "age_s": 12.4},
   "thermal": {"cpu_c": 88.0, "battery_c": 36.5, "age_s": 12.4},
   "session_memory": {"sessions": [{"session": "fix-login", "rss": 1073741824, "procs": 9}], "more": 0,
                      "orphans": {"rss": 0, "procs": 0}},
   "cpu_causes": {"window_s": 60.0, "age_s": 3.2, "busy": 2.3, "unseen": 0.2, "causes": [
     {"cause": "tests", "cores": 1.4, "sessions": [{"session": "fix-login", "cores": 1.4}], "more": 0},
     {"cause": "other", "cores": 0.9, "sessions": [], "more": 0}]}}]}
```

This machine comes first, then each host in `hosts.json` order.

| Field | Meaning |
|---|---|
| `state` | `connecting` (no sample yet, or reconnecting), `up`, `down` (`error` says why) |
| `cpu_busy` | cores busy over the last sample interval; `null` until there are two samples |
| `mem_used` / `mem_total` | bytes. "Used" is Activity Monitor's Memory Used on macOS, `MemTotal − MemAvailable` on Linux |
| `swap_used` / `swap_total` | bytes of swap in use and of swap there is. On macOS the total is what the kernel has allocated so far and grows on demand; `0` on Linux is no swap configured |
| `swap_rate` | bytes a second moving in and out of swap over the last sample interval; `null` until there are two samples. The level says how much was pushed out; the rate says the machine is short of memory now |
| `gpu_pct` | the busiest GPU's utilisation, 0–100; `null` on a device that reports no GPU (this machine on Linux, a Linux host without `nvidia-smi`) |
| `gpu_mem_used` / `gpu_mem_total` | bytes, summed over every GPU. Apple silicon shares one memory with the CPU, so its total is `null` |
| `age_s` | seconds since that sample |
| `disk` | `{total, free, age_s, error}`, bytes, of the volume that holds the home directory; `null` until the first check ends. `free` is what an unprivileged process can still write, and `age_s` ages this reading on its own: a disk is checked far less often than a sample is taken. A failed check keeps the last reading and puts why in `error`; a first check that fails has `error` and `null` for the rest |
| `power` | the battery, `null` on a device without one and until the first check: `pct` charge 0–100; `status` `charging`, `discharging`, `full`, `not_charging` or `unknown`; `ac` whether a charger is connected (`null`: the device does not say), so `discharging` with `ac` true is a charger losing to the load; `watts` the battery's own flow, positive into it, `null` where the driver reports none; `pct_per_h` the charge's slope over the last hour of points with one charger state, `null` until ten minutes of them. Owner: `power.py`, `history.py` |
| `thermal` | `{cpu_c, battery_c, age_s}`, °C: the hottest CPU package or die sensor, and the battery pack's; either `null` where the device has none. On macOS the CPU is the SoC's dies, read without root (`mac_power.py`); an Intel Mac reports only its battery |
| `session_memory` | this machine only, `null` until the first read: `{sessions: [{session, rss, procs, cpu_pct}], age_s, more, orphans: {rss, procs}}`, bytes, largest first. CPU is the OS process average (100% = one core); absent means unavailable. `age_s` ages the session sample independently of machine samples. Summed RSS is a ranking: it will not add up to the memory meter |
| `cpu_causes` | this machine only; `null` until two samples 10 s apart, and once the last is older than 45 s. `causes` has every cause (§ `causes`), largest first: `cores` busy, a mean over the last `window_s` seconds (60 at most), and the tmux `sessions` it belongs to, largest first, `more` counting those left out. `busy` is the machine's own count over the same window, `unseen` the part of it that no process accounts for, already inside `other`; both `null` where the machine has no such count. Names, numbers and session names only: never a command line, a path or a URL |
| `lease` | this machine only, and only with the `lease` setting; `null` until the first read |
| `test_gate` | this machine only, and only with the `test_gate` setting and its switch on; `null` until the first read, `{error}` when the command fails |
| `cloud` | `true` on a rented machine's row and absent on every other (§ `cloud`) |
| `jobs` | each host, only with the `jobs` setting; `null` until the first sample: `{window_s, rows, error, age_s}` |

With the `cloud` setting and its switch on, `/state` and `/vitals` also carry `cloud` beside `devices`: what `list`
printed, plus three keys (`schemas/src/cloud-host.ts` `CloudStatusSchema`).

```jsonc
// values invented
{"cloud": {"machines": […], "usd_limit": 10, "usd_total": 1.5, "can_start": false, "why_not": "one is running",
           "age_s": 4.2, "error": null, "action": {"verb": "start", "state": "done", "age_s": 95.0, "error": null}}}
```

`age_s` is `null` until `list` has answered once. When a read fails, `error` says why, the machines stay as last read,
and `can_start` is `false`. `action` is the newest press since the bridge started, `null` before one: `running`, `done`
or `failed`, its age counted from its start while it runs and from its end after.

`POST …/cloud/start` and `…/cloud/stop` answer 202 once the command runs, 409 while either one does, 400 to an argument,
403 without the operator's decision secret in `X-VC-Decision-Secret` and an allowed Origin, and 404 without both yeses.

`GET http://127.0.0.1:<status-port>/plugin/devices/disk` is every device's `disk` and nothing else, in the
same order:

```jsonc
// values invented
{"version": 1, "devices": [
  {"name": "local", "local": true, "disk": {"total": 2000398934016, "free": 1203257483264, "age_s": 3.1, "error": null}},
  {"name": "compute-0", "local": false, "disk": null}]}
```

It starts no sampler, and is `/vitals`'s disk alone: kept for a page one release behind.

`GET http://127.0.0.1:<status-port>/plugin/devices/vitals` is every device's slow readings, in the same
order, and starts no sampler either. The rack reads it while DEVICES is closed, so a closed section still says
a disk is low, a battery is draining or a laptop is hot:

```jsonc
// values invented
{"version": 1, "devices": [
  {"name": "compute-0", "local": false, "age_s": 41.0, "error": null,
   "disk": {"total": 2000398934016, "free": 1288490188800, "age_s": 41.0, "error": null},
   "power": {"pct": 41.0, "status": "charging", "ac": true, "watts": 18.6, "pct_per_h": 12.0, "age_s": 41.0},
   "thermal": {"cpu_c": 74.0, "battery_c": 36.5, "age_s": 41.0},
   "load": {"cores": 8, "cpu_pct": 37.5, "mem_used": 6164856832, "mem_total": 16118259712,
            "swap_used": 4289622016, "swap_total": 8589930496, "age_s": 41.0}}]}
```

`load` is the check's own coarse reading: `cpu_pct` is CPU busy since the previous history point, a
percentage of the whole machine (`vitals.py` says why). `age_s` and `error` at the top are the newest check's.

`GET http://127.0.0.1:<status-port>/plugin/devices/history[?hours=1..24][&points=12..288]` is the day those
checks left, bucketed for a graph: `hours` (default 24) cut into `points` (default 144) equal slices, oldest
first, each the mean of the points in it and `null` where it holds none. It starts no check and no sampler.

```jsonc
// values invented, two points shown of 144
{"version": 1, "span_s": 86400, "step_s": 600, "end": 1800000000.0, "devices": [
  {"name": "compute-0", "local": false,
   "series": {"cpu": [null, 37.5], "ram": [null, 38.2], "swap": [null, 4289622016],
              "battery": [null, 25.0], "disk": [null, 34.3], "temp": [null, 81.0]},
   "power": {…}, "thermal": {…}}]}
```

`cpu`, `ram`, `battery` and `disk` (used) are percentages, `swap` is bytes, `temp` the CPU's °C. `end` is the
bridge's clock, epoch seconds. The points are kept in the bridge's state directory
(`devices-history.json`), so a restart keeps the day.

The page makes every string, and decides when a disk, a battery or a temperature is worth drawing
(`ui/src/engine/terminal/device-readout.ts`). Any other method is 405.

## What it costs

Nothing while nobody is looking. Every GET of `/state` touches each device's sampler, and a sampler with
no such GET for 45 s stops. The rack reads `/state` only while DEVICES is open and on screen. Closed, it
reads `/vitals` once a minute instead, which touches no sampler (the second table below), and `/history`
once a minute while the rack is on screen, which checks nothing.

| Device | How | Per 2 s sample |
|---|---|---|
| this machine, macOS | ctypes `host_statistics` + `host_statistics64`, the `vm.swapusage` sysctl, and the GPU's I/O Registry entry, in-process | no subprocess, microseconds |
| this machine, Linux | `/proc/stat`, `/proc/meminfo` and `/proc/vmstat`, in-process; no GPU | no subprocess |
| a Linux host | ONE long-lived `ssh <alias> sh -c '<loop>'` reading `/proc` with shell builtins | forks `sleep`, and `nvidia-smi` where the host has one |
| a macOS host | the same stream, `ps` + `vm_stat` + `sysctl` + `ioreg` | forks a handful of small tools |

`session_memory`, `cpu_causes` (and `lease`) run on this machine's sampling thread every 10 s, and only while the
section is open: one `ps` and one `tmux` each time, shared by the first two. Measured over a minute on a 12-core Mac
with 813 processes and a load average of 39, forks included:

| Every 10 s | CPU time | Of one core |
|---|---|---|
| the whole read: `ps`, `tmux`, sessions and causes | 86 ms | 0.9% |
| of it, what `cpu_causes` adds: two `ps` columns, the ended-children counters (in-process) and the sums | 13 ms | 0.13% |

The `jobs` command, when set, is a second stream per
host, started and stopped with the first. A rented machine costs what a host does while it is up, plus one run of
`list` at the cadence of § `cloud`.

The slow readings (disk, battery, temperature, and the coarse CPU and memory a history point needs) are the
ones that outlive a closed section, on a clock of their own:

| Device | How | When |
|---|---|---|
| this machine, macOS | one `statvfs`, the Mach counters, the battery's registry entry and the SoC's die sensors, in the GET: no subprocess, about 10 ms (the die sensors are most of it) | every 10 s while DEVICES is open; every 5 minutes while it is closed and a rack page is open |
| this machine, Linux | one `statvfs`, `/proc`, and a few `/sys/class/power_supply`, `thermal` and `hwmon` files, in the GET | the same |
| a host | one `ssh <alias> sh -c '<script>'`, on its own thread: `/proc` and `/sys` with shell builtins and one `df` on Linux, a handful of small tools on macOS | every minute while DEVICES is open; every 5 minutes while it is closed and a rack page is open; never with no page open |

A check that fails is tried again after 5 minutes at the most, and gives up on its own after 30 s. Why these
are not lines on the sample stream: `vitals.py`. Keeping the day of history costs nothing more: a point is
what a check already read, written to disk at most every 10 minutes.

A GET never waits on ssh. A host that is asleep reads as `connecting`, then `down` with ssh's error, and
the stream retries after 5 s, then 15 s, then 60 s. A stream with no first sample after 45 s is killed
and retried, because ssh can stall in its key exchange with no error at all. Killing the stream ends the
remote loop on its next write. The why for each of these is in the module headers: `probe.py` (the
numbers), `sampler.py` (the lifecycle), `mac.py` (this machine) and `sessions.py` (the memory ranking).

## Enable it

1. On the rack's Settings page, PLUGINS tab, switch **devices** on. Nothing to edit: the bridge finds
   this directory in its own checkout. (Only an exact list, `TLDRACK_PLUGINS` or a `plugins.json`
   marked `"exact": true`, has no such row: there, add this directory's absolute path to the list.)
2. Press ENABLE on its row, twice: that says `plugins.devices.enabled`. The switch alone only mounts
   the plugin, because running it reaches other machines.
3. List your hosts in `hosts.json`. With none, the section shows this machine alone.
4. Restart the bridge: RESTART BRIDGE on the same tab, pressed twice.

By hand instead: set `plugins.devices.enabled` to `true` (§ Settings). `settings.json` wins over the
page, so `false` there keeps the plugin idle, and the row then names the key to set in the file in
place of ENABLE.

Dependencies: the standard library plus the public core, `voidcraft-world-bridge>=0.1.4,<0.2`, for
`hosts.json`'s reader, the ssh options and its JSON reader.

## Tests

```bash
uv run pytest          # from plugins/devices/
```

Every fixture value is invented.
