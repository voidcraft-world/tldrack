/**
 * Every control on the Settings page and the Votes panel is a setting that agents can read and ask for, or says here why it is none.
 *
 * A control names its setting with `data-setting`: the key `tldrack settings` prints. This test reads the templates, and holds each
 * key to the two lists there are: `src/settings/browser-settings.ts` for what a browser keeps, and the bridge's keys in
 * `schemas/tests/fixtures/settings-keys.json`, which the bridge's own tests hold to its real list.
 *
 * YOU ADDED A CONTROL AND THIS FAILED. If it changes a setting, give the setting an entry in its list and name it on the control.
 * If it changes none (it opens, filters, retries, runs something once), add it to `NO_SETTING` with the reason.
 */
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { describe, test } from 'node:test';

import { parse } from 'vue/compiler-sfc';

import { VOTERS } from '@tldrack/schemas/laya-review.ts';

import { BROWSER_SETTINGS, FX_EFFECT_WORDS } from '../../src/settings/browser-settings.ts';

const SRC = new URL('../../src/', import.meta.url);
const KEYS = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/settings-keys.json', import.meta.url), 'utf8')) as {
    bridge: string[];
    plugins: string[];
};
const BRIDGE_KEYS = [...KEYS.bridge, ...KEYS.plugins];
const LISTED = new Set([...BRIDGE_KEYS, ...Object.keys(BROWSER_SETTINGS).map((key) => `browser.${key}`)]);

/** A key that only the running page knows, and where it comes from. The bridge's tests hold each of these rows to its list. */
const FROM_THE_BRIDGE: Readonly<Record<string, string>> = {
    'feature.key': 'a row of GET /features',
    'entry.row.feature.key': 'a row of GET /features, on PLUGINS',
    'entry.row.enable_key': 'the second yes of a plugin, in its row of GET /features',
};

/** Files whose controls are parts: whoever draws the part names the setting. */
const PARTS = ['settings/SettingSwitch.vue', 'settings/SettingChoice.vue', 'settings/SettingRow.vue', 'settings/CopyCommand.vue'];
const CONTROL_PARTS = ['SettingSwitch', 'SettingChoice'];
/** Drawn on the page from another folder, and free of settings. One that is not here is read like the page's own. */
const NOT_READ: Readonly<Record<string, string>> = {
    'engine/terminal/TerminalFx.vue': 'the effects themselves, in the preview',
    'laya-review/PanelDownState.vue': 'the words of a bridge that is down',
    'agent-rack/SettingsRequestCard.vue': 'the operator’s answer to a request: its rows are settings of the lists already',
};

/** Controls that change no setting of their own: the file (`*`: any), what the control does as its tag says it, how many such
 *  controls there are, and why. The action and the count, so that no other control hides behind the reason. */
const NO_SETTING: readonly (readonly [file: string, action: string, count: number, why: string])[] = [
    ['*', '@click="load"', 3, 'reads the bridge again'],
    ['*', '@click="arm.disarm()"', 2, 'takes back the first of two presses'],
    ['settings/BridgeDown.vue', `@click="emit('retry')"`, 1, 'reads the bridge again'],
    ['settings/SettingsPage.vue', '@keydown.enter.prevent="open_first"', 1, 'finds a section'],
    ['settings/SettingsPage.vue', '@change="select(tab_from_hash(', 1, 'opens a section'],
    ['settings/SettingsPage.vue', '@click="select(entry.id)"', 1, 'opens a section'],
    ['settings/FeaturesTab.vue', '@click="arm.press(preset, () => void apply_preset(preset))"', 1, 'moves many of the switches below at once'],
    ['settings/AutoReviewsSetting.vue', `@click="emit('turn_on')"`, 1, 'turns on at once the switches they need, which have rows of their own'],
    ['settings/TerminalFxTab.vue', '@click="apply(parse_fx(null))"', 1, 'puts the settings of the tab back at once'],
    ['settings/TerminalFxTab.vue', 'v-model="sample"', 1, 'picks what the preview plays'],
    ['settings/TerminalFxTab.vue', '@click="replay"', 1, 'plays the preview'],
    ['settings/ProfilesTab.vue', `@click="emit('models', profile.id)"`, 1, 'opens the profile’s launch defaults'],
    ['settings/LaunchModelsCard.vue', '@click="selected = row.profile.id"', 1, 'opens a profile'],
    ['settings/LaunchModelsCard.vue', 'type="submit"', 1, 'saves the fields beside it'],
    ['settings/LaunchModelsCard.vue', '@click="reset(row)"', 1, 'empties the fields beside it'],
    ['agent-rack/LaunchDirectorySettings.vue', '@click="edit(', 3, 'opens the form'],
    ['agent-rack/LaunchDirectorySettings.vue', 'v-model="query"', 1, 'filters the list'],
    ['agent-rack/LaunchDirectorySettings.vue', '@click="grid = ', 2, 'how the list is laid out until the page closes'],
    ['agent-rack/LaunchDirectorySettings.vue', 'type="submit"', 1, 'saves the fields beside it'],
    ['agent-rack/LaunchDirectorySettings.vue', '@click="cancel"', 1, 'closes the form'],
    ['agent-rack/LaunchDirectorySettings.vue', '@click="selected = row.path"', 1, 'previews a folder'],
    ['settings/PluginsTab.vue', '@click="restart.press()"', 1, 'restarts the bridge'],
    ['settings/PluginsTab.vue', '@click="arm.press(DISCARD, () => void switches.write(restore))"', 1, 'puts the switches that wait back at once'],
    ['settings/SetupTab.vue', '@click="show_all = !show_all"', 1, 'opens the rest of the list'],
    ['settings/SetupTab.vue', '@click="press_door(post)"', 1, 'runs the fix of a check once'],
    ['settings/SetupTab.vue', '@click="restart.press()"', 1, 'restarts the bridge'],
    ['settings/LayaCard.vue', '@click="open = !open"', 1, 'opens a line'],
    ['settings/LayaCard.vue', `@click="run('start')"`, 1, 'loads the model once'],
    ['settings/LayaCard.vue', `@click="arm.press(INSTALL, () => void run('install'))"`, 1, 'installs the model once'],
    ['settings/UpdateCard.vue', '@click="reload_page"', 1, 'reloads the page'],
    ['settings/UpdateCard.vue', `@click="press('check')"`, 1, 'asks for updates once'],
    ['settings/UpdateCard.vue', `@click="arm.press(UPDATE, () => press('apply'))"`, 1, 'updates once'],
    ['agent-rack/VotesSwitch.vue', '@click="toggle"', 1, 'opens the panel'],
    ['agent-rack/VotesSwitch.vue', `@click="open_laya_review(undefined, 'votes')"`, 1, 'opens the turns to grade'],
];

/** What a loop writes into a key: the key as the template has it → every name the loop goes through, from the loop's own owner.
 *  A machine's names (a profile, a plugin) are `*`, as in the fixture. */
const FILLED: Readonly<Record<string, readonly string[]>> = {
    '`browser.terminal_fx_${key}`': Object.keys(FX_EFFECT_WORDS).map((key) => `browser.terminal_fx_${key}`),
    '`profile.${profile.id}.paused`': ['profile.*.paused'],
    '`profile.${profile.id}.position`': ['profile.*.position'],
    '`profile.${row.profile.id}.model`': ['profile.*.model'],
    '`profile.${row.profile.id}.effort`': ['profile.*.effort'],
    '`laya.votes.${row.voter}`': VOTERS.map((voter) => `laya.votes.${voter}`),
};

interface Node {
    type: number;
    tag?: string;
    props?: { type: number; name: string; value?: { content: string }; arg?: { content: string }; exp?: { content: string } }[];
    children?: Node[];
    branches?: Node[];
    loc: { source: string; start: { line: number } };
}
interface Control {
    file: string;
    line: number;
    /** The opening tag, on one line. */
    tag: string;
    /** The key as it is written; null without one. */
    key: string | null;
    bound: boolean;
}

const NATIVE = ['input', 'select', 'textarea', 'button'];

function controls_of(file: string, source: string): Control[] {
    const { descriptor, errors } = parse(source, { filename: file });
    assert.deepEqual(errors, [], file);
    const found: Control[] = [];
    const visit = (node: Node): void => {
        const role = node.props?.find((prop) => prop.name === 'role')?.value?.content;
        const editable = node.props?.some((prop) => prop.name === 'contenteditable');
        if (node.tag && (NATIVE.includes(node.tag) || CONTROL_PARTS.includes(node.tag) || role === 'switch' || role === 'checkbox' || editable)) {
            const fixed = node.props?.find((prop) => prop.type === 6 && prop.name === 'data-setting')?.value?.content;
            const bound = node.props?.find((prop) => prop.type === 7 && prop.name === 'bind' && prop.arg?.content === 'data-setting')?.exp?.content;
            const inner = node.children?.[0]?.loc.source;
            const whole = node.loc.source;
            const tag = (inner ? whole.slice(0, whole.indexOf(inner)) : whole).replace(/\s+/g, ' ');
            found.push({ file, line: node.loc.start.line, tag, key: fixed ?? bound ?? null, bound: fixed === undefined && bound !== undefined });
        }
        for (const child of [...(node.children ?? []), ...(node.branches ?? [])]) visit(child);
    };
    if (descriptor.template?.ast) visit(descriptor.template.ast as unknown as Node);
    return found;
}

/** The settings that a control names; null for an expression that no list here knows. */
function keys_of({ key, bound }: Control, filled = FILLED): readonly string[] | null {
    if (key === null) return [];
    return bound ? (Object.hasOwn(filled, key) ? filled[key]! : null) : [key];
}

/** What is wrong with a control, or null. `used` counts the controls that each reason stood for. */
function fault(control: Control, listed: ReadonlySet<string>, used: Map<number, number>, filled = FILLED): string | null {
    const at = `${control.file}:${control.line} ${control.tag.slice(0, 160)}`;
    if (control.key === null) {
        const reason = NO_SETTING.findIndex(([file, action]) => (file === '*' || file === control.file) && control.tag.includes(action));
        if (reason < 0) return `${at}\n  names no setting, and NO_SETTING has no reason for it`;
        used.set(reason, (used.get(reason) ?? 0) + 1);
        return null;
    }
    if (control.bound && Object.hasOwn(FROM_THE_BRIDGE, control.key)) return null;
    const keys = keys_of(control, filled);
    if (keys === null) return `${at}\n  its key is an expression that neither FROM_THE_BRIDGE nor FILLED knows`;
    const missing = keys.filter((key) => !listed.has(key));
    return missing.length || !keys.length ? `${at}\n  no list has the setting ${missing.join(', ')}` : null;
}

const read = (file: string): string => readFileSync(new URL(file, SRC), 'utf8');
/** The page's files, the panel, and every component that they draw from elsewhere. */
function files(): string[] {
    const own = readdirSync(new URL('settings/', SRC)).filter((name) => name.endsWith('.vue')).map((name) => `settings/${name}`);
    const all = new Set([...own, 'agent-rack/VotesSwitch.vue']);
    for (const file of all) {
        for (const [, from] of read(file).matchAll(/(?:from |import\()'(\.[^']+\.vue)'/g)) {
            const path = new URL(from!, new URL(file, SRC)).href.slice(SRC.href.length);
            if (!Object.hasOwn(NOT_READ, path)) all.add(path);
        }
    }
    return [...all].filter((file) => !PARTS.includes(file));
}
const all = files().flatMap((file) => controls_of(file, read(file)));

describe('every control of the Settings page and the Votes panel', () => {
    test('names a setting that a list has, or has its reason; and no reason is left over', () => {
        const used = new Map<number, number>();
        assert.deepEqual(all.flatMap((control) => fault(control, LISTED, used) ?? []), []);
        const counted = NO_SETTING.map(([file, action], index) => [file, action, used.get(index) ?? 0]);
        assert.deepEqual(counted, NO_SETTING.map(([file, action, count]) => [file, action, count]), 'each reason stands for as many controls as it says');
        const written = new Set(all.map(({ key }) => key));
        assert.deepEqual(Object.keys({ ...FILLED, ...FROM_THE_BRIDGE }).filter((key) => !written.has(key)), [], 'a key that no control has any more');
    });

    test('and every setting that a browser keeps has a control there', () => {
        const drawn = new Set(all.flatMap((control) => keys_of(control) ?? []));
        assert.deepEqual(Object.keys(BROWSER_SETTINGS).filter((key) => !drawn.has(`browser.${key}`)), []);
    });
});

describe('a planted control', () => {
    const planted = (tag: string, listed: ReadonlySet<string> = LISTED, file = 'settings/Planted.vue', filled = FILLED): string | null => {
        const [control] = controls_of(file, `<template><div v-if="on">${tag}</div></template>`);
        return fault(control!, listed, new Map(), filled);
    };

    test('that names nothing fails, whatever it is drawn with', () => {
        for (const tag of [
            '<input type="checkbox" />', '<select><option>a</option></select>', '<textarea />', '<button>Lamp</button>', '<div role="switch" />',
            '<SettingSwitch :on="lamp" label="Lamp" />', '<SettingChoice name="lamp" />', '<p contenteditable />',
        ]) assert.match(planted(tag) ?? '', /names no setting/, tag);
    });

    test('of a setting that no list has fails', () => {
        assert.match(planted('<SettingSwitch data-setting="lamp" />') ?? '', /no list has the setting lamp/);
        assert.match(planted('<input :data-setting="`shelf.${row.id}.lamp`" />') ?? '', /neither .* knows/);
        assert.match(planted('<input :data-setting="some.key" />') ?? '', /neither .* knows/);
    });

    test('of a browser’s setting whose entry was taken out fails', () => {
        const tag = '<select data-setting="browser.density" />';
        assert.equal(planted(tag), null);
        assert.match(planted(tag, new Set([...LISTED].filter((key) => key !== 'browser.density'))) ?? '', /no list has the setting browser\.density/);
    });

    test('in a loop that another control of the file is excused for fails', () => {
        const tag = '<SettingSwitch v-for="row in rows" :key="row.profile.id" :on="row.fast" @set="save_fast(row, $event)" />';
        assert.match(planted(tag, LISTED, 'settings/LaunchModelsCard.vue') ?? '', /names no setting/);
    });

    test('of a loop fails when one of the names it goes through has no entry, whatever the others have', () => {
        const tag = '<SettingSwitch v-for="key in PREFS" :data-setting="`browser.${key}`" />';
        const loop = (...names: string[]) => ({ '`browser.${key}`': names.map((name) => `browser.${name}`) });
        assert.equal(planted(tag, LISTED, undefined, loop('office', 'motion')), null);
        assert.match(planted(tag, LISTED, undefined, loop('office', 'lamp')) ?? '', /no list has the setting browser\.lamp$/);
    });
});
