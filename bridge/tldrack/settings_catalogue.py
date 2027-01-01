"""Every setting an agent may read and ask to change, one entry each, in its owner's words.

THE CATALOGUE OWNS NO SETTING. An entry (`Setting`) points at the module that does: its value and its default are read from
there when the list is asked for, its words are that module's, and `apply` is the save that the page's own press runs. So a
change made here has every side effect of the press, and an old route, file or key works as before. Nothing in this file writes
anything. `apply` is called by one caller, the operator's decision (`settings_requests.py` `SettingsDesk.decide`).

WHERE ENTRIES COME FROM.
- The bridge's own: the functions below, one per owner. `main.py` joins them (`setting_entries`).
- A plugin's: it hands a reader to its context (`offer_settings`, plugin_context.py), so no plugin's setting is named in the
  bridge. The reader answers a list of dicts, read again for each list. Every key is prefixed with the plugin's name here. An
  entry that does not hold up is left out, and said once in the log: a plugin must never cost the operator the list.
- A browser's: what THAT browser draws lives in its own storage (`ui/src/config/rack-prefs.ts` and its neighbours), which no
  bridge can read. The operator's page reports it, behind the decision secret, in memory only (`BrowserReports`).

WHAT IS NOT HERE. A lead's merge mode and worker limit are a run's, not settings. A secret has no entry, and an entry that
needs one says only that it is configured or not: never the ntfy topic, a token, or an account's address.

MARKS (`MARKS`) are what a change may do beyond this rack: `spends` the operator's plan or money, `sends` text off this
machine, `acts` with no click. Each owner says which are true of its part. `marks_for` says which are true of ONE change: a
switch turned off has none, and so has a profile that is paused or a wait made longer (`ordinary`).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from difflib import get_close_matches
from pathlib import Path
from threading import Lock
from time import time
from typing import TYPE_CHECKING, Any

from tldrack import (
    auto_reviews,
    launch_directories,
    next_step,
    notify,
    profile_availability,
    profile_launch_settings,
    rack_metrics,
)
from tldrack.review_wire import REVIEW_AUTO_LIMIT_DEFAULT, REVIEW_AUTO_LIMIT_MAX, REVIEW_AUTO_LIMIT_MIN
from tldrack.features import (
    ACTS,
    NOW,
    PLUGIN_MARKS,
    PLUGIN_NOTES,
    PLUGINS,
    RESTART,
    SAID_YES,
    SENDS,
    SPENDS,
    UNREADABLE,
    FeatureSwitches,
    enable_key,
)

if TYPE_CHECKING:
    from tldrack.auto_reviews import AutoReviews
    from tldrack.launch_directories import LaunchDirectories
    from tldrack.next_step import NextSteps
    from tldrack.notify import NotifyDaemon
    from tldrack.profiles import ProfileRegistry
    from tldrack.rack_metrics import RackMetrics

#: Owned with the wire by `schemas/src/settings.ts` — see the note there; tests/twins.test.ts pins them.
SETTING_KINDS = ("switch", "choice", "number", "text")
SETTING_SCOPES = ("bridge", "browser")
SETTING_MARKS = ("spends", "sends", "acts")
#: The Settings page's tabs (`ui/src/settings/settings-tabs.ts`), and the rack's own Votes panel.
SETTING_TABS = (
    "directories",
    "profiles",
    "models",
    "layout",
    "appearance",
    "terminal-fx",
    "setup",
    "features",
    "plugins",
    "votes",
)
BROWSER_TABS = ("layout", "appearance", "terminal-fx", "features")
SETTING_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,95}")
SETTING_TEXT_MAX = 1200
SETTING_TITLE_MAX = 120
SETTING_VALUE_MAX = 200
SETTING_CHOICES_MAX = 128
#: A browser's report: how many settings it holds, how many browsers are kept, and for how long after the last one.
REPORT_SETTINGS_MAX = 80
REPORT_BROWSERS_MAX = 8
REPORT_SECONDS = 86400
CLIENT_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
DEVICE_MAX = 40
BROWSER_PREFIX = "browser."

ON_WORDS = frozenset({"on", "true", "yes"})
OFF_WORDS = frozenset({"off", "false", "no"})
#: How a choice with no value of its own is written in a command and shown in a list: the owner's default stands.
DEFAULT_WORD = "default"

Value = bool | int | str | None
#: `(the value, the headers of the operator's request)`: a plugin checks the press itself, as its own route does.
Apply = Callable[[Any, Mapping[str, str]], None]


class SettingRefused(ValueError):
    """A value or an entry that cannot stand, or a save its owner refused. The sentence is for the reader."""


def _read_only(_value: Any, _headers: Mapping[str, str]) -> None:
    raise SettingRefused("this one is read-only")


def plain_line(text: str, limit: int) -> str:
    """`text` as one plain line of at most `limit` characters: line breaks are spaces, and no character that is not drawn
    (a control, an escape, a mark that turns the text's direction) is left."""
    spaced = "".join(" " if char.isspace() else char for char in text)
    flat = " ".join("".join(char for char in spaced if unicodedata.category(char)[0] != "C").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


@dataclass(frozen=True)
class Choice:
    value: str | None
    label: str
    note: str | None = None


@dataclass(frozen=True)
class Setting:
    key: str
    title: str
    tab: str
    kind: str
    value: Value
    default: Value
    does: str
    cost: str | None = None
    applies: str = NOW
    #: Saved, and waiting for the bridge's next start.
    pending: bool = False
    marks: tuple[str, ...] = ()
    choices: tuple[Choice, ...] = ()
    minimum: int | None = None
    maximum: int | None = None
    #: Why nobody can ask for a change of it here.
    read_only: str | None = None
    scope: str = "bridge"
    #: A browser's setting: which browser said it.
    client: str | None = None
    apply: Apply = field(default=_read_only, repr=False, compare=False)
    #: Whether one change, `(value now, value asked)`, has none of `marks`: by default, a switch turned off.
    ordinary: Callable[[Any, Any], bool] = field(default=lambda _now, asked: asked is False, repr=False, compare=False)

    def marks_for(self, asked: Value) -> tuple[str, ...]:
        return () if self.ordinary(self.value, asked) else self.marks

    def parse(self, raw: object) -> Value:
        """The value `raw` asks for: a JSON value, or the text a command carried. Raises `SettingRefused` with what may stand."""
        text = raw.strip() if isinstance(raw, str) else raw
        if self.read_only is not None or self.kind == "text":
            raise SettingRefused(f"{self.key} is read-only here: {self.read_only or 'it is shown and not set'}")
        if self.kind == "switch":
            if isinstance(text, bool):
                return text
            word = text.lower() if isinstance(text, str) else None
            if word in ON_WORDS or word in OFF_WORDS:
                return word in ON_WORDS
        elif self.kind == "number":
            number = int(text) if isinstance(text, str) and re.fullmatch(r"[0-9]{1,9}", text) else text
            if type(number) is int and (self.minimum or 0) <= number <= (self.maximum or 0):
                return number
        else:
            offered = [choice.value for choice in self.choices]
            if text in offered:
                return text
            if text == DEFAULT_WORD and None in offered:
                return None
        raise SettingRefused(f"{self.key} takes {self.allowed()}")

    def allowed(self) -> str:
        if self.kind == "switch":
            return "on or off"
        if self.kind == "number":
            return f"a whole number from {self.minimum} to {self.maximum}"
        return "one of: " + ", ".join(shown(choice.value) for choice in self.choices)

    def wire(self) -> dict[str, Any]:
        """`setting_schema`."""
        return {
            "key": self.key,
            "title": self.title,
            "tab": self.tab,
            "scope": self.scope,
            "kind": self.kind,
            "value": self.value,
            "default": self.default,
            "differs": self.value != self.default,
            "applies": self.applies,
            "pending": self.pending,
            "does": self.does,
            "cost": self.cost,
            "marks": list(self.marks),
            "read_only": self.read_only,
            **({"choices": [vars(choice) for choice in self.choices]} if self.kind == "choice" else {}),
            **({"min": self.minimum, "max": self.maximum} if self.kind == "number" else {}),
            **({"client": self.client} if self.client is not None else {}),
        }


def shown(value: Value) -> str:
    """A value as a list, a log line and a command write it."""
    if isinstance(value, bool):
        return "on" if value else "off"
    return DEFAULT_WORD if value is None else str(value)


# ── the bridge's own ───────────────────────────────────────────────────────────


def feature_settings(switches: FeatureSwitches, save: Callable[[dict], object]) -> list[Setting]:
    """Every row of `GET /features`, and each gated plugin's second yes. `save`: what `POST /features` runs."""

    def saves(key: str) -> Apply:
        return lambda value, _headers: _run(save, {"set": {key: value}})

    marks = {feature.key: feature.marks for feature in switches.known()}
    found: list[Setting] = []
    for row in switches.view()["features"]:
        plugin = row["group"] == PLUGINS
        found.append(
            Setting(
                key=row["key"],
                title=row["title"],
                tab="plugins" if plugin else "features",
                kind="switch",
                value=row["on"],
                default=row["default"],
                does=f"{row['does']} Off: {row['without']}",
                cost=row["cost"],
                applies=row["applies"],
                pending=row["pending"],
                marks=marks[row["key"]],
                apply=saves(row["key"]),
            )
        )
        if plugin and enable_key(row["title"]) in switches.enable_keys():
            found.append(_second_yes(switches, row, saves))
    return found


def _second_yes(switches: FeatureSwitches, row: Mapping[str, Any], saves: Callable[[str], Apply]) -> Setting:
    name = row["title"]
    now, started = switches.told_to_run(name)
    by_hand = row["enable_key"] is None
    does, cost, _without = PLUGIN_NOTES[name]
    why = f"settings.json already says plugins.{name}.enabled, and that file wins"
    if row["setting_said"] == UNREADABLE:
        why = "settings.json does not read"
    return Setting(
        key=enable_key(name),
        title=f"{name}: told to run",
        tab="plugins",
        kind="switch",
        value=row["setting_said"] == SAID_YES if by_hand else now,
        default=False,
        does=f"The second yes this plugin needs before it does anything: loaded without it, it stays idle. {does}",
        cost=cost,
        applies=RESTART,
        pending=not by_hand and now != started,
        marks=PLUGIN_MARKS.get(name, ()),
        read_only=why if by_hand else None,
        apply=saves(enable_key(name)),
    )


def next_step_setting(steps: NextSteps, save: Callable[[str], object]) -> Setting:
    return Setting(
        key="next_step",
        title=next_step.SETTING_TITLE,
        tab="features",
        kind="choice",
        value=steps.mode,
        default=next_step.DEFAULT_MODE,
        does=next_step.SETTING_DOES,
        cost=next_step.SETTING_COST,
        choices=tuple(Choice(mode, mode, next_step.MODE_NOTES[mode]) for mode in next_step.MODES),
        apply=lambda value, _headers: _run(save, value),
    )


def auto_review_limit_settings(auto: AutoReviews) -> list[Setting]:
    setting = Setting(
        key=auto_reviews.SETTING_KEY,
        title=auto_reviews.SETTING_TITLE,
        tab="features",
        kind="number",
        value=auto.store.limit(),
        default=REVIEW_AUTO_LIMIT_DEFAULT,
        minimum=REVIEW_AUTO_LIMIT_MIN,
        maximum=REVIEW_AUTO_LIMIT_MAX,
        does=auto_reviews.SETTING_DOES,
        cost=auto_reviews.SETTING_COST,
        marks=(SPENDS, SENDS),
        ordinary=lambda now, asked: asked <= now,  # fewer of them
        apply=lambda value, _headers: _run(auto.set_limit, value),
    )
    return [setting]


def notify_setting(daemon: NotifyDaemon, save: Callable[[bool], object]) -> Setting:
    state = daemon.state()
    return Setting(
        key="phone_pushes",
        title=notify.SETTING_TITLE,
        tab="features",
        kind="switch",
        value=state["enabled"],
        default=notify.ENABLED_DEFAULT if state["configured"] else False,
        does=notify.SETTING_DOES,
        cost=notify.SETTING_COST,
        marks=(SENDS, ACTS),
        read_only=None if state["configured"] else notify.NO_TOPIC,
        apply=lambda value, _headers: _run(save, value),
    )


def rack_metrics_setting(metrics: RackMetrics, save: Callable[[bool], object]) -> Setting:
    return Setting(
        key="rack_metrics",
        title=rack_metrics.SETTING_TITLE,
        tab="features",
        kind="switch",
        value=metrics.enabled(),
        default=rack_metrics.ENABLED_DEFAULT,
        does=rack_metrics.SETTING_DOES,
        cost=rack_metrics.SETTING_COST,
        apply=lambda value, _headers: _run(save, value),
    )


def profile_settings(
    registry: ProfileRegistry, save_launch: Callable[[dict], object], save_availability: Callable[[dict], object]
) -> list[Setting]:
    """Display order, pauses and the model and effort of new sessions."""
    availability = registry.availability.view()
    paused = availability["paused"]
    found = [
        Setting(
            key=f"profile.{profile.id}.paused",
            title=f"{profile.label}: {profile_availability.SETTING_TITLE}",
            tab="profiles",
            kind="switch",
            value=profile.id in paused,
            default=False,
            does=profile_availability.SETTING_DOES,
            cost=profile_availability.SETTING_COST,
            marks=(SPENDS,),
            apply=_saves_availability(save_availability, profile.id, "paused"),
            ordinary=lambda _now, asked: asked is True,  # resuming is what spends
        )
        for profile in map(registry.get, registry.ids())
        if profile is not None and profile.id in registry.availability.ids
    ]
    order = availability["order"]
    for position, profile_id in enumerate(order, 1):
        profile = registry.get(profile_id)
        if profile is None:
            continue
        found.append(
            Setting(
                key=f"profile.{profile_id}.position",
                title=f"{profile.label}: display position",
                tab="profiles",
                kind="number",
                value=position,
                default=registry.availability.default_order.index(profile_id) + 1,
                minimum=1,
                maximum=len(order),
                does=profile_availability.POSITION_DOES,
                apply=_saves_availability(save_availability, profile_id, "position"),
            )
        )
    launch = registry.launch_settings.view()
    for row in launch["profiles"]:
        choices = {"model": [model["id"] for model in row["models"]], "reasoning_effort": row["efforts"]}
        defaults = {"model": row["default_model"], "reasoning_effort": row["default_effort"]}
        for name, (word, does) in profile_launch_settings.SETTING_WORDS.items():
            # A custom model id is valid and listed nowhere: the one in use is a choice too, so asking for another can go back.
            listed = list(dict.fromkeys([*choices[name], *([row[name]] if row[name] else [])]))
            own = defaults[name]
            found.append(
                Setting(
                    key=f"profile.{row['id']}.{word}",
                    title=f"{row['label']}: {word} of new sessions",
                    tab="models",
                    kind="choice",
                    value=row[name],
                    default=None,
                    does=does,
                    cost=profile_launch_settings.SETTING_COST,
                    marks=(SPENDS,),
                    choices=(
                        Choice(None, DEFAULT_WORD, f"The profile's own: {own}" if own else "What the profile and its CLI say"),
                        *(Choice(value, value) for value in listed),
                    ),
                    read_only=launch["error"],
                    apply=_saves_launch(registry, save_launch, row["id"], name),
                )
            )
    return found


def _saves_availability(save: Callable[[dict], object], profile: str, name: str) -> Apply:
    return lambda value, _headers: _run(save, {"profile": profile, name: value})


def _saves_launch(registry: ProfileRegistry, save: Callable[[dict], object], profile: str, name: str) -> Apply:
    def apply(value: Any, _headers: Mapping[str, str]) -> None:
        # Its save takes the pair, so the other half is read now: a request may hold both.
        row = next((row for row in registry.launch_settings.view()["profiles"] if row["id"] == profile), None)
        if row is None:
            raise SettingRefused("that profile is gone")
        pair = {"model": row["model"], "reasoning_effort": row["reasoning_effort"], name: value}
        _run(save, {"profile": profile, **pair})

    return apply


def launch_folder_settings(directories: LaunchDirectories) -> list[Setting]:
    view, home = directories.view(), str(Path.home())
    found = []
    for number, row in enumerate(view["directories"], 1):
        path = row["path"]
        value = plain_line(f"~{path[len(home) :]}" if path == home or path.startswith(f"{home}/") else path, SETTING_VALUE_MAX)
        first = " New sessions start here unless told otherwise." if path == view["default_path"] else ""
        label = plain_line(row["label"], DEVICE_MAX)
        found.append(
            Setting(
                key=f"launch_folder.{number}",
                title=f"Launch folder: {label}",
                tab="directories",
                kind="text",
                value=value,
                default=value,
                does=launch_directories.SETTING_DOES + first,
                read_only=launch_directories.SETTING_READ_ONLY,
            )
        )
    return found


def _run(save: Callable[[Any], object], body: Any) -> None:
    """One owner's save, its refusals as `SettingRefused`."""
    try:
        save(body)
    except SettingRefused:
        raise
    except ValueError as exc:
        raise SettingRefused(str(exc)) from exc
    except OSError as exc:
        raise SettingRefused("it could not be saved to disk") from exc


# ── entries that arrive as data: a plugin's, a browser's ───────────────────────

_REQUIRED = frozenset({"key", "title", "tab", "kind", "value", "default", "does"})
_OPTIONAL = frozenset({"cost", "applies", "marks", "choices", "min", "max", "read_only"})


def _text(raw: Mapping[str, Any], name: str, limit: int) -> str:
    value = raw.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > limit or plain_line(value, limit) != value:
        raise SettingRefused(f"{name} must be one plain line of at most {limit} characters")
    return value


def _choices(raw: object) -> tuple[Choice, ...]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= SETTING_CHOICES_MAX:
        raise SettingRefused(f"choices must be a list of 1 to {SETTING_CHOICES_MAX}")
    found = []
    for row in raw:
        if not isinstance(row, dict) or not {"value", "label"} <= set(row) <= {"value", "label", "note"}:
            raise SettingRefused("a choice has a value, a label and perhaps a note")
        value = None if row["value"] is None else _text(row, "value", SETTING_VALUE_MAX)
        note = None if row.get("note") is None else _text(row, "note", SETTING_TEXT_MAX)
        found.append(Choice(value, _text(row, "label", SETTING_TITLE_MAX), note))
    return tuple(found)


def entry(raw: object, *, prefix: str, tabs: Iterable[str], scope: str = "bridge", **more: Any) -> Setting:
    """One entry that came as data, checked whole. Raises `SettingRefused`."""
    if not isinstance(raw, dict) or not _REQUIRED <= set(raw) <= _REQUIRED | _OPTIONAL:
        raise SettingRefused(f"an entry has {', '.join(sorted(_REQUIRED))}, and perhaps {', '.join(sorted(_OPTIONAL))}")
    key = prefix + _text(raw, "key", 64)
    kind, tab, marks = raw["kind"], raw["tab"], raw.get("marks", [])
    if not SETTING_KEY_RE.fullmatch(key):
        raise SettingRefused("a key is letters, digits, `.`, `_`, `:` and `-`")
    if kind not in SETTING_KINDS or tab not in tuple(tabs) or raw.get("applies", NOW) not in (NOW, RESTART):
        raise SettingRefused(f"{key}: an unknown kind, tab or moment")
    if not isinstance(marks, list) or any(mark not in SETTING_MARKS for mark in marks):
        raise SettingRefused(f"{key}: an unknown mark")
    low, high = raw.get("min"), raw.get("max")
    if kind == "number" and not (type(low) is int and type(high) is int and 0 <= low <= high):
        raise SettingRefused(f"{key}: a number needs a min and a max")
    made = Setting(
        key=key,
        title=_text(raw, "title", SETTING_TITLE_MAX),
        tab=tab,
        kind=kind,
        value=raw["value"],
        default=raw["default"],
        does=_text(raw, "does", SETTING_TEXT_MAX),
        cost=None if raw.get("cost") is None else _text(raw, "cost", SETTING_TEXT_MAX),
        applies=raw.get("applies", NOW),
        marks=tuple(marks),
        choices=_choices(raw.get("choices")) if kind == "choice" else (),
        minimum=low if kind == "number" else None,
        maximum=high if kind == "number" else None,
        read_only=None if raw.get("read_only") is None else _text(raw, "read_only", SETTING_TEXT_MAX),
        scope=scope,
        **more,
    )
    for name, value in (("value", made.value), ("default", made.default)):
        if kind == "text":
            stands = value is None or (isinstance(value, str) and plain_line(value, SETTING_VALUE_MAX) == value)
        else:
            try:
                stands = replace(made, read_only=None).parse(value) == value and type(value) is not float
            except SettingRefused:
                stands = False
        if not stands:
            raise SettingRefused(f"{key}: its {name} is not one it takes")
    return made


class SettingOffers:
    """What plugins offer (module note). One per bridge: the plugins are handed it before the handler exists."""

    def __init__(self, log: Callable[[str], None] = lambda _message: None) -> None:
        self._log = log
        self._readers: dict[str, Callable[[], list[dict]]] = {}
        self._said: set[str] = set()

    def offer(self, plugin: str, read: Callable[[], list[dict]]) -> None:
        """`read` answers the plugin's entries as they are now. Beside the keys of `entry`, each has `apply(value, headers)`,
        what its own route's press runs, and may have `ordinary(now, asked)`."""
        self._readers[plugin] = read

    def entries(self) -> list[Setting]:
        found: list[Setting] = []
        for plugin, read in self._readers.items():
            try:
                rows = list(read())
            except Exception as exc:  # a plugin must never cost the operator the list
                self._say_once(plugin, f"its settings could not be read ({type(exc).__name__})")
                continue
            for row in rows:
                try:
                    found.append(self._entry(plugin, dict(row)))
                except (SettingRefused, TypeError, ValueError) as exc:
                    self._say_once(plugin, f"a setting was left out: {exc}")
        return found

    def _entry(self, plugin: str, row: dict) -> Setting:
        apply, ordinary = row.pop("apply", None), row.pop("ordinary", None)
        more: dict[str, Any] = {"ordinary": ordinary} if callable(ordinary) else {}
        if callable(apply):
            more["apply"] = apply
        elif row.get("read_only") is None:
            raise SettingRefused("an entry needs its `apply`, or why it is read-only")
        return entry(row, prefix=f"{plugin}.", tabs=SETTING_TABS, **more)

    def _say_once(self, plugin: str, what: str) -> None:
        if plugin not in self._said:
            self._said.add(plugin)
            self._log(f"  settings: {plugin}: {what}")


@dataclass(frozen=True)
class BrowserReport:
    client: str
    device: str
    at: float
    settings: tuple[Setting, ...]


class BrowserReports:
    """What the operator's browsers said of their own settings: in memory, the newest per browser, for `REPORT_SECONDS`."""

    def __init__(self, clock: Callable[[], float] = time) -> None:
        self._clock = clock
        self._lock = Lock()
        self._reports: dict[str, BrowserReport] = {}

    def take(self, body: Mapping[str, Any]) -> BrowserReport:
        """`{client, device, settings}`, taken whole or not at all. Raises `SettingRefused`."""
        client, rows = body.get("client"), body.get("settings")
        if not isinstance(client, str) or not CLIENT_RE.fullmatch(client):
            raise SettingRefused("client is up to 64 letters, digits, `_` and `-`")
        if not isinstance(rows, list) or len(rows) > REPORT_SETTINGS_MAX:
            raise SettingRefused(f"settings is a list of at most {REPORT_SETTINGS_MAX}")
        device = _text(body, "device", DEVICE_MAX)
        made = tuple(entry(row, prefix=BROWSER_PREFIX, tabs=BROWSER_TABS, scope="browser", client=client) for row in rows)
        if len({setting.key for setting in made}) != len(made):
            raise SettingRefused("a key is there twice")
        report = BrowserReport(client, device, self._clock(), made)
        with self._lock:
            self._reports.pop(client, None)
            self._reports[client] = report
            while len(self._reports) > REPORT_BROWSERS_MAX:
                self._reports.pop(next(iter(self._reports)))
        return report

    def all(self) -> list[BrowserReport]:
        """The reports still held, the newest first."""
        with self._lock:
            oldest = self._clock() - REPORT_SECONDS
            self._reports = {client: report for client, report in self._reports.items() if report.at > oldest}
            return list(reversed(self._reports.values()))

    def entries(self) -> list[Setting]:
        """The settings of the browser that reported last: a key names one browser's value, never two."""
        newest = self.all()[:1]
        return list(newest[0].settings) if newest else []

    def of(self, client: str) -> BrowserReport | None:
        return next((report for report in self.all() if report.client == client), None)


# ── reading ────────────────────────────────────────────────────────────────────


def in_tab_order(settings: Iterable[Setting]) -> list[Setting]:
    """By tab, as the page has them; inside one, as the owners list them. The first of two entries with one key stands."""
    unique: dict[str, Setting] = {}
    for setting in settings:
        unique.setdefault(setting.key, setting)
    return sorted(unique.values(), key=lambda setting: SETTING_TABS.index(setting.tab))


def unknown_key_among(key: str, titles: Mapping[str, str]) -> str:
    """The refusal of a key that is not in `titles` (key → title), with the nearest one for a typo: by its key, its last part or
    its title."""
    names = {title.lower(): name for name, title in titles.items()}
    names.update({name.rsplit(".", 1)[-1].lower(): name for name in titles})
    names.update({name.lower(): name for name in titles})
    near = get_close_matches(key.lower(), names, n=1, cutoff=0.6)
    hint = f": did you mean {names[near[0]]}?" if near else ""
    return f"no setting is named {plain_line(key, 96)}{hint}"
