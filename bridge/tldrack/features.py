"""Feature switches: the parts of a running rack the operator may turn off, from the page.

A bridge with no file runs everything: that is the whole product, and it is what a stranger
gets. The rack's Settings page (`ui/src/settings/`) lists each part with what it costs and what
is lost without it, and writes the answer here. `<config>/features.json` holds only what differs
from the default, which for nearly every part is what is OFF:

    {"version": 1, "off": ["code_watch", "plugin:phone-link"]}

A part that reaches off this machine or acts on it with no click is the other way round: off until
the operator switches it on, and then listed under `"on"`. Those are `update_check` (a `git fetch`
on a timer: a stranger's rack makes no network request they did not ask for) and `auto_update`
(pull, build, restart), and `auto_pr` (an agent asked to push its branch and open a pull request; owned by
`pr_ask.py`), and `auto_cleanup` (worktrees whose work landed are removed on a timer; the rules that keep one are owned by
`plugins/worktree/worktree/auto_cleanup.py`). An EXPERIMENTAL part starts off the same way, so a stranger's rack runs
only what has proved itself: `shared_memory` (the `/memory` and `/findings` routes; `shared_memory.py` owns what
it is), `incident_capture` (owned by `diagnostics.py`), `quiet_turns` (owned by `quiet_turns.py`), `session_tell`
(`/tells`; owned by `session_tell.py`), `adversarial_review`
(`/reviews`; owned by `review_service.py`), `auto_reviews` (a review of each new pull request, with no press; owned by
`auto_reviews.py`) and `lead_lessons` (`/lessons`; owned by `lessons/service.py`), the three parts that
can use the operator's Claude plan, each with its own yes, `playbooks` (the PLAYBOOKS page and the buttons that open it, above the canvas and in a terminal;
`ui/src/playbooks/`; `playbook_close`, which closes the session of a step that is done, is on, for it acts in a run the operator
started and in no other place), `project_map` (`/map`; owned by `project_map/`), `test_gate` (one line in DEVICES; owned by `plugins/devices/devices_plugin/gate_view.py`),
`cloud_hosts` (the operator's rented machines in DEVICES, with START and STOP; owned by
`plugins/devices/devices_plugin/cloud_view.py`),
and `script_runner` (`tldrack run`; `rack_script/access.py` owns who may use it). No code path defaults these on: the `default=False` row
is the only place their default is said. A build that predates `"on"` reads the file as if that key
were absent.
The third kind that starts off is an EXTRA: a plugin of the checkout's own `plugins/` that the
plugin list does not name. On a fresh clone those are coordinator and devices; beside a
`plugins.json` of the operator's, every checkout plugin that file leaves out. It has a switch, off,
and switching it on lists its key under `"on"`, so a plugin is turned on for the first time with no
file edited by hand. An exact list has no extras (`plugin_sources.py` owns that rule, and why a
sealed dev rack has none).

WHY NOT settings.json. That file is the operator's own hand, read once at startup, and it holds
the security posture (`allowed_origins`): no page may write it. This one is written by a page, so
it can only ever switch a part of this bridge OFF or back on. It names no path, no origin and no
code to load: a request carries a key out of the closed set this bridge built, and a key that is
not in the set is refused. So a plugin is switched by name and never added by a path. What may
mount is decided by `plugin_sources.py` alone. This file SUBTRACTS from the list the source named.
It ADDS only a plugin of the checkout's own `plugins/`, by its directory name, and never to an
exact list: the directory is the one `plugin_sources.py` found there, never one the file or a
request spelled. Nothing is installed either way. `plugins.json` is never written from here, and
neither is `settings.json`: the operator's list stays byte for byte what they wrote (a page that
created one would also freeze the checkout's defaults, since an existing file wins outright), and
what a page added is here, where one switch takes it away again.

TWO KINDS. A `now` switch is read by a loop on its next tick (the callables handed to
`freshness.py`, `agents_cli.py` and `ledger/scheduler.py`). A `restart` switch is read once, when
the bridge starts (a plugin is mounted or it is not); the view marks it `pending` until then.
A restart is its own request: nothing here makes one. The Settings page offers it as a
button pressed twice, and the restart itself is `update.py`'s (`POST /update`, action `restart`).

WHAT BECAME OF A PLUGIN. A plugin row also says how its directory fared at this start (`state`:
loaded, idle, off, failed, skipped; `error`; `mounted_as`), and the view lists the plugins this
bridge mounts itself (`builtins`), which have no directory and no switch. Owned by
`plugin_states.py` — see the note there. All of it is null on a bridge that was not told what it
mounted.

A GATED PLUGIN HAS A SECOND YES (`needs_setting`, `enable_key`). Coordinator and devices each also
keep a setting of their own, `plugins.<name>.enabled`, and mount idle without it: one reaches other
machines and one spends a model call, so being mounted is not being told to run. The operator says
that yes in either of two places:

- by hand, `plugins.<name>.enabled: true` in `settings.json`, as before; or
- on the page: the row's `enable_key` (`enabled:<name>`), written true by the same `POST /features`
  and stored under `"on"`. At the next start the plugin is handed `enabled: true` in its settings
  object (`plugin_context.py` reads `page_enabled`). `settings.json` is still never written.

WHY A KEY OF ITS OWN, AND NOT THE MOUNT SWITCH. A plugin named in the operator's list has its mount
switch on by default, and a preset (DEFAULTS) writes every switch to its default: neither is the
operator saying "run it". The enable key is in no list of switches, so no preset sends it; the page
sends it with the press on that plugin's own row. Switching the plugin off takes the yes back, here
and not on the page (`save`), so a preset that switches it off does too.

THE HAND WINS. The page's yes counts only while `settings.json` says nothing about `enabled` for
that plugin. A file that says `false` (or anything that is not `true`) keeps the plugin idle
whatever is stored here, and the row then offers no `enable_key`, only the line to edit. A write is
held to the same rule as the row: a yes for a plugin the file has spoken about is refused, whoever
sends it, so no yes is stored that no row offered. And a yes stored while the file was silent is
dropped by the next write once the file speaks, either way: left there, it would run the plugin the
day the operator deleted their own line. The key is offered for the closed set `SETTING_GATED`
alone: a plugin from the operator's own list that mounts idle keeps its own setting, and the row
shows the line to add. The row says which of the four the file is (`setting_said`: yes, no, silent,
unreadable), so the page words the ask from the file and never tells the operator to add a line
that is already there.

WHAT A PAGE ADDED IS SAID IN THE LOG, LIKE WHAT IT TOOK AWAY. A write that changes what is on (an
extra mounted, a gated plugin told to run, a default-off loop started) echoes the whole list
(`on_keys`), and a start names the plugins it mounts or runs on a page's word (`mountable`). An
operator reading the bridge's output sees every plugin that is there because a page said so.

`needs_setting` says it BEFORE the restart that would find out: true while neither the file ON DISK
NOW nor the stored yes turns the plugin on, false once one does, null for a plugin that keeps no
such setting. It is asked of the two in `SETTING_GATED` and of any plugin that mounted idle.

THE FILE IS TOLERANT, THE REQUEST IS STRICT. A file this bridge cannot read switches nothing off
and says so in the view and in `doctor`: a bad byte on disk must never take a part away silently,
and must never stop the bridge. A stored key this build does not know (a plugin since removed, a
switch from a newer build) is kept on disk and shown nowhere, and so is any other top-level key
of the file: a write changes the keys it was asked to change and replaces the file atomically. A POST naming an unknown key, a
value that is not true or false, or anything beside `set`, is a 400 and writes nothing.

Edited by hand while the bridge runs, the file is read again at the next start, not before.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

import click
from voidcraft_world_bridge.plugins import PLUGIN_NAME_RE
from voidcraft_world_bridge.shape import typed

from tldrack import paths
from tldrack.plugin_sources import PLUGINS_FILE, checkout_extras
from tldrack.plugin_states import IDLE, MountPlan, PluginState, builtin_names, mount_states
from tldrack.settings import SETTINGS_FILE, SettingsError, load_settings

FEATURES_FILE = "features.json"
VERSION = 1
NOW, RESTART = "now", "restart"
BRIDGE, PLUGINS = "bridge", "plugins"
#: What switching a part ON may do, for a card that asks for it (`settings_catalogue.py` § MARKS owns what each means).
SPENDS, SENDS, ACTS = "spends", "sends", "acts"
PLUGIN_PREFIX = "plugin:"
#: A gated plugin's second yes (module docstring § A gated plugin has a second yes).
ENABLE_PREFIX = "enabled:"
#: What `settings.json` says of `plugins.<name>.enabled`, as a row's `setting_said` (module
#: docstring § The hand wins). Only `SILENT` leaves the page's yes standing.
SAID_YES, SAID_NO, SILENT, UNREADABLE = "yes", "no", "silent", "unreadable"
#: The top-level keys of the file this module owns; any other is kept as found.
OWN_KEYS = frozenset({"version", "off", "on"})
#: Stored keys are capped so a hand-made file cannot make every read walk a large list.
MAX_OFF = 64
MAX_KEY = 80

CODE_WATCH, PUBLIC_STATUS, LEDGER_INGEST = "code_watch", "public_status", "ledger_ingest"
RACK_STATS = "rack_stats"
UPDATE_CHECK, AUTO_UPDATE = "update_check", "auto_update"
SHARED_MEMORY = "shared_memory"
SCRIPT_RUNNER = "script_runner"
QUIET_TURNS = "quiet_turns"
SESSION_TELL = "session_tell"
AUTO_PR = "auto_pr"
SESSION_INSPECTOR = "session_inspector"
INCIDENT_CAPTURE = "incident_capture"
ADVERSARIAL_REVIEW = "adversarial_review"
AUTO_REVIEWS = "auto_reviews"
LEAD_LESSONS = "lead_lessons"
PLAYBOOKS, PLAYBOOK_CLOSE = "playbooks", "playbook_close"
PROJECT_MAP = "project_map"
TEST_GATE = "test_gate"
CLOUD_HOSTS = "cloud_hosts"
AUTO_CLEANUP = "auto_cleanup"


@dataclass(frozen=True)
class Feature:
    key: str
    group: str
    title: str
    #: What it is for, what running it costs, and what the rack is without it: the page's three lines.
    does: str
    cost: str
    without: str
    applies: str = NOW
    #: Whether the page's LITE preset switches it off.
    lite: bool = False
    #: What a bridge with no file runs it as. False for the parts the module docstring names.
    default: bool = True
    #: Of `SPENDS`, `SENDS` and `ACTS`: what it may do once it is on.
    marks: tuple[str, ...] = ()


#: The bridge's own loops that have a switch. The state arbiter and the hooks are the rack, not a part of it.
BRIDGE_FEATURES: tuple[Feature, ...] = (
    Feature(
        CODE_WATCH,
        BRIDGE,
        "Code watch",
        "Notices when the bridge's own source changed under it, so `tldrack status` can say a restart is needed.",
        "Hashes the bridge and plugin source every 5 s.",
        "The bridge no longer knows its code is stale. Nothing else changes: useful only while you edit tldrack itself.",
        lite=True,
    ),
    Feature(
        PUBLIC_STATUS,
        BRIDGE,
        "Agent CLI cross-check",
        "Asks `claude agents --json` what each session is doing and compares it with the session index.",
        "One CLI run per Claude account every 15 s, every 5 s while the two disagree.",
        "Session state comes from the hooks and the session index alone, with no stand-in if that index stops parsing.",
        lite=True,
    ),
    Feature(
        RACK_STATS,
        BRIDGE,
        "Rack stats",
        "Counts what TLDRack itself uses: its own model calls, and the CPU and memory of its processes. The STATS page draws it.",
        "One `ps` a minute and a small local database, kept 90 days. It holds counts and model names, never text.",
        "The STATS page keeps what was recorded and adds nothing. Laya's calls and your sessions' cost are still counted.",
        lite=True,
    ),
    Feature(
        LEDGER_INGEST,
        BRIDGE,
        "Session ledger ingest",
        "Folds finished conversations into the searchable ledger behind the rack's history search.",
        "A low-priority child process every 15 minutes; the first run on a long history takes minutes.",
        "To see new conversations in History, select Refresh index or run `tldrack ledger ingest`.",
        lite=True,
    ),
    Feature(
        UPDATE_CHECK,
        BRIDGE,
        "Update check",
        "Asks the checkout's git remote whether its main branch moved, so the ⚙ button can say an update is waiting.",
        "One `git fetch` of the checkout's own remote every 5 minutes: a network request this machine makes unasked.",
        "No update indicator. CHECK NOW and UPDATE on the Settings page still work when pressed.",
        lite=True,
        default=False,
        marks=(ACTS,),
    ),
    Feature(
        AUTO_UPDATE,
        BRIDGE,
        "Auto-update",
        "Checks the remote every 5 minutes and, when main moved, pulls, rebuilds the page and restarts the bridge, with no click.",
        "The update check's `git fetch`, then a page build and a bridge restart of a few seconds each time main moves. "
        "Sessions keep running.",
        "You press UPDATE yourself, on the Settings page.",
        default=False,
        marks=(ACTS,),
    ),
    Feature(
        AUTO_PR,
        BRIDGE,
        "Agents open their pull requests",
        "When a turn ends in a worktree whose branch holds work and has no open pull request, asks the agent once to "
        "commit, push and open it, or to say why not. A Codex session hears the same rule beside its prompt. "
        "A LEAD's workers are never asked: their run opens theirs.",
        "One more reply per branch and conversation, and a `git status` as such a turn ends. The agent then pushes to "
        "your remote with no click.",
        "Work can sit on a branch with no pull request. The rack's NEEDS PR filter lists it, and the PR button opens one.",
        default=False,
        marks=(SPENDS, SENDS, ACTS),
    ),
    Feature(
        SHARED_MEMORY,
        BRIDGE,
        "Shared memory",
        "Experimental. Lets the rack's agents keep small notes under a key (`tldrack memory`), shared by the "
        "whole rack, one LEAD run or one session, and shows the rack's notes under MEMORY on the findings page. Each agent is told once "
        "per conversation how to record a bug outside its task. FIX on a problem starts an agent that works on it until its pull "
        "request, and uses your plans as any session does.",
        "A table in the rack's database, written only when an agent records something. An open rack reads how many "
        "problems wait every 15 s, and MEMORY rereads every 5 s while you look at it. Only your FIX starts an agent: at most "
        "three at once until you change that.",
        "`/memory`, `/findings` and `/fixes` refuse every read and write and store nothing; the findings page has no MEMORY and keeps "
        "no problems, and FINDINGS stays only for the reports while Adversarial review is on. No fix job starts, and one that "
        "works cannot answer. What is stored stays on disk for when it is back on.",
        lite=True,
        default=False,
        marks=(SPENDS, ACTS),
    ),
    Feature(
        SESSION_INSPECTOR,
        BRIDGE,
        "Session inspector",
        "Shows the execution chain and explains the selected session’s state from hooks, the index and observed work.",
        "One request per inspection. A live Claude session can read the process tree on demand.",
        "Live explanations and execution chains are hidden. Incident capture has its own switch.",
        lite=True,
    ),
    Feature(
        INCIDENT_CAPTURE,
        BRIDGE,
        "Incident capture",
        "Records stuck sessions, stalled wakes and lasting state disagreements for replay. Excludes prompts and commands.",
        "Up to 16 incidents across the rack in bridge memory. No disk writes or background polling.",
        "Stops collection and clears the incidents immediately. Restarting the bridge also clears them.",
        lite=True,
        default=False,
    ),
    Feature(
        SCRIPT_RUNNER,
        BRIDGE,
        "Script runner",
        "Experimental. A coordinator can hand "
        "the rack one Node script (`tldrack run`) that makes several rack calls and returns only what they add "
        "up to, and the findings page shows its recent runs.",
        "A few lines on each of a coordinator's prompts. When it runs a script: Node in its own shell, and a few hundred "
        "bytes of metadata per run in the bridge's memory.",
        "No coordinator hears of the runner or can run a script, and the findings page has no SCRIPT RUNS. "
        "Coordinators still work as they do now: each rack call prints its whole output to them.",
        lite=True,
        default=False,
    ),
    Feature(
        QUIET_TURNS,
        BRIDGE,
        "Quiet turns",
        "Experimental. A session whose turn the operator did not start (a rack wake, a finished background "
        "task, a peer's message) can say that the turn has nothing for them (`tldrack turn quiet`). The rack then "
        "does not mark that turn end as a reply to read. Laya judges it like any other turn, so open work "
        "is flagged as always.",
        "A few hundred bytes beside each prompt the operator did not type, naming the command. Nothing is stored.",
        "No session hears of the command and it refuses; every turn end is marked as it is today.",
        lite=True,
        default=False,
    ),
    Feature(
        SESSION_TELL,
        BRIDGE,
        "Session messages",
        "Experimental. One session can send another a message (`tldrack tell`). The rack types it once the other is free, "
        "marked as that session's and never as yours. Workers of a LEAD, fix jobs and sessions you paused take none.",
        "Each message starts a turn in the session that gets it, on that session's plan. At most 12 an hour between two sessions, "
        "30 an hour from one and 200 a day on the whole rack.",
        "The command refuses and nothing is typed. A message that still waits is taken back. What was sent stays in the rack's "
        "database for when it is back on.",
        lite=True,
        default=False,
        marks=(SPENDS, ACTS),
    ),
    Feature(
        ADVERSARIAL_REVIEW,
        BRIDGE,
        "Adversarial review",
        "Experimental. REVIEW on a session has a second model try to prove its work wrong: its whole branch, or its last "
        "finished turn. It returns a report and changes nothing.",
        "Each review is one call to Anthropic on your own Claude login: it counts against your plan, at most 2.00 USD at "
        "list price. Nothing is sent until you add a login (`tldrack review login`) and press REVIEW, give a LEAD run "
        "its reviews, or switch Automatic reviews on. A review past the plan's limit would be billed if extra usage is on "
        "in your Claude account: the rack refuses near the limit, and switching extra usage off there is the sure way.",
        "No REVIEW button, no reviews on the findings page, and nothing can start one. A review that is running is cancelled. "
        "Reports already stored stay on disk for when it is back on.",
        lite=True,
        default=False,
        marks=(SPENDS, SENDS),
    ),
    Feature(
        AUTO_REVIEWS,
        BRIDGE,
        "Automatic reviews",
        "Experimental. When one of your sessions opens a pull request, a second model checks it for bugs, once. Each bug it "
        "confirms goes to FINDINGS. It never holds up a merge and writes nothing on GitHub. Only pull requests opened while "
        "this is on are checked, and none that changes only docs.",
        "Each review is one call to Anthropic on your own Claude login: it counts against your plan, at most 2.00 USD at "
        "list price. It makes at most 40 a day, or the number you set, and waits while your plan is nearly full. A review past "
        "the plan's limit would be billed if extra usage is on in your Claude account: switching it off there is the sure way. "
        "It needs Adversarial review, Shared memory and a login (`tldrack review login`).",
        "No new pull request is reviewed by itself. The reviews you gave a LEAD run still are. One that was already sent "
        "finishes. REVIEW on a session works as before, and every report and finding stays.",
        lite=True,
        default=False,
        marks=(SPENDS, SENDS, ACTS),
    ),
    Feature(
        LEAD_LESSONS,
        BRIDGE,
        "LEAD lessons",
        "Experimental. REFLECT on a finished LEAD run starts a session that reads its record and drafts at most one lesson, which "
        "you keep or drop. A new worker reads the kept lessons that fit its step, at most two, in its brief. One of every three such "
        "steps goes without, for comparison.",
        "Each reflection is one session on an account that AUTO picks, with no cap of its own: it counts against that plan like "
        "any session, and closing it ends the reflection. Nothing starts until you press REFLECT, runs are read one at a time, "
        "and a run with no question, correction or failing check starts none. A minute after it has answered, its session closes.",
        "No LESSONS on the findings page, no lesson in a worker's brief, and nothing can start a reflection. One that is running is cancelled; its session stays open. "
        "Lessons already stored stay on disk for when it is back on. A run that ended before the first time this was on is never offered.",
        lite=True,
        default=False,
        marks=(SPENDS,),
    ),
    Feature(
        PLAYBOOKS,
        BRIDGE,
        "Playbooks",
        "Experimental. A page for the procedures you repeat: draw the steps on a board and press RUN. "
        "Opened with PLAYBOOKS, beside PLANS above the canvas or in a terminal's own row.",
        "One small read of this switch every 30 s from each open rack and PLAYBOOKS page, and one each time you come back to a "
        "terminal. While a playbook run is open, a look at its sessions every 15 s.",
        "No PLAYBOOKS button in the rack or a terminal, the page says that playbooks are off, and no step of a run starts.",
        lite=True,
        default=False,
        marks=(SPENDS, ACTS),
    ),
    Feature(
        PLAYBOOK_CLOSE,
        BRIDGE,
        "Close finished playbook steps",
        "Closes the session of a playbook step a minute after the step is checked off, once it is idle. Its result stays on the "
        "board, and ↺ reopens the session. One that you have open, starred, paused or wrote to again stays, and so does one that "
        "asks you something, holds a line you did not send, or has an open pull request from its worktree.",
        "A look at tmux every 15 s while the session of a finished step is still there, also after its run. With Playbooks off, "
        "nothing.",
        "The sessions of finished steps stay on the rack until you press CLOSE SESSIONS on the board.",
        marks=(ACTS,),
    ),
    Feature(
        PROJECT_MAP,
        BRIDGE,
        "Project map",
        "Experimental. What a project's finished LEAD runs led to, who decided what, and which questions are open. It covers only the "
        "repositories that you enroll, each with a switch of its own.",
        "In enabled projects the rack asks workers for a result card and asks other sessions for one if a turn reaches 20 tool calls. "
        "The rack stores submitted cards and the runs you open on the map in its database.",
        "The map says that it is off, for you and for every session, and no run is read for it. What was kept stays on disk for "
        "when it is back on.",
        lite=True,
        default=False,
    ),
    Feature(
        TEST_GATE,
        BRIDGE,
        "Test gate readout",
        "Experimental. For a project with its own test gate: one line in DEVICES with how many test files the gate reused, "
        "ran and left for later, and how many jobs waited for a core.",
        "Nothing until `plugins.devices.test_gate` in settings.json names your gate's command. Then that command, at most "
        "every 30 s, while DEVICES is open.",
        "No TESTS line in DEVICES, and the command never runs. Your gate works as before.",
        lite=True,
        default=False,
    ),
    Feature(
        CLOUD_HOSTS,
        BRIDGE,
        "Cloud machines",
        "Experimental. For a machine you rent through a command of your own: DEVICES shows its state and what it costs, samples "
        "it like a compute host while it is up, and can start and stop it.",
        "Nothing until `plugins.devices.cloud` in settings.json names your list, start and stop commands. Then the list command, "
        "at most every 15 s while DEVICES is open, and once a minute while a machine is up and a rack page is open. A start costs "
        "what your own command spends: the rack sets no limit.",
        "No cloud machine in DEVICES, and none of the three commands runs. A machine that is up stays up, and so does its cost.",
        lite=True,
        default=False,
        marks=(SPENDS,),
    ),
    Feature(
        AUTO_CLEANUP,
        BRIDGE,
        "Automatic cleanup",
        "Removes finished worktrees by itself: the worktree, its sessions and its branch, in every repository the rack serves. "
        "Only when the work is proven landed, nothing in it would be lost, nobody uses it and it has been idle for the hours set "
        "below. The branch tip is kept: `tldrack repo restore <branch>` brings it back.",
        "Every 15 minutes, a look at one repository at low priority, and at most 5 removals. `tldrack repo auto --dry-run` "
        "shows what it would take, and changes nothing.",
        "Finished worktrees stay until you press CLEAN or CLEANUP.",
        lite=True,
        default=False,
        marks=(ACTS,),
    ),
)

#: The bridge's own parts that are off until switched on. A plugin the source named never is; a
#: checkout extra is (module docstring), and is told apart by `FeatureSwitches.starts_off`.
DEFAULT_OFF = frozenset(feature.key for feature in BRIDGE_FEATURES if not feature.default)

#: The checkout's plugins, in the page's words. `plugins/README.md` owns what each one is; a plugin
#: directory not named here still gets a switch, with `UNKNOWN_PLUGIN`'s lines.
PLUGIN_NOTES: dict[str, tuple[str, str, str]] = {
    "worktree": (
        "The + WORKTREE button, the branch harbor and the PR button.",
        "Reads git and `gh pr list` while a rack page is open.",
        "Agents still run; you make worktrees and pull requests by hand.",
    ),
    "agent-canvas": (
        "The canvas pane: what an agent draws beside its terminal, and its one-click questions.",
        "A file watcher every 1.5 s, and a page in the rack that polls it.",
        "No canvas, no ◧ DRAW, no ◇ SKILLS.",
    ),
    "claude-skills": (
        "The terminal's CHECKS button and the skills view.",
        "One scan when the bridge starts.",
        "Those buttons are not drawn.",
    ),
    "laya": (
        "The local review model: reads a finished turn and marks the row ✅ or ⚠️.",
        "About 2 GB of disk, and a model server that loads on demand and stops after 15 idle minutes.",
        "Rows show 💬 reply ready instead of a verdict, and there is nothing to grade.",
    ),
    "phone-link": (
        "Grade verdicts from an Android phone over USB.",
        "A long-lived `adb track-devices` when adb is installed, and a check every 30 s while a phone is attached.",
        "The phone app shows UNLINKED.",
    ),
    "code-map": (
        "The Code page: every tracked file of your saved repositories, drawn by its lines.",
        "Nothing until the page is open; then one read of the repository, about a second for a large one.",
        "The Code page says it is off.",
    ),
    "coordinator": (
        "Audits local Claude Code sessions for unfinished work.",
        "A model call per audit, when one is asked for.",
        "No audit findings.",
    ),
    "devices": (
        "The rack's DEVICES section: CPU and memory of this machine and each compute host.",
        "A sampler every 2 s while the section is open; closed, one disk check an hour per host.",
        "No DEVICES section.",
    ),
}
UNKNOWN_PLUGIN = (
    "A plugin from your own plugin list.",
    "Whatever it starts when it mounts.",
    "Its routes and its part of the page.",
)
#: What a plugin may do once it runs, by directory name; one that is not in `PLUGIN_NOTES` may do anything.
PLUGIN_MARKS: dict[str, tuple[str, ...]] = {"coordinator": (SPENDS, SENDS), "devices": (ACTS,)}
#: The checkout's plugins that also keep `plugins.<name>.enabled` in `settings.json` (module
#: docstring § A gated plugin has a second yes). Each mounts under its directory's name. A test
#: holds both to their own source.
SETTING_GATED = frozenset({"coordinator", "devices"})


def plugin_key(name: str) -> str:
    return f"{PLUGIN_PREFIX}{name}"


def plugin_feature(name: str, default: bool = True) -> Feature:
    """A plugin directory's switch. `default` is False for a checkout extra."""
    does, cost, without = PLUGIN_NOTES.get(name, UNKNOWN_PLUGIN)
    marks = PLUGIN_MARKS.get(name, () if name in PLUGIN_NOTES else (SPENDS, SENDS, ACTS))
    return Feature(plugin_key(name), PLUGINS, name, does, cost, without, applies=RESTART, default=default, marks=marks)


def enable_key(name: str) -> str:
    return f"{ENABLE_PREFIX}{name}"


def plugin_names(names: Iterable[str]) -> tuple[str, ...]:
    """`names` without repeats, and without any that no plugin could be named."""
    return tuple(dict.fromkeys(name for name in names if PLUGIN_NAME_RE.fullmatch(name)))


def state_fields(state: PluginState | None) -> dict[str, str | None]:
    """A plugin row's three load fields; all null when this bridge was not told what it mounted."""
    if state is None:
        return {"state": None, "error": None, "mounted_as": None}
    return {"state": state.state, "error": state.error, "mounted_as": state.mounted_as}


def features_path() -> Path:
    return paths.config_file(FEATURES_FILE)


def setting_said(name: str, settings_file: Path) -> str:
    """What `settings_file`, as it is on disk now, says of `plugins.<name>.enabled`: `SAID_YES`
    when it is a JSON true, `SILENT` when the file says nothing about it (no file, no object for
    the plugin, no such key), and `SAID_NO` for any other value. A file that cannot be read is
    `UNREADABLE`: it turns nothing on, and is no silence either."""
    try:
        settings = load_settings(settings_file).plugin_settings(name)
    except SettingsError:
        return UNREADABLE
    if "enabled" not in settings:
        return SILENT
    return SAID_YES if settings["enabled"] is True else SAID_NO


def stored_body(path: Path) -> dict | None:
    """`features.json` as parsed JSON, or None when there is no file. Raises `OSError` or `ValueError`."""
    try:
        body = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    return body if isinstance(body, dict) else {}


def page_enabled(path: Path | None = None) -> frozenset[str]:
    """The gated plugins the operator said yes to on the Settings page, by name, as the file on
    disk says now (module docstring § A gated plugin has a second yes). `plugin_context.py` asks
    once, when it builds the context a start hands its plugins. A file that cannot be read says
    yes to nothing."""
    try:
        body = stored_body(features_path() if path is None else path)
        on = parse_stored(body)[1] if body is not None else frozenset()
    except (OSError, ValueError):
        return frozenset()
    return frozenset(name for name in SETTING_GATED if enable_key(name) in on)


def parse_stored(body: object) -> tuple[frozenset[str], frozenset[str]]:
    """`features.json`'s parsed body → `(the keys that are off, the keys that are on)`. `"on"` is
    optional: only a default-off part is ever listed there. Raises `ValueError`."""
    data: dict = typed(body, dict, {})
    if not data or data.get("version") != VERSION:
        raise ValueError(f"expected an object with version {VERSION}")
    lists: list[frozenset[str]] = []
    for name, keys in (("off", data.get("off")), ("on", data.get("on", []))):
        if not isinstance(keys, list) or len(keys) > MAX_OFF:
            raise ValueError(f"{name} must be a list of at most {MAX_OFF} keys")
        if not all(isinstance(key, str) and 0 < len(key) <= MAX_KEY and key.isprintable() for key in keys):
            raise ValueError(f"every key in {name} must be a short one-line string")
        lists.append(frozenset(keys))
    return lists[0], lists[1]


class FeatureSwitches:
    """What is off, in memory and on disk. Thread-safe: the loops ask `on()` from their own threads."""

    def __init__(self, path: Path | None = None, plugins: Iterable[str] = ()) -> None:
        self.path = path or features_path()
        #: The config directory's other files this module READS, never writes: every file of the
        #: config role sits in one directory (`paths.config_file`), so each is beside the switches.
        self.settings_file = self.path.with_name(SETTINGS_FILE)
        self.plugins_file = self.path.with_name(PLUGINS_FILE)
        #: Where a line about what a page added goes (module docstring § What a page added): the
        #: bridge's own output, beside the lines that say what was switched off.
        self.log: Callable[[str], None] = click.echo
        self._lock = RLock()
        self._plugins: tuple[str, ...] = ()
        #: The checkout extras, by directory name, and their keys: the plugin switches that start off.
        self._extras: tuple[str, ...] = ()
        self._extra_keys: frozenset[str] = frozenset()
        #: What this start handed to the plugin loader (`mountable` records it), and what the loader
        #: made of it (`mounted`). None on a bridge that mounted nothing through here.
        self.mount_plan: MountPlan | None = None
        self._states: dict[str, PluginState] | None = None
        self._builtins: tuple[str, ...] = ()
        self.error: str | None = None
        self._off: frozenset[str] = frozenset()
        self._on: frozenset[str] = frozenset()
        #: The file's top-level keys that are not this module's, written back as found.
        self._rest: dict = {}
        try:
            body = stored_body(self.path)
            if body is not None:
                self._off, self._on = parse_stored(body)
                self._rest = {key: value for key, value in body.items() if key not in OWN_KEYS}
        except (OSError, ValueError) as exc:
            self.error = f"{self.path.name} could not be read, so nothing is switched off: {exc}"
        #: What this process started with: a `restart` switch runs as this says, whatever is saved since.
        self._boot_off, self._boot_on = self._off, self._on
        self.offer_plugins(plugins)

    def offer_plugins(self, names: Iterable[str], extras: Iterable[str] = ()) -> None:
        """The plugin directories the source named (`plugin_sources.py`), by directory name: each
        one gets a switch. A name no plugin could have is not offered, and so is never skipped.
        `extras` are the checkout's plugins the source did not name: each gets a switch that starts
        off. A name the source also named is the source's, never an extra."""
        with self._lock:
            self._plugins = plugin_names(names)
            self._extras = tuple(name for name in plugin_names(extras) if name not in self._plugins)
            self._extra_keys = frozenset(plugin_key(name) for name in self._extras)

    def known(self) -> list[Feature]:
        with self._lock:
            return [
                *BRIDGE_FEATURES,
                *(plugin_feature(name) for name in self._plugins),
                *(plugin_feature(name, default=False) for name in self._extras),
            ]

    def enable_keys(self) -> frozenset[str]:
        """The enable keys a write may name: one per offered plugin of the closed gated set."""
        with self._lock:
            return frozenset(enable_key(name) for name in (*self._plugins, *self._extras) if name in SETTING_GATED)

    def told_to_run(self, name: str) -> tuple[bool, bool]:
        """A gated plugin's yes from the page: as it is stored now, and as this bridge started with it."""
        with self._lock:
            return enable_key(name) in self._on, enable_key(name) in self._boot_on

    def starts_off(self, key: str) -> bool:
        """Whether `key` is off until switched on, and so stored under `"on"` (module docstring)."""
        with self._lock:
            return key in DEFAULT_OFF or key in self._extra_keys

    def on(self, key: str) -> bool:
        with self._lock:
            return key in self._on if self.starts_off(key) else key not in self._off

    def started_on(self, key: str) -> bool:
        """Whether `key` was on when this bridge started: what a `restart` switch runs as."""
        with self._lock:
            return key in self._boot_on if self.starts_off(key) else key not in self._boot_off

    def mounted(self, registry: Mapping[str, object]) -> None:
        """The plugin registry this start built, so a plugin row can say how its directory fared
        (`plugin_states.py`). Called once, by the handler that serves the registry. A join that
        cannot be made leaves the rows saying nothing: this is a readout, and must never be the
        reason a bridge does not start."""
        with self._lock:
            plan = self.mount_plan
            self._states, self._builtins = None, ()
            if plan is None:
                return
            try:
                self._states, self._builtins = mount_states(plan, registry), tuple(builtin_names(plan, registry))
            except Exception:  # noqa: BLE001 — see the docstring: a readout never stops the bridge
                self._states, self._builtins = None, ()

    def off_keys(self) -> list[str]:
        """The known switches the operator turned off, for `doctor` and the startup echo. A part that
        is off by default and still off is not one of them."""
        with self._lock:
            return [feature.key for feature in self.known() if feature.default and feature.key in self._off]

    def on_keys(self) -> list[str]:
        """What a page ADDED, for `doctor` and the echo: the known switches that start off and are
        on, then each offered gated plugin's stored yes. The other half of `off_keys`."""
        with self._lock:
            switched = [feature.key for feature in self.known() if not feature.default and feature.key in self._on]
            return [*switched, *sorted(self.enable_keys() & self._on)]

    def _plugin_fields(self, name: str, said: dict[str, str]) -> dict[str, str | bool | None]:
        """A plugin row's load fields, its `needs_setting`, its `enable_key` and its `setting_said`
        (module docstring). `said` is one view's memory of the settings file, so a view reads it
        once however many rows ask."""
        state = (self._states or {}).get(name)
        fields: dict[str, str | bool | None] = {
            **state_fields(state),
            "needs_setting": None,
            "enable_key": None,
            "setting_said": None,
        }
        # The setting is filed under the name the plugin mounts as; a gated one mounts as its directory.
        setting = state.mounted_as if state is not None and state.state == IDLE else (name if name in SETTING_GATED else None)
        if setting is None:
            return fields
        if setting not in said:
            said[setting] = setting_said(setting, self.settings_file)
        # The page's yes is offered, and counts, only while the file is silent: the hand wins.
        key = enable_key(setting) if setting in SETTING_GATED and said[setting] == SILENT else None
        fields["setting_said"] = said[setting]
        fields["enable_key"] = key
        fields["needs_setting"] = not (said[setting] == SAID_YES or (key is not None and key in self._on))
        return fields

    def view(self) -> dict:
        with self._lock:
            rows = []
            said: dict[str, str] = {}
            for feature in self.known():
                on = self.on(feature.key)
                rows.append(
                    {
                        "key": feature.key,
                        "group": feature.group,
                        "title": feature.title,
                        "does": feature.does,
                        "cost": feature.cost,
                        "without": feature.without,
                        "on": on,
                        "applies": feature.applies,
                        "pending": feature.applies == RESTART and on != self.started_on(feature.key),
                        "lite": feature.lite,
                        "default": feature.default,
                        # A plugin's title is its directory name, which is what the states are keyed by.
                        **(self._plugin_fields(feature.title, said) if feature.group == PLUGINS else {}),
                    }
                )
            return {"features": rows, "error": self.error, "builtins": list(self._builtins)}

    def save(self, body: object) -> dict:
        """`{"set": {key: bool}}` → the new view. `ValueError` for a body this bridge does not take,
        `OSError` when the disk refused: Settings may say Saved only after the write landed."""
        data: dict = typed(body, dict, {})
        changes = data.get("set")
        # `set` and nothing beside it: a body that carries more is asking for something this
        # route does not do, and is refused whole instead of being half obeyed.
        if not isinstance(changes, dict) or not changes or set(data) != {"set"}:
            raise ValueError('Send {"set": {"<feature key>": true or false}} and nothing else')
        with self._lock:
            known = {feature.key for feature in self.known()}
            enables = self.enable_keys()
            before = self.on_keys()
            off, on = set(self._off), set(self._on)
            # The settings file as it is on disk now, read once per gated plugin this write touches.
            spoken = {
                name: setting_said(name, self.settings_file) != SILENT
                for name in SETTING_GATED
                if enable_key(name) in on or enable_key(name) in changes
            }
            for key, value in changes.items():
                if key not in known and key not in enables:
                    raise ValueError(f"Unknown feature: {key!r}")
                if not isinstance(value, bool):
                    raise ValueError(f"{key} must be true or false")
                if key in enables:
                    name = key.removeprefix(ENABLE_PREFIX)
                    # The row offers this key only while the file is silent, and the write is held
                    # to what the row offers (module docstring § The hand wins). A no is always
                    # taken: it only removes.
                    if value and spoken[name]:
                        raise ValueError(f"settings.json already says plugins.{name}.enabled, and that file wins: edit it there")
                    # A yes is listed, a no is not: there is no default to differ from.
                    off.discard(key)
                    (on.add if value else on.discard)(key)
                    continue
                # Each list holds only what differs from that part's default. The other list drops
                # the key: an answer left there from when the part's default was the other way round
                # (a plugin that was an extra and is now named by the source, or the reverse) would
                # come back the day the default flips again.
                listed, other, differs = (on, off, value) if self.starts_off(key) else (off, on, not value)
                other.discard(key)
                if differs:
                    listed.add(key)
                else:
                    listed.discard(key)
            # Switching a gated plugin off takes its yes back, whatever else the write said: a yes
            # left behind would run the plugin the day it is mounted some other way.
            for key, value in changes.items():
                if value is False and key.startswith(PLUGIN_PREFIX):
                    on.discard(enable_key(key.removeprefix(PLUGIN_PREFIX)))
            # A yes stored while the file was silent goes once the file has spoken (module docstring
            # § The hand wins).
            for name, has_spoken in spoken.items():
                if has_spoken:
                    on.discard(enable_key(name))
            # The cap `parse_stored` reads by: a list saved past it would be a file this bridge refuses.
            if len(off) > MAX_OFF:
                raise ValueError(f"At most {MAX_OFF} switches can be off")
            if len(on) > MAX_OFF:
                raise ValueError(f"At most {MAX_OFF} switches that start off can be on")
            self._write(off, on)
            self._off, self._on = frozenset(off), frozenset(on)
            # A save replaces the file, so whatever made it unreadable is gone.
            self.error = None
            after = self.on_keys()
            if after != before:
                self.log(f"  features: on → {', '.join(after) or 'nothing'}  (said on the Settings page)")
            return self.view()

    def _write(self, off: set[str], on: set[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        name = None
        try:
            fd, name = tempfile.mkstemp(dir=self.path.parent, prefix="features-", suffix=".tmp")
            with os.fdopen(fd, "w") as handle:
                json.dump({**self._rest, "version": VERSION, "off": sorted(off), **({"on": sorted(on)} if on else {})}, handle)
                handle.write("\n")
            os.replace(name, self.path)
        finally:
            if name is not None:
                Path(name).unlink(missing_ok=True)


def mountable(
    dirs: list[Path],
    switches: FeatureSwitches,
    *,
    env: Mapping[str, str] | None = None,
    checkout: Path | None = None,
) -> tuple[list[Path], list[str]]:
    """`(the plugin dirs to mount, the names switched off)`. Offers every dir its switch first.

    `dirs` is what the source named. The dirs to mount are those of them that are on, in the
    source's order, then the checkout extras the operator switched on (module docstring). The
    names switched off are the source's alone: an extra that is still off was never switched.
    Records the plan on `switches`, for the rows' load state. `env` and `checkout` are for tests:
    the process's own environment, and the checkout this package runs from. Whether the list is
    exact is asked of the `plugins.json` beside the switches file."""
    extras = checkout_extras(dirs, os.environ if env is None else env, switches.plugins_file, checkout)
    switches.offer_plugins((path.name for path in dirs), (path.name for path in extras))
    offered = {feature.key for feature in switches.known()}
    skipped = [path for path in dirs if plugin_key(path.name) in offered and not switches.on(plugin_key(path.name))]
    # An extra is on only by a key this call just offered: `on` of anything else reads the other list.
    added = [path for path in extras if plugin_key(path.name) in offered and switches.on(plugin_key(path.name))]
    mounting = [*(path for path in dirs if path not in skipped), *added]
    switches.mount_plan = MountPlan(tuple(dirs), tuple(extras), tuple(mounting))
    # What mounts or runs on a page's word is said, like what a page switched off (module docstring
    # § What a page added). The caller echoes the names switched off.
    if added:
        switches.log(f"  plugins on:        {', '.join(path.name for path in added)}  (switched on on the Settings page)")
    names = {path.name for path in mounting}
    told = sorted(
        name for name in page_enabled(switches.path) if name in names and setting_said(name, switches.settings_file) == SILENT
    )
    if told:
        switches.log(f"  plugins enabled:   {', '.join(told)}  (told to run on the Settings page; settings.json says nothing)")
    return mounting, [path.name for path in skipped]
