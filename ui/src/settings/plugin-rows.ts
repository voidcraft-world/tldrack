/**
 * The PLUGINS tab as data: one row per plugin, its load mark, the head's counts, and what the
 * RESTART BRIDGE press came to. `PluginsTab.vue` draws it. Pure, so every rule here runs under
 * bare `node --test`.
 *
 * A ROW IS A SWITCH OR A BUILT-IN. A switch row is a feature of the bridge's `plugins` group
 * (`features-client.ts` owns the row, `bridge/tldrack/features.py` what a switch may do). A
 * built-in row is a plugin the bridge mounts itself: it has no directory, so no switch, and its
 * key is never sent anywhere. Rows that ask for the operator come first: one that did not mount,
 * then one that needs a setting.
 *
 * THE MARK IS THE BRIDGE'S WORD, NEVER A GUESS (`load_mark`). The glyphs and hues are the page's
 * own table (`doctor-client.ts` `LEVEL_MARKS`), so a failed plugin and a failed check wear one
 * sign: `✓` loaded, `!` idle, `·` off, `✗` failed or skipped. `?` is the one mark of this tab's
 * own: the bridge did not say. What each state means: owned by `bridge/tldrack/plugin_states.py`
 * — see the note there.
 *
 * A PLUGIN'S OWN SETTING IS ASKED FOR BEFORE THE RESTART THAT WOULD FIND IT MISSING
 * (`needs_setting`). Where the bridge offers its key (`enable_key`) the page says the yes itself,
 * with ENABLE on the row (`enable_changes`). Where it offers none, the row says what the settings
 * file needs (`setting_ask`): the line to add, with COPY, or, when the file already has the line
 * with another value, which key to set. What the fields mean, why the settings file wins, and why
 * no page writes it: owned by `bridge/tldrack/features.py` — see the note there.
 *
 * THE SWITCH MOUNTS, ENABLE TELLS IT TO RUN: TWO PRESSES, NEVER ONE (`switch_changes`). The two
 * plugins that keep that yes reach other machines or spend a model call, which is why being
 * mounted was never the same as being told to run. So the switch sends its own key and nothing
 * else, and the yes is ENABLE's: a button with its own name on the row, armed, whose first press
 * puts what it costs on screen (`enable_consequence`). A switch that said both would be one
 * unarmed press with the consequence in a title a finger cannot open.
 *
 * AN ARMED BUTTON SAYS WHAT THE SECOND PRESS DOES, ON SCREEN (`armed-notes.ts` owns the rule).
 * `restart_consequence` and `enable_consequence` are those sentences; each button's title is the
 * same sentence plus how to do it by hand.
 *
 * A RESTART IS OFFERED ONLY WHEN IT WOULD CHANGE SOMETHING (`restart_stake`): a saved switch of
 * the bridge waits for the next start (any switch, since the restart is the bridge's and not the
 * plugins'), an idle plugin's setting is now said, or a plugin failed and a start is how it is
 * tried again. A plugin whose setting is still missing is not a reason: a restart would change
 * nothing for it. What the press came to is read back from the update view (`restart_notes`:
 * `update/update-status.ts` owns the view's state, `bridge/tldrack/update.py` the restart).
 */
import type { UpdateState } from '../update/update-status.ts';
import { finished_words, in_flight, only_checking, restart_pressed } from '../update/update-status.ts';
import { LEVEL_MARKS, type DoctorLevel } from './doctor-client.ts';
import type { DetailLine } from './feature-rows.ts';
import {
    RESTART_COMMAND,
    waits_for_restart,
    type Feature,
    type FeaturesView,
    type PluginLoadState,
    type SettingSaid,
} from './features-client.ts';
import { RESTART_KEEPS } from './restart-words.ts';
import type { StatusNote } from './status-notes.ts';

/** The group the bridge files a plugin's switch under. */
export const PLUGINS_GROUP = 'plugins';

export interface PluginRow {
    /** Unique on the tab. A switch row's is its feature key; a built-in's is made here and never sent. */
    id: string;
    /** The directory name of a switch row; the mounted name of a built-in. */
    name: string;
    /** The switch, or null for a built-in. */
    feature: Feature | null;
    /** Null when the bridge did not say. */
    state: PluginLoadState | null;
    error: string | null;
    mounted_as: string | null;
    /** A saved answer the running bridge has not taken yet. */
    pending: boolean;
    /** The bridge's word on the plugin's own setting: still missing, said, or (null) not a plugin that keeps one. */
    setting_missing: boolean | null;
    /** The key that says the setting from this page, as the bridge gave it; null when only settings.json can. */
    enable_key: string | null;
    /** What the settings file says of that setting now, in the bridge's word; null when it did not say. */
    setting_said: SettingSaid | null;
}

/** A row that asks for the operator: it was handed to the loader and did not mount. */
export function is_broken(row: PluginRow): boolean {
    return row.state === 'failed' || row.state === 'skipped';
}

/**
 * The row is switched on and its own setting is not: until the operator adds the line, a restart
 * mounts it idle. A bridge that predates the readout said it with the idle state alone.
 */
export function needs_setting(row: PluginRow): boolean {
    if (row.feature === null || !row.feature.on || row.state === 'loaded') return false;
    return row.setting_missing ?? row.state === 'idle';
}

/** The row needs its setting, and one press here says it: the bridge offered the key. */
export function can_enable(row: PluginRow): boolean {
    return needs_setting(row) && row.enable_key !== null;
}

/**
 * What a press on the row's switch writes: the switch's own key, on or off, and nothing else. It
 * never carries a plugin's own yes (the header owns why); switched off, the bridge takes that yes
 * back itself.
 */
export function switch_changes(row: PluginRow, on: boolean): Record<string, boolean> {
    return { [row.id]: on };
}

/** What ENABLE writes: the plugin's own yes, alone. Null for a row with no such press. */
export function enable_changes(row: PluginRow): Record<string, boolean> | null {
    return can_enable(row) && row.enable_key !== null ? { [row.enable_key]: true } : null;
}

/** The arm's key for a row's ENABLE: one per row, and never the restart's. */
export function enable_arm_key(row: PluginRow): string {
    return `enable:${row.id}`;
}

/** Mounted idle, and its setting has since been said: the next start runs it. */
export function setting_saved(row: PluginRow): boolean {
    return row.state === 'idle' && row.feature?.on === true && row.setting_missing === false;
}

/** The row's RESTART chip: a saved switch, or a saved setting, that the next start picks up. */
export function waits_on_restart(row: PluginRow): boolean {
    return row.pending || setting_saved(row);
}

/** How soon a row is drawn: one that did not mount, then one that needs a setting, then the rest. */
function rank(row: PluginRow): number {
    if (is_broken(row)) return 0;
    return needs_setting(row) ? 1 : 2;
}

/** The `plugins` switches, then the built-ins; the switches that ask for the operator first, each rank in the bridge's order. */
export function plugin_rows(view: FeaturesView): PluginRow[] {
    const switches: PluginRow[] = view.features
        .filter((feature) => feature.group === PLUGINS_GROUP)
        .map((feature) => ({
            id: feature.key,
            name: feature.title,
            feature,
            state: feature.state ?? null,
            error: feature.error ?? null,
            mounted_as: feature.mounted_as ?? null,
            pending: waits_for_restart(feature),
            setting_missing: feature.needs_setting ?? null,
            enable_key: feature.enable_key ?? null,
            setting_said: feature.setting_said ?? null,
        }));
    const builtins: PluginRow[] = view.builtins.map((name) => ({
        id: `builtin:${name}`,
        name,
        feature: null,
        state: 'loaded',
        error: null,
        mounted_as: name,
        pending: false,
        setting_missing: null,
        enable_key: null,
        setting_said: null,
    }));
    return [...[0, 1, 2].flatMap((wanted) => switches.filter((row) => rank(row) === wanted)), ...builtins];
}

export interface LoadMark {
    mark: string;
    /** The mark's hue, as a level of the page's own table (`st-mark--<level>`). */
    level: DoctorLevel;
    /** A short mono word beside the mark, for what a mark alone does not name: the error's class, a missing setting. */
    word: string;
    /** The word's hue: the mark's, except that a row which is merely off can still ask for a setting. */
    word_level: DoctorLevel;
    /** The mark as a sentence, for its title. */
    tip: string;
}

const UNSAID_MARK = '?';
const PRESS_ENABLE = 'ENABLE, on this row, says it from here';

/** What the operator does to the settings file by hand, from what the bridge says the file holds now. */
function by_hand(row: PluginRow): string {
    if (row.setting_said === 'no') return 'It is in settings.json with another value: set it to true there';
    if (row.setting_said === 'unreadable') return 'The bridge cannot read settings.json as it is on disk now: mend the file';
    return 'Add the line under this row to settings.json';
}

function mark_of(level: DoctorLevel, tip: string, word = '', word_level: DoctorLevel = level): LoadMark {
    return { mark: LEVEL_MARKS[level], level, word, word_level, tip };
}

/** One row's load state as a mark, a hue and a sentence. */
export function load_mark(row: PluginRow): LoadMark {
    if (row.feature === null)
        return mark_of('ok', `Built into the bridge: mounted at /plugin/${row.name}/, with no directory and no switch`);
    switch (row.state) {
        case 'loaded':
            return mark_of('ok', `Loaded, mounted at /plugin/${row.mounted_as ?? row.name}/`);
        case 'idle': {
            const idle = `Mounted and idle: ${setting_key(row)} in settings.json keeps it off.`;
            if (can_enable(row))
                return mark_of(
                    'warn',
                    `Mounted and idle: ${setting_key(row)} is not set. ${PRESS_ENABLE}; then restart the bridge.`,
                    'IDLE'
                );
            if (needs_setting(row)) return mark_of('warn', `${idle} ${by_hand(row)}, then restart the bridge.`, 'NEEDS SETTING');
            if (setting_saved(row))
                return mark_of('warn', `Mounted and idle. ${setting_key(row)} is now set: a restart of the bridge starts it.`, 'IDLE');
            return mark_of('warn', idle, 'IDLE');
        }
        case 'off': {
            const off = 'Off: not mounted at this start';
            if (!needs_setting(row)) return mark_of('off', off);
            const also = `${off}. It also keeps a setting of its own, ${setting_key(row)}`;
            // The button beside the mark is the ask: no second word for it.
            if (can_enable(row)) return mark_of('off', `${also}: ${PRESS_ENABLE} before the restart, or it mounts and does nothing.`);
            return mark_of('off', `${also}: ${by_hand(row)} before the restart, or it mounts and does nothing.`, 'NEEDS SETTING', 'warn');
        }
        case 'failed': {
            const why = row.error ? `Failed to load: ${row.error}.` : 'Failed to load.';
            return mark_of('fail', `${why} The full line is in the bridge’s log.`, row.error ?? 'FAILED');
        }
        case 'skipped': {
            const taken = row.error ? `the name “${row.error}”` : 'its name';
            return mark_of('fail', `Not mounted: another plugin already took ${taken}, and one name mounts once.`, 'NAME TAKEN');
        }
        default:
            return {
                mark: UNSAID_MARK,
                level: 'off',
                word: '',
                word_level: 'off',
                tip: 'This bridge did not say whether the plugin loaded.',
            };
    }
}

/** The name of a plugin's own setting, as its README and its log line spell it: `plugins.<mounted name>.enabled`. */
export function setting_key(row: PluginRow): string {
    return `plugins.${row.mounted_as ?? row.name}.enabled`;
}

/** The setting as a JSON object to add to `settings.json` (merged into the `plugins` object when the file has one). */
function setting_json(row: PluginRow): string {
    return JSON.stringify({ plugins: { [row.mounted_as ?? row.name]: { enabled: true } } });
}

/** Where the plugin's entry goes in a file that already has others, and whose file it is: said in a title and in the row's own sentences. */
const INTO_THE_FILE =
    'If the file already has a "plugins" object, the plugin’s entry goes inside it. That file is the operator’s own: no page writes it.';

/** The sentence around the line to add, for its title. */
export const SETTING_LINE_TIP = `Add this to settings.json in the bridge’s config directory. ${INTO_THE_FILE} Then RESTART BRIDGE.`;

/** What a row shows under itself when it needs a setting only the file can say. */
export interface SettingAsk {
    /** The short words under the row: what to do to the file. */
    label: string;
    /** The same as a sentence, for the label's title. */
    tip: string;
    /** The line to copy into the file, or null when the file already holds the key (a second copy would be a repeated key) or cannot be read. */
    line: string | null;
}

/**
 * What a row asks of the settings file, worded from what the file holds now. Null for a row that
 * asks for nothing, one with ENABLE included: there the bridge offered this page the key.
 *
 *   silent, or not said   ADD TO settings.json, with the line and its COPY
 *   no                    the key is there with another value: SET <key> TO true, and no line
 *   unreadable            the bridge cannot read the file: nothing to add until it is mended
 */
export function setting_ask(row: PluginRow): SettingAsk | null {
    if (!needs_setting(row) || can_enable(row)) return null;
    const key = setting_key(row);
    if (row.setting_said === 'no') {
        return {
            label: `SET ${key} TO true IN settings.json`,
            tip: `settings.json already has ${key}, with a value that is not true. Set it to true there, then RESTART BRIDGE. ${INTO_THE_FILE}`,
            line: null,
        };
    }
    if (row.setting_said === 'unreadable') {
        return {
            label: 'settings.json UNREADABLE',
            tip: `The bridge cannot read settings.json as it is on disk now, so it cannot tell whether ${key} is set. In a terminal, tldrack doctor names what is wrong with the file.`,
            line: null,
        };
    }
    return { label: 'ADD TO settings.json', tip: SETTING_LINE_TIP, line: setting_json(row) };
}

/** The line a row shows with its COPY, or null (`setting_ask` owns when). */
export function setting_line(row: PluginRow): string | null {
    return setting_ask(row)?.line ?? null;
}

/** What ENABLE does, as the sentence its armed step puts on screen: what the press says, when it lands, what running costs. */
export function enable_consequence(row: PluginRow): string {
    const cost = row.feature?.cost ? ` Running costs: ${row.feature.cost}` : '';
    return `Tell ${row.name} to run: says ${setting_key(row)} from here, with the same write as its switch. It starts at the bridge’s next start.${cost}`;
}

/** ENABLE's title: the consequence, the two presses, and the same thing by hand. */
export function enable_tip(row: PluginRow): string {
    return `${enable_consequence(row)} Press twice. Or by hand: add ${setting_json(row)} to settings.json, which wins if it says otherwise.`;
}

/** What the row is doing now, as one sentence: the load mark's, then the saved answer that waits. */
export function now_line(row: PluginRow): string {
    const loaded = load_mark(row).tip;
    const said = /[.!?]$/.test(loaded) ? loaded : `${loaded}.`;
    if (!row.pending || !row.feature) return said;
    return `${said} Saved ${row.feature.on ? 'on' : 'off'}: it applies at the bridge’s next start.`;
}

/** A row's sentences, for its title and the detail a press on its name opens: what it does, what it costs, what is lost, and now. */
export function plugin_lines(row: PluginRow): DetailLine[] {
    if (!row.feature) {
        return [
            { label: '', text: 'A plugin the bridge mounts itself.' },
            { label: 'Now', text: now_line(row) },
        ];
    }
    const lines: DetailLine[] = [
        { label: '', text: row.feature.does },
        { label: 'Costs', text: row.feature.cost },
        { label: 'Without it', text: row.feature.without },
    ];
    // Said on a row that is still off too, so the second gate is known before the switch is pressed.
    if (row.setting_missing === true && row.state !== 'loaded') {
        lines.push(
            row.enable_key !== null
                ? {
                      label: 'Also',
                      text: `It keeps a yes of its own, \`${setting_key(row)}\`: mounted is not yet told to run. Once the switch is on, ENABLE on this row says it, pressed twice, and no file is edited. settings.json wins if it says otherwise.`,
                  }
                : {
                      label: 'Also needs',
                      text: `\`${setting_key(row)}\` set to true in settings.json, by hand. Switched on without it, the plugin mounts and does nothing. ${INTO_THE_FILE}`,
                  }
        );
    }
    lines.push({ label: 'Now', text: now_line(row) });
    return lines.filter((line) => line.text !== '');
}

export interface PluginTally {
    /** Mounted and running, built-ins included. */
    loaded: number;
    /** Mounted, and kept off by the plugin's own setting. */
    idle: number;
    off: number;
    /** Handed to the loader and not mounted: failed, or skipped for a taken name. */
    failed: number;
    /** The bridge did not say. */
    unknown: number;
}

export function plugin_tally(rows: readonly PluginRow[]): PluginTally {
    const count = (matches: (row: PluginRow) => boolean): number => rows.filter(matches).length;
    return {
        loaded: count((row) => row.state === 'loaded'),
        idle: count((row) => row.state === 'idle'),
        off: count((row) => row.state === 'off'),
        failed: count(is_broken),
        unknown: count((row) => row.state === null),
    };
}

/** What a restart of the bridge would change right now (the header owns the rule). */
export interface RestartStake {
    /** Saved answers the next start picks up: every switch of the bridge that waits, and each idle plugin whose setting is now said. */
    waiting: number;
    /** Plugins that did not mount, and are tried again at a start. */
    failed: number;
}

export function restart_stake(view: FeaturesView | null, rows: readonly PluginRow[]): RestartStake {
    const switches = view ? view.features.filter(waits_for_restart).length : 0;
    // A row that is pending is one of `switches` already.
    const settings = rows.filter((row) => !row.pending && setting_saved(row)).length;
    return { waiting: switches + settings, failed: rows.filter(is_broken).length };
}

export function restart_offered(stake: RestartStake): boolean {
    return stake.waiting > 0 || stake.failed > 0;
}

/** The head's chip beside the button: what a restart is for, in a few words. Null when none is offered. */
export function restart_reason(stake: RestartStake): { text: string; tip: string } | null {
    if (stake.waiting > 0) {
        const one = stake.waiting === 1;
        return {
            text: `${stake.waiting} ${one ? 'WAITS' : 'WAIT'} FOR A RESTART`,
            tip: `${stake.waiting} saved ${one ? 'change waits' : 'changes wait'} for the bridge’s next start.`,
        };
    }
    if (stake.failed > 0) return { text: 'RETRY AT A RESTART', tip: 'A plugin that failed is tried again when the bridge starts.' };
    return null;
}

/**
 * A switch row with no load state: the bridge predates the readout (and then predates RESTART
 * BRIDGE too), or could not tie its loader's list to its directories. Either way the fix is one
 * restart by hand, and the tab shows the command instead of a button the bridge may not have.
 */
export function load_unsaid(rows: readonly PluginRow[]): boolean {
    return rows.some((row) => row.feature !== null && row.state === null);
}

// ── the restart, read back from the update view ──────────────────────────────

/**
 * Does this sentence of the bridge's say the restart is the operator's to run in a terminal? Both
 * of its by-hand sentences (`bridge/tldrack/update.py`: `RESTART_NOT_IN_PLACE`, `RESTART_BY_HAND`)
 * name the command, and no other `waiting` does, so the command's own first word pair is the test.
 */
export function says_by_hand(waiting: string | null): boolean {
    return waiting !== null && waiting.includes('tldrack kill');
}

/**
 * How the tab offers the restart.
 *
 *   button   the bridge can be asked: RESTART BRIDGE, pressed twice
 *   command  it cannot, or it said no: the line to run, with its COPY (`RestartCommand.vue`)
 *   none     nothing is known yet (the update view has not been read)
 *
 * `refused` is the bridge's answer to this tab's own press when that answer was a no: a bridge that
 * predates the action (400), or one that did not let this page ask. `unsaid` is `load_unsaid`.
 */
export type RestartDoor = 'button' | 'command' | 'none';

export function restart_door(state: UpdateState, refused: string | null, unsaid = false): RestartDoor {
    if (unsaid || refused !== null || state.unsupported !== null) return 'command';
    if (!state.view) return state.read_error ? 'command' : 'none';
    return says_by_hand(state.view.waiting) ? 'command' : 'button';
}

/** The page's own sentence for a bridge that has no `restart` action: its 400 names two other actions, which tells the operator nothing. */
export const PREDATES_RESTART =
    'This bridge predates RESTART BRIDGE. Run the command once in a terminal, and the button works from then on.';

/** A refused press as the sentence the tab shows: the bridge's own, except for a bridge that does not know the action. */
export function refusal_words(status: number | null, error: string): string {
    return status === 400 ? PREDATES_RESTART : error;
}

/** The button's word. In flight it says which run is going: this restart, a check, or an update that ends in its own restart. */
export function restart_label(state: UpdateState, armed: boolean): string {
    if (restart_pressed(state)) return 'RESTARTING…';
    if (only_checking(state)) return 'CHECKING…';
    if (in_flight(state)) return 'UPDATE RUNNING…';
    return armed ? 'RESTART BRIDGE?' : 'RESTART BRIDGE';
}

/** What the restart is for on PLUGINS. Another card that offers the same press says its own reason. */
export const SO_SWITCHES_APPLY = 'so the saved switches apply';

/** What RESTART BRIDGE does, as the sentence its armed step puts on screen: what it is for, what is checked first, what it keeps. */
export function restart_consequence(so_that: string = SO_SWITCHES_APPLY): string {
    return `Restarts the bridge in place, ${so_that}. The code on disk is checked first, and a busy plugin holds the restart. ${RESTART_KEEPS}`;
}

/** The button's title: what a press does, what it keeps, and the same thing as a command for a terminal. */
export function restart_tip(flying: boolean, armed: boolean, so_that: string = SO_SWITCHES_APPLY): string {
    if (flying) return 'A run is going. The bridge may stop answering while it restarts: that is part of the run.';
    const in_terminal = `Or in a terminal: ${RESTART_COMMAND}`;
    if (armed) return `Press again to restart the bridge now. ${RESTART_KEEPS} ${in_terminal}`;
    return `${restart_consequence(so_that)} Press twice. ${in_terminal}`;
}

const SAID_NOTHING = 'The bridge did not restart, and did not say why. Press RESTART BRIDGE again.';

/**
 * One line per thing the restart came to, worst first. Nothing at all while the tab has no stake in
 * a restart: none is `offered`, and none was pressed here.
 *
 *   NOT RESTARTED  this tab's press was refused; or the view's `error` is a pressed restart's
 *                  (`last_run`), whoever pressed it and whenever this page was loaded. An update's
 *                  failure (a pull, a build) is in the same field and is SETUP's to say.
 *   NOT BACK       the bridge went quiet and stayed quiet.
 *   RESTART HELD   the view's `waiting`, whoever asked: a restart that is held is held for the rows
 *                  here too. A by-hand sentence is not a hold: the command well says it instead.
 *   NOT RESTARTED  a press this page followed to its end that neither restarted nor said why.
 *   RESTARTED      it happened.
 */
export function restart_notes(state: UpdateState, refused: string | null, offered: boolean): StatusNote[] {
    const notes: StatusNote[] = [];
    const view = state.view;
    const pressed_here = state.finished?.action === 'restart';
    if (!offered && !pressed_here && refused === null) return notes;
    if (refused !== null) notes.push({ key: 'refused', tone: 'bad', label: 'NOT RESTARTED', text: refused });
    if (view?.error && view.last_run === 'restart') notes.push({ key: 'error', tone: 'bad', label: 'NOT RESTARTED', text: view.error });
    if (state.lost && state.read_error) notes.push({ key: 'lost', tone: 'bad', label: 'NOT BACK', text: state.read_error });
    if (view?.waiting && !says_by_hand(view.waiting))
        notes.push({ key: 'waiting', tone: 'warn', label: 'RESTART HELD', text: view.waiting });
    if (pressed_here && !state.finished?.restarted && !view?.error && !view?.waiting && !state.lost) {
        notes.push({ key: 'silent', tone: 'bad', label: 'NOT RESTARTED', text: SAID_NOTHING });
    }
    const done = pressed_here ? finished_words(state) : null;
    if (done) notes.push({ key: 'done', tone: 'ok', label: 'RESTARTED', text: done });
    return notes;
}
