import test from 'node:test';
import assert from 'node:assert/strict';

import { parse_update, type UpdateReply, type UpdateView } from '../../src/update/update-client.ts';
import { after_press, after_reply, initial_update_state, type UpdateState } from '../../src/update/update-status.ts';
import { LEVEL_MARKS } from '../../src/settings/doctor-client.ts';
import { ARMED_READ_MS, armed_note } from '../../src/settings/armed-notes.ts';
import { lines_tip } from '../../src/settings/feature-rows.ts';
import { RESTART_COMMAND, parse_features, type Feature, type FeaturesView } from '../../src/settings/features-client.ts';
import {
    PREDATES_RESTART,
    can_enable,
    enable_arm_key,
    enable_changes,
    enable_consequence,
    enable_tip,
    is_broken,
    load_mark,
    load_unsaid,
    needs_setting,
    now_line,
    plugin_lines,
    plugin_rows,
    plugin_tally,
    refusal_words,
    restart_door,
    restart_label,
    restart_notes,
    restart_consequence,
    restart_offered,
    restart_reason,
    restart_stake,
    restart_tip,
    says_by_hand,
    setting_ask,
    setting_key,
    setting_line,
    setting_saved,
    switch_changes,
    waits_on_restart,
    type PluginRow,
} from '../../src/settings/plugin-rows.ts';

/** One plugin row as `GET /features` sends it (`bridge/tldrack/features.py` `view`). */
function plugin(name: string, over: Record<string, unknown> = {}): Record<string, unknown> {
    return {
        key: `plugin:${name}`,
        group: 'plugins',
        title: name,
        does: `What ${name} is for.`,
        cost: 'One scan when the bridge starts.',
        without: `No ${name}.`,
        on: true,
        applies: 'restart',
        pending: false,
        lite: false,
        default: true,
        state: 'loaded',
        error: null,
        mounted_as: name,
        needs_setting: null,
        ...over,
    };
}
const BRIDGE_ROW = { ...plugin('x'), key: 'code_watch', group: 'bridge', title: 'Code watch', applies: 'now', state: undefined };

function features(rows: Array<Record<string, unknown>>, builtins: unknown = ['local-llm']): FeaturesView {
    const view = parse_features({ features: rows, error: null, builtins });
    assert.ok(view);
    return view;
}
function rows_of(rows: Array<Record<string, unknown>>, builtins: unknown = ['local-llm']): PluginRow[] {
    return plugin_rows(features(rows, builtins));
}
/** The stake of a list: what `PluginsTab.vue` asks before it draws the head. */
function stake_of(rows: Array<Record<string, unknown>>) {
    const view = features(rows);
    return restart_stake(view, plugin_rows(view));
}
const by_name = (rows: readonly PluginRow[], name: string): PluginRow => {
    const row = rows.find((candidate) => candidate.name === name);
    assert.ok(row, name);
    return row;
};

const OFF = { on: false, state: 'off', mounted_as: null };
/** Mounted idle with its setting still missing, as the bridge says it. */
const IDLE = { state: 'idle', default: false, needs_setting: true };
/** An extra the operator just switched on: saved, not mounted yet. */
const PENDING_ON = { on: true, pending: true, default: false, state: 'off', mounted_as: null };
const FAILED = { state: 'failed', error: 'ImportError', mounted_as: null };
const SKIPPED = { state: 'skipped', error: 'worktree', mounted_as: null };

// ── the rows ─────────────────────────────────────────────────────────────────

test('the rows are the plugin switches and the built-ins; a row that did not mount comes first', () => {
    const rows = rows_of([BRIDGE_ROW, plugin('worktree'), plugin('laya', FAILED), plugin('devices', { ...OFF, default: false }), plugin('twin', SKIPPED)]);
    assert.deepEqual(
        rows.map((row) => row.name),
        ['laya', 'twin', 'worktree', 'devices', 'local-llm'],
    );
    assert.deepEqual(rows.map(is_broken), [true, true, false, false, false]);
    // A switch row's id is the key the bridge gave, sent back as given; a built-in's is made here and has no switch.
    assert.equal(by_name(rows, 'devices').id, 'plugin:devices');
    assert.equal(by_name(rows, 'devices').feature?.default, false);
    const builtin = by_name(rows, 'local-llm');
    assert.deepEqual([builtin.id, builtin.feature, builtin.state, builtin.mounted_as, builtin.pending, builtin.setting_missing], ['builtin:local-llm', null, 'loaded', 'local-llm', false, null]);
    // No bridge row, and nothing invented for a bridge that names no plugin.
    assert.deepEqual(rows_of([BRIDGE_ROW], []), []);
});

test('rows that ask for the operator come first: not mounted, then one that needs a setting, then the rest in the bridge’s order', () => {
    const rows = rows_of([plugin('worktree'), plugin('devices', IDLE), plugin('laya'), plugin('broken', FAILED), plugin('coordinator', { ...PENDING_ON, needs_setting: true })]);
    assert.deepEqual(
        rows.map((row) => row.name),
        ['broken', 'devices', 'coordinator', 'worktree', 'laya', 'local-llm'],
    );
});

test('a row is pending only while a saved answer waits for the next start', () => {
    const rows = rows_of([plugin('laya', { on: false, pending: true }), plugin('devices', PENDING_ON), plugin('worktree')]);
    assert.deepEqual(
        rows.map((row) => [row.name, row.pending]),
        [
            ['laya', true],
            ['devices', true],
            ['worktree', false],
            ['local-llm', false],
        ],
    );
});

// ── a plugin's own setting: by hand, where the bridge offers this page no key ────

test('a gated plugin says it needs its setting from the moment its switch is on, before any restart', () => {
    const rows = rows_of([plugin('coordinator', { ...PENDING_ON, needs_setting: true }), plugin('devices', { ...OFF, default: false, needs_setting: true }), plugin('worktree')]);
    const pressed = by_name(rows, 'coordinator');
    assert.equal(needs_setting(pressed), true);
    assert.equal(setting_line(pressed), '{"plugins":{"coordinator":{"enabled":true}}}');
    // It is not mounted, so the mark is off; the word beside it is what asks for the operator, in amber.
    const mark = load_mark(pressed);
    assert.deepEqual([mark.mark, mark.level, mark.word, mark.word_level], ['·', 'off', 'NEEDS SETTING', 'warn']);
    assert.match(mark.tip, /plugins\.coordinator\.enabled: Add the line under this row to settings\.json before the restart, or it mounts and does nothing\.$/);
    // Still off and never pressed: no line in the way, and the second gate is in the row's sentences.
    const untouched = by_name(rows, 'devices');
    assert.deepEqual([needs_setting(untouched), setting_line(untouched), load_mark(untouched).word], [false, null, '']);
    assert.deepEqual(
        plugin_lines(untouched).map((line) => line.label),
        ['', 'Costs', 'Without it', 'Also needs', 'Now'],
    );
    assert.match(lines_tip(plugin_lines(untouched)), /Also needs: plugins\.devices\.enabled set to true in settings\.json, by hand\./);
    // A plugin that keeps no such setting never asks.
    assert.deepEqual([needs_setting(by_name(rows, 'worktree')), setting_line(by_name(rows, 'worktree')), setting_line(by_name(rows, 'local-llm'))], [false, null, null]);
});

test('an idle row is mounted and kept off by its own setting: it says which, and shows the line to add', () => {
    const rows = rows_of([plugin('devices', IDLE), plugin('my-dir', { ...IDLE, mounted_as: 'renamed' }), plugin('worktree')]);
    const devices = by_name(rows, 'devices');
    assert.deepEqual(load_mark(devices), {
        mark: '!',
        level: 'warn',
        word: 'NEEDS SETTING',
        word_level: 'warn',
        tip: 'Mounted and idle: plugins.devices.enabled in settings.json keeps it off. Add the line under this row to settings.json, then restart the bridge.',
    });
    assert.equal(is_broken(devices), false, 'idle is not a failure');
    assert.equal(setting_line(devices), '{"plugins":{"devices":{"enabled":true}}}');
    // The settings object is under the name the plugin mounted as, which need not be its directory's.
    assert.equal(setting_key(by_name(rows, 'my-dir')), 'plugins.renamed.enabled');
    assert.equal(setting_line(by_name(rows, 'my-dir')), '{"plugins":{"renamed":{"enabled":true}}}');
    assert.equal(plugin_tally(rows).idle, 2);
    // A restart would change nothing until the file is edited, so none is offered for it.
    const view = features([plugin('devices', IDLE), plugin('worktree')]);
    assert.deepEqual(restart_stake(view, plugin_rows(view)), { waiting: 0, failed: 0 });
    assert.equal(restart_offered(restart_stake(view, plugin_rows(view))), false);
});

test('once the setting is said the idle row stops asking, and the restart that reads it is offered', () => {
    const rows = rows_of([plugin('devices', { ...IDLE, needs_setting: false })]);
    const devices = by_name(rows, 'devices');
    assert.deepEqual([needs_setting(devices), setting_saved(devices), waits_on_restart(devices), setting_line(devices)], [false, true, true, null]);
    assert.deepEqual([load_mark(devices).mark, load_mark(devices).word], ['!', 'IDLE']);
    assert.match(load_mark(devices).tip, /plugins\.devices\.enabled is now set: a restart of the bridge starts it\.$/);
    const stake = stake_of([plugin('devices', { ...IDLE, needs_setting: false })]);
    assert.deepEqual(stake, { waiting: 1, failed: 0 });
    assert.equal(restart_reason(stake)?.text, '1 WAITS FOR A RESTART');
    // Switched off while idle: it is a saved switch like any other, counted once.
    assert.deepEqual(stake_of([plugin('devices', { ...IDLE, needs_setting: false, on: false, pending: true })]), { waiting: 1, failed: 0 });
    assert.equal(load_mark(by_name(rows_of([plugin('devices', { ...IDLE, on: false, pending: true })]), 'devices')).word, 'IDLE');
});

test('a bridge that predates `needs_setting` still says it with the idle state alone', () => {
    const { needs_setting: _unsent, ...older } = plugin('devices', { state: 'idle', default: false });
    const devices = by_name(rows_of([older]), 'devices');
    assert.deepEqual([devices.setting_missing, needs_setting(devices), setting_saved(devices)], [null, true, false]);
    assert.equal(setting_line(devices), '{"plugins":{"devices":{"enabled":true}}}');
});

// ── a plugin's own setting: from the page, where the bridge offers its key ───────

/** What the bridge adds to a gated plugin's row while settings.json says nothing about it. */
const KEYED = { enable_key: 'enabled:devices' };

test('the switch mounts and ENABLE tells it to run: the switch never sends a gated plugin’s own yes', () => {
    const rows = rows_of([plugin('devices', { ...OFF, default: false, needs_setting: true, ...KEYED }), plugin('worktree'), plugin('laya', OFF)]);
    const devices = by_name(rows, 'devices');
    // One unarmed press of a switch is the mount key and nothing else, whatever the bridge offered.
    assert.deepEqual(switch_changes(devices, true), { 'plugin:devices': true });
    assert.deepEqual(switch_changes(devices, false), { 'plugin:devices': false }, 'off: the bridge takes the yes back itself');
    assert.deepEqual(switch_changes(by_name(rows, 'laya'), true), { 'plugin:laya': true });
    const odd = by_name(rows_of([plugin('devices', { ...OFF, needs_setting: true, enable_key: 'whatever-the-bridge-said' })]), 'devices');
    assert.deepEqual(switch_changes(odd, true), { 'plugin:devices': true });
    // Still off: nothing asks yet, no line is in the way, and the row's sentences name the second press.
    assert.deepEqual([needs_setting(devices), can_enable(devices), enable_changes(devices), setting_line(devices), load_mark(devices).word], [false, false, null, null, '']);
    assert.deepEqual(
        plugin_lines(devices).map((line) => line.label),
        ['', 'Costs', 'Without it', 'Also', 'Now'],
    );
    assert.match(lines_tip(plugin_lines(devices)), /Also: It keeps a yes of its own, plugins\.devices\.enabled: mounted is not yet told to run\. Once the switch is on, ENABLE on this row says it, pressed twice/);
    // Once the switch is on, the row has ENABLE at once, before any restart: the yes is that press.
    const pressed = by_name(rows_of([plugin('devices', { ...PENDING_ON, needs_setting: true, ...KEYED })]), 'devices');
    assert.deepEqual([can_enable(pressed), waits_on_restart(pressed)], [true, true]);
    assert.deepEqual(enable_changes(pressed), { 'enabled:devices': true });
    // The key ENABLE sends is the bridge's string, sent back as given: the page builds none.
    const odd_on = by_name(rows_of([plugin('devices', { ...PENDING_ON, needs_setting: true, enable_key: 'whatever-the-bridge-said' })]), 'devices');
    assert.deepEqual(enable_changes(odd_on), { 'whatever-the-bridge-said': true });
});

test('ENABLE is armed: its own key on the tab’s arm, and the consequence as the armed line', () => {
    const rows = rows_of([plugin('devices', { ...IDLE, default: true, ...KEYED }), plugin('coordinator', { ...IDLE, default: true, enable_key: 'enabled:coordinator' })]);
    const devices = by_name(rows, 'devices');
    assert.equal(enable_arm_key(devices), 'enable:plugin:devices');
    assert.notEqual(enable_arm_key(devices), enable_arm_key(by_name(rows, 'coordinator')), 'one arm per row');
    assert.notEqual(enable_arm_key(devices), 'restart', 'never the restart’s arm');
    // What the second press does is a sentence on screen, not only a title: what it says, when it lands, what running costs.
    const text = enable_consequence(devices);
    assert.match(text, /^Tell devices to run: says plugins\.devices\.enabled from here/);
    assert.match(text, /It starts at the bridge’s next start\. Running costs: One scan when the bridge starts\.$/);
    assert.ok(enable_tip(devices).startsWith(`${text} Press twice.`));
    assert.deepEqual(armed_note('ENABLE DEVICES?', text), { key: 'armed', tone: 'warn', label: 'ENABLE DEVICES?', text });
    // The restart's armed line is the same shape, and says what the title's first half says.
    assert.match(restart_consequence(), /^Restarts the bridge in place, so the saved switches apply\. The code on disk is checked first, and a busy plugin or a review that was sent holds the restart\. Sessions keep running/);
    assert.match(restart_consequence('so it reads what the fix changed'), /^Restarts the bridge in place, so it reads what the fix changed\./);
    assert.ok(restart_tip(false, false, 'so it reads what the fix changed').startsWith(`${restart_consequence('so it reads what the fix changed')} Press twice.`));
    // An arm that carries a sentence outlasts a glance.
    assert.ok(ARMED_READ_MS >= 8_000);
});

test('a row that is on and still waits for its own yes gets ENABLE in place of the line to copy', () => {
    const rows = rows_of([plugin('devices', { ...IDLE, default: true, ...KEYED }), plugin('coordinator', { ...PENDING_ON, needs_setting: true, enable_key: 'enabled:coordinator' })]);
    const devices = by_name(rows, 'devices');
    assert.deepEqual([needs_setting(devices), can_enable(devices), setting_line(devices)], [true, true, null]);
    assert.deepEqual(enable_changes(devices), { 'enabled:devices': true });
    assert.deepEqual(load_mark(devices), {
        mark: '!',
        level: 'warn',
        word: 'IDLE',
        word_level: 'warn',
        tip: 'Mounted and idle: plugins.devices.enabled is not set. ENABLE, on this row, says it from here; then restart the bridge.',
    });
    // The title carries the consequence, the cost and the same thing by hand.
    const tip = enable_tip(devices);
    assert.match(tip, /^Tell devices to run: says plugins\.devices\.enabled from here/);
    assert.match(tip, /It starts at the bridge’s next start\. Running costs: One scan when the bridge starts\. Press twice\./);
    assert.match(tip, /Or by hand: add \{"plugins":\{"devices":\{"enabled":true\}\}\} to settings\.json, which wins if it says otherwise\.$/);
    // Saved on by an older page, not mounted yet: the button is the ask, with no second word beside the mark.
    const pressed = by_name(rows, 'coordinator');
    assert.deepEqual([can_enable(pressed), load_mark(pressed).word, setting_line(pressed)], [true, '', null]);
    assert.deepEqual(enable_changes(pressed), { 'enabled:coordinator': true });
    assert.match(load_mark(pressed).tip, /plugins\.coordinator\.enabled: ENABLE, on this row, says it from here before the restart, or it mounts and does nothing\.$/);
    // It still ranks with the rows that ask for the operator, and a restart alone would change nothing for the idle one.
    assert.deepEqual(stake_of([plugin('devices', { ...IDLE, default: true, ...KEYED })]), { waiting: 0, failed: 0 });
});

test('after ENABLE the row waits for the restart like any saved answer, and the key stays for the switch', () => {
    const devices = by_name(rows_of([plugin('devices', { ...IDLE, default: true, needs_setting: false, ...KEYED })]), 'devices');
    assert.deepEqual([needs_setting(devices), can_enable(devices), enable_changes(devices), setting_saved(devices), waits_on_restart(devices)], [false, false, null, true, true]);
    assert.deepEqual(stake_of([plugin('devices', { ...IDLE, default: true, needs_setting: false, ...KEYED })]), { waiting: 1, failed: 0 });
});

test('where settings.json has spoken, or the plugin is not the bridge’s to enable, the row keeps the line to copy', () => {
    // The bridge withdraws the key when the file says no; a plugin of the operator's own list never had one.
    for (const over of [{ enable_key: null }, {}, { enable_key: '' }, { enable_key: 7 }]) {
        const row = by_name(rows_of([plugin('devices', { ...IDLE, ...over })]), 'devices');
        assert.deepEqual([can_enable(row), enable_changes(row), setting_line(row)], [false, null, '{"plugins":{"devices":{"enabled":true}}}'], JSON.stringify(over));
        assert.deepEqual(switch_changes(row, true), { 'plugin:devices': true });
        assert.equal(load_mark(row).word, 'NEEDS SETTING');
    }
    // A built-in has no switch and no key.
    const builtin = by_name(rows_of([plugin('worktree')]), 'local-llm');
    assert.deepEqual([builtin.enable_key, can_enable(builtin), enable_changes(builtin)], [null, false, null]);
});

test('the row words its ask from what settings.json holds now: a line to add, a key to set, or a file to mend', () => {
    const ask = (over: Record<string, unknown>) => setting_ask(by_name(rows_of([plugin('devices', { ...IDLE, ...over })]), 'devices'));
    // Silent, or a bridge that predates the word: the line, with its COPY.
    for (const over of [{ setting_said: 'silent' }, {}, { setting_said: 'a word from a newer bridge' }]) {
        assert.deepEqual([ask(over)?.label, ask(over)?.line], ['ADD TO settings.json', '{"plugins":{"devices":{"enabled":true}}}'], JSON.stringify(over));
    }
    assert.match(ask({})?.tip ?? '', /If the file already has a "plugins" object, the plugin’s entry goes inside it\. That file is the operator’s own: no page writes it\./);
    // The file already has the key with another value: adding the line would repeat the key.
    const no = ask({ setting_said: 'no' });
    assert.deepEqual([no?.label, no?.line], ['SET plugins.devices.enabled TO true IN settings.json', null]);
    assert.match(no?.tip ?? '', /already has plugins\.devices\.enabled, with a value that is not true/);
    const no_row = by_name(rows_of([plugin('devices', { ...IDLE, setting_said: 'no' })]), 'devices');
    assert.equal(setting_line(no_row), null);
    assert.deepEqual([load_mark(no_row).word, load_mark(no_row).tip], ['NEEDS SETTING', 'Mounted and idle: plugins.devices.enabled in settings.json keeps it off. It is in settings.json with another value: set it to true there, then restart the bridge.']);
    // A file the bridge cannot read: nothing to add until it is mended.
    const unreadable = ask({ setting_said: 'unreadable' });
    assert.deepEqual([unreadable?.label, unreadable?.line], ['settings.json UNREADABLE', null]);
    assert.match(unreadable?.tip ?? '', /cannot read settings\.json as it is on disk now.*tldrack doctor/);
    // Under the name it mounted as, like the line.
    assert.equal(setting_ask(by_name(rows_of([plugin('my-dir', { ...IDLE, mounted_as: 'renamed', setting_said: 'no' })]), 'my-dir'))?.label, 'SET plugins.renamed.enabled TO true IN settings.json');
    // A row with ENABLE, one whose setting is said, and one that keeps none ask nothing of the file.
    assert.equal(ask({ ...KEYED, setting_said: 'silent' }), null);
    assert.equal(ask({ needs_setting: false, setting_said: 'yes' }), null);
    assert.equal(setting_ask(by_name(rows_of([plugin('worktree')]), 'worktree')), null);
    // The row's own sentences carry what the line's title says, for a finger.
    const off = by_name(rows_of([plugin('devices', { ...OFF, default: false, needs_setting: true })]), 'devices');
    assert.match(lines_tip(plugin_lines(off)), /Also needs: plugins\.devices\.enabled set to true in settings\.json, by hand\..*the plugin’s entry goes inside it\. That file is the operator’s own: no page writes it\./);
});

// ── the mark ─────────────────────────────────────────────────────────────────

test('the load mark is one glyph and one hue per state, from the page’s own table, and its sentence is the title', () => {
    const rows = rows_of([
        plugin('worktree'),
        plugin('my-dir', { mounted_as: 'renamed' }),
        plugin('devices', OFF),
        plugin('laya', FAILED),
        plugin('bare', { state: 'failed', error: null, mounted_as: null }),
        plugin('twin', SKIPPED),
    ]);
    const mark = (name: string) => load_mark(by_name(rows, name));
    assert.deepEqual(mark('worktree'), { mark: '✓', level: 'ok', word: '', word_level: 'ok', tip: 'Loaded, mounted at /plugin/worktree/' });
    // The mount is the plugin's own name, which need not be the directory's.
    assert.equal(mark('my-dir').tip, 'Loaded, mounted at /plugin/renamed/');
    assert.deepEqual(mark('devices'), { mark: '·', level: 'off', word: '', word_level: 'off', tip: 'Off: not mounted at this start' });
    assert.deepEqual(mark('laya'), { mark: '✗', level: 'fail', word: 'ImportError', word_level: 'fail', tip: 'Failed to load: ImportError. The full line is in the bridge’s log.' });
    assert.deepEqual(mark('bare'), { mark: '✗', level: 'fail', word: 'FAILED', word_level: 'fail', tip: 'Failed to load. The full line is in the bridge’s log.' });
    assert.deepEqual(mark('twin'), {
        mark: '✗',
        level: 'fail',
        word: 'NAME TAKEN',
        word_level: 'fail',
        tip: 'Not mounted: another plugin already took the name “worktree”, and one name mounts once.',
    });
    assert.deepEqual(mark('local-llm'), { mark: '✓', level: 'ok', word: '', word_level: 'ok', tip: 'Built into the bridge: mounted at /plugin/local-llm/, with no directory and no switch' });
    // One sign per meaning across the page: a failed plugin and a failed check wear the same one.
    for (const name of ['worktree', 'devices', 'laya']) assert.equal(mark(name).mark, LEVEL_MARKS[mark(name).level], name);
});

test('a bridge that does not say how a plugin fared gets a question mark, never a guess, and the command instead of a button', () => {
    const { state: _state, error: _error, mounted_as: _mounted, needs_setting: _needs, ...older } = plugin('laya');
    // An older bridge sends no `builtins` either.
    const rows = rows_of([older, plugin('worktree', { state: 'a word from a newer bridge' }), plugin('devices', { state: null })], null);
    for (const row of rows) {
        assert.equal(row.state, null, row.name);
        assert.deepEqual([load_mark(row).mark, load_mark(row).level], ['?', 'off'], row.name);
    }
    assert.deepEqual(plugin_tally(rows), { loaded: 0, idle: 0, off: 0, failed: 0, unknown: 3 });
    // Unknown is not broken, so no restart is counted for it. The tab still shows the way out: a
    // bridge that cannot say this cannot take the restart action either.
    assert.equal(load_unsaid(rows), true);
    assert.equal(restart_door(seen(view()), null, load_unsaid(rows)), 'command');
    // A built-in alone never reads as unsaid, and neither does a list that said everything.
    assert.equal(load_unsaid(rows_of([plugin('worktree')])), false);
    assert.equal(load_unsaid(rows_of([])), false);
});

test('a row keeps every sentence: what it does, what it costs, what is lost, and what it is doing now', () => {
    const rows = rows_of([plugin('laya', { on: false, pending: true }), plugin('devices', PENDING_ON), plugin('worktree', FAILED)]);
    assert.deepEqual(plugin_lines(by_name(rows, 'laya')), [
        { label: '', text: 'What laya is for.' },
        { label: 'Costs', text: 'One scan when the bridge starts.' },
        { label: 'Without it', text: 'No laya.' },
        { label: 'Now', text: 'Loaded, mounted at /plugin/laya/. Saved off: it applies at the bridge’s next start.' },
    ]);
    assert.equal(now_line(by_name(rows, 'devices')), 'Off: not mounted at this start. Saved on: it applies at the bridge’s next start.');
    assert.equal(now_line(by_name(rows, 'worktree')), 'Failed to load: ImportError. The full line is in the bridge’s log.');
    // A built-in has no sentences from the bridge: it still says what it is and where it is mounted.
    const builtin = plugin_lines(by_name(rows, 'local-llm'));
    assert.deepEqual(
        builtin.map((line) => line.label),
        ['', 'Now'],
    );
    assert.match(lines_tip(builtin), /mounted at \/plugin\/local-llm\//);
});

// ── the head ─────────────────────────────────────────────────────────────────

test('the tally counts what mounted, what is off and what did not mount', () => {
    const rows = rows_of([plugin('worktree'), plugin('laya', { on: false, pending: true }), plugin('devices', OFF), plugin('coordinator', PENDING_ON), plugin('broken', FAILED), plugin('twin', SKIPPED)]);
    // Loaded counts the built-in too: it is mounted.
    assert.deepEqual(plugin_tally(rows), { loaded: 3, idle: 0, off: 2, failed: 2, unknown: 0 });
});

test('a restart is offered only when it would change something', () => {
    assert.equal(restart_offered(stake_of([plugin('worktree'), plugin('devices', OFF)])), false);
    assert.equal(restart_offered(stake_of([plugin('worktree', { on: false, pending: true })])), true);
    assert.equal(restart_offered(stake_of([plugin('worktree', FAILED)])), true, 'a failed plugin is tried again at a start');
    assert.equal(restart_offered(stake_of([plugin('twin', SKIPPED)])), true);
    assert.equal(restart_offered(stake_of([])), false);
    assert.deepEqual(restart_stake(null, []), { waiting: 0, failed: 0 }, 'nothing read: nothing at stake');
});

test('the restart is the bridge’s, so any switch of the bridge that waits offers it, not only a plugin’s', () => {
    // A restart switch outside the plugins group: FEATURES sends the operator here for it.
    const other = { ...plugin('x'), key: 'some_loop', group: 'bridge', title: 'Some loop', applies: 'restart', pending: true, state: undefined };
    const stake = stake_of([other, plugin('worktree')]);
    assert.deepEqual(stake, { waiting: 1, failed: 0 });
    assert.equal(restart_offered(stake), true);
    // A `now` switch never waits, whatever it says about pending.
    assert.equal(restart_offered(stake_of([{ ...BRIDGE_ROW, pending: true }])), false);
});

test('the chip beside the button says what the restart is for', () => {
    assert.equal(restart_reason(stake_of([plugin('worktree')])), null);
    assert.deepEqual(restart_reason(stake_of([plugin('worktree', { on: false, pending: true })])), {
        text: '1 WAITS FOR A RESTART',
        tip: '1 saved change waits for the bridge’s next start.',
    });
    const two = restart_reason(stake_of([plugin('a', { on: false, pending: true }), plugin('b', { on: false, pending: true }), plugin('c', FAILED)]));
    assert.deepEqual(two, { text: '2 WAIT FOR A RESTART', tip: '2 saved changes wait for the bridge’s next start.' });
    assert.equal(restart_reason(stake_of([plugin('c', FAILED)]))?.text, 'RETRY AT A RESTART');
});

// ── the restart, read back from the update view ──────────────────────────────

const T0 = 1_790_000_600_000;

function view(over: Record<string, unknown> = {}): UpdateView {
    const parsed = parse_update({ supported: true, branch: 'main', head: '1c169f8', code: 'current', boot_id: 'boot-1', ...over });
    assert.ok(parsed);
    return parsed;
}
const got = (data: UpdateView): UpdateReply => ({ kind: 'view', view: data });
function seen(data: UpdateView): UpdateState {
    return after_reply(initial_update_state(true), got(data), T0);
}
/** A restart pressed on this page, then the view the next read brought. */
function pressed_then(over: Record<string, unknown>): UpdateState {
    const flying = after_reply(after_press(seen(view()), 'restart', T0), got(view({ phase: 'verifying' })), T0 + 50, 'press');
    return after_reply(flying, got(view(over)), T0 + 4_000);
}

const BY_HAND = 'this bridge cannot restart itself; run `tldrack kill`, then `tldrack up`';
const HELD = 'the bridge was not restarted, because it is busy: creating worktree feat-x';
const BROKEN = 'the code on disk does not start, so the bridge was not restarted: import tldrack.main: SyntaxError';
const OLD_BRIDGE = 'Send {"action": "check"} or {"action": "apply"}';

test('only the bridge’s by-hand sentences ask for the terminal', () => {
    assert.equal(says_by_hand(BY_HAND), true);
    assert.equal(says_by_hand('the new code is on disk; restart the bridge to run it: `tldrack kill`, then `tldrack up`'), true);
    for (const waiting of [null, HELD, 'the restart waits for: creating worktree feat-x', '']) assert.equal(says_by_hand(waiting), false, String(waiting));
});

test('the restart is a button while the bridge can be asked, and the command when it cannot', () => {
    assert.equal(restart_door(initial_update_state(true), null), 'none', 'nothing read yet');
    assert.equal(restart_door(seen(view()), null), 'button');
    // A wheel with no checkout cannot update, and can still restart.
    assert.equal(restart_door(seen(view({ supported: false, reason: 'not a git checkout' })), null), 'button');
    assert.equal(restart_door(seen(view({ waiting: HELD, last_run: 'restart' })), null), 'button', 'held is not refused: press again later');
    assert.equal(restart_door(seen(view({ waiting: BY_HAND, last_run: 'restart' })), null), 'command');
    // A bridge that predates the action said no to this tab's press.
    assert.equal(restart_door(seen(view()), PREDATES_RESTART), 'command');
    // A bridge with no update route at all (404), or none it can serve (503).
    for (const status of [404, 503]) {
        const state = after_reply(initial_update_state(true), { kind: 'unsupported', status, error: 'no update here' }, T0);
        assert.equal(restart_door(state, null), 'command', String(status));
    }
    const unread = after_reply(initial_update_state(true), { kind: 'refused', status: 200, error: 'The bridge returned an update status this page cannot read' }, T0);
    assert.equal(restart_door(unread, null), 'command');
});

test('a bridge that has no restart action gets the page’s own sentence, never its list of other actions', () => {
    const refused = after_reply(after_press(seen(view()), 'restart', T0), { kind: 'refused', status: 400, error: OLD_BRIDGE }, T0 + 50, 'press');
    assert.equal(refusal_words(refused.press_status, refused.press_error ?? ''), PREDATES_RESTART);
    assert.doesNotMatch(PREDATES_RESTART, /"action"/);
    // Any other no is the bridge's own sentence: it knows why.
    assert.equal(refusal_words(403, 'this page may not ask'), 'this page may not ask');
    assert.equal(refusal_words(null, 'the bridge is not reachable'), 'the bridge is not reachable');
});

test('the button says which run is going, and asks again before it fires', () => {
    assert.equal(restart_label(seen(view()), false), 'RESTART BRIDGE');
    assert.equal(restart_label(seen(view()), true), 'RESTART BRIDGE?');
    const flying = after_reply(after_press(seen(view()), 'restart', T0), got(view({ phase: 'verifying' })), T0 + 50, 'press');
    assert.equal(restart_label(flying, false), 'RESTARTING…');
    assert.equal(restart_label(after_reply(flying, { kind: 'silent', error: 'the bridge is not reachable' }, T0 + 2_000), false), 'RESTARTING…');
    // Pressed while the bridge was checking: the bridge keeps the press and makes it when the check ends.
    const behind_a_check = after_reply(after_press(seen(view()), 'restart', T0), got(view({ phase: 'checking' })), T0 + 50, 'press');
    assert.equal(restart_label(behind_a_check, false), 'RESTARTING…');
    // A run somebody else started: an update ends in its own restart, and a check is only a check.
    assert.equal(restart_label(seen(view({ phase: 'building' })), false), 'UPDATE RUNNING…');
    assert.equal(restart_label(seen(view({ phase: 'checking' })), false), 'CHECKING…');
});

test('the button’s title says what a press does and keeps, and the same thing for a terminal', () => {
    for (const armed of [false, true]) {
        const tip = restart_tip(false, armed);
        assert.match(tip, /Sessions keep running/);
        assert.ok(tip.endsWith(`Or in a terminal: ${RESTART_COMMAND}`), tip);
    }
    assert.match(restart_tip(false, false), /The code on disk is checked first, and a busy plugin or a review that was sent holds the restart\..* Press twice\./);
    assert.match(restart_tip(false, true), /^Press again to restart the bridge now\./);
    assert.match(restart_tip(true, false), /^A run is going\./);
});

test('a restart that worked says so in one green line', () => {
    const landed = pressed_then({ boot_id: 'boot-2' });
    assert.deepEqual(restart_notes(landed, null, false), [{ key: 'done', tone: 'ok', label: 'RESTARTED', text: 'The bridge restarted.' }]);
    // A later update's failure in the new process is not this tab's, and does not unsay the restart.
    const later = after_reply(landed, got(view({ boot_id: 'boot-2', error: 'the page build failed', last_run: 'update' })), T0 + 3_600_000);
    assert.deepEqual(restart_notes(later, null, false), [{ key: 'done', tone: 'ok', label: 'RESTARTED', text: 'The bridge restarted.' }]);
});

test('a restart that was held, refused or failed says why, in the bridge’s own sentence', () => {
    assert.deepEqual(restart_notes(pressed_then({ waiting: HELD, last_run: 'restart' }), null, true), [{ key: 'waiting', tone: 'warn', label: 'RESTART HELD', text: HELD }]);
    assert.deepEqual(restart_notes(pressed_then({ error: BROKEN, last_run: 'restart' }), null, true), [{ key: 'error', tone: 'bad', label: 'NOT RESTARTED', text: BROKEN }]);
    assert.deepEqual(restart_notes(seen(view()), 'this page may not ask', true), [{ key: 'refused', tone: 'bad', label: 'NOT RESTARTED', text: 'this page may not ask' }]);
    // A bridge that never came back.
    let lost = after_reply(after_press(seen(view()), 'restart', T0), got(view({ phase: 'restarting' })), T0 + 50, 'press');
    lost = after_reply(lost, { kind: 'silent', error: 'the bridge is not reachable' }, T0 + 2_000);
    lost = after_reply(lost, { kind: 'silent', error: 'the bridge is not reachable' }, T0 + 200_000);
    const notes = restart_notes(lost, null, true);
    assert.deepEqual(
        notes.map((note) => [note.tone, note.label]),
        [['bad', 'NOT BACK']],
    );
    assert.match(notes[0]?.text ?? '', /tldrack up/);
});

test('a failed restart is said on a page that did not see it end: after a reload, or pressed from another tab', () => {
    // No run was followed here: the view alone says the last run was a restart, and that it failed.
    assert.deepEqual(restart_notes(seen(view({ error: BROKEN, last_run: 'restart' })), null, true), [{ key: 'error', tone: 'bad', label: 'NOT RESTARTED', text: BROKEN }]);
    // With no row waiting on a restart and nothing pressed here, the tab has no stake in it.
    assert.deepEqual(restart_notes(seen(view({ error: BROKEN, last_run: 'restart' })), null, false), []);
});

test('a press that ended with no restart and no word is not left looking untouched', () => {
    // The hold passed between the run's end and this page's next read, or the bridge said nothing.
    const quiet = pressed_then({});
    assert.deepEqual(quiet.finished, { action: 'restart', restarted: false });
    assert.deepEqual(restart_notes(quiet, null, true), [
        { key: 'silent', tone: 'bad', label: 'NOT RESTARTED', text: 'The bridge did not restart, and did not say why. Press RESTART BRIDGE again.' },
    ]);
    // The next press clears it.
    assert.deepEqual(restart_notes(after_press(quiet, 'restart', T0 + 10_000), null, true), []);
});

test('a bridge that says to restart by hand gets the command, not a second telling under a wrong word', () => {
    const by_hand = pressed_then({ waiting: BY_HAND, last_run: 'restart' });
    assert.equal(restart_door(by_hand, null), 'command');
    assert.deepEqual(restart_notes(by_hand, null, true), [], 'nothing is held: the command well says it');
});

test('an update’s own failure is not this tab’s to report, and a tab with no stake in a restart says nothing', () => {
    // The same `error` field carries a failed pull or build: SETUP says that, not PLUGINS.
    const update_failed = seen(view({ error: 'the page build failed, so the old page is still served: exit 1', last_run: 'update' }));
    assert.deepEqual(restart_notes(update_failed, null, true), []);
    // Even on a page that pressed a restart earlier: `last_run` is whose error it is now.
    const earlier = after_reply(pressed_then({ boot_id: 'boot-2' }), got(view({ boot_id: 'boot-2', error: 'the pull failed', last_run: 'update' })), T0 + 60_000);
    assert.deepEqual(
        restart_notes(earlier, null, true).map((note) => note.label),
        ['RESTARTED'],
    );
    // A hold is shown whoever asked, while a row waits on a restart …
    const update_held = seen(view({ waiting: 'the restart waits for: creating worktree feat-x', last_run: 'update' }));
    assert.deepEqual(
        restart_notes(update_held, null, true).map((note) => note.label),
        ['RESTART HELD'],
    );
    // … and not at all when no row does and nothing was pressed here.
    assert.deepEqual(restart_notes(update_held, null, false), []);
    assert.deepEqual(restart_notes(seen(view()), null, true), []);
});

// A `Feature` built by hand still reads: the load fields are optional on the type.
const _typed: Feature = { key: 'k', group: 'plugins', title: 't', does: '', cost: '', without: '', on: true, applies: 'restart', pending: false, lite: false, default: true };
test('load fields remain optional for a hand-built feature', () => {
    assert.equal(_typed.state, undefined);
});
