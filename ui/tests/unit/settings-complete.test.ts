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

import { BROWSER_SETTINGS } from '../../src/settings/browser-settings.ts';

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

/** Controls that change no setting of their own: the file (`*`: any), a piece of the tag as written, and why. */
const NO_SETTING: readonly (readonly [file: string, tag: string, why: string])[] = [
    ['*', '@click="load"', 'reads the bridge again'],
    ['*', 'arm.disarm()"', 'takes back the first of two presses'],
    ['settings/BridgeDown.vue', "emit('retry')", 'reads the bridge again'],
    ['settings/SettingsPage.vue', 'type="search"', 'finds a section'],
    ['settings/SettingsPage.vue', 'class="st-mobile"', 'opens a section'],
    ['settings/SettingsPage.vue', 'role="tab"', 'opens a section'],
    ['settings/FeaturesTab.vue', 'v-for="preset in PRESETS"', 'moves many of the switches below at once'],
    ['settings/TerminalFxTab.vue', 'apply(parse_fx(null))', 'puts the settings of the tab back at once'],
    ['settings/TerminalFxTab.vue', 'v-model="sample"', 'picks what the preview plays'],
    ['settings/TerminalFxTab.vue', '@click="replay"', 'plays the preview'],
    ['settings/ProfilesTab.vue', "emit('models'", 'opens the profile’s launch defaults'],
    ['settings/LaunchModelsCard.vue', 'v-for="row in rows"', 'opens a profile'],
    ['settings/LaunchModelsCard.vue', 'type="submit"', 'saves the fields beside it'],
    ['settings/LaunchModelsCard.vue', '@click="reset(row)"', 'empties the fields beside it'],
    ['agent-rack/LaunchDirectorySettings.vue', '@click="edit(', 'opens the form'],
    ['agent-rack/LaunchDirectorySettings.vue', 'type="search"', 'filters the list'],
    ['agent-rack/LaunchDirectorySettings.vue', '@click="grid = ', 'how the list is laid out until the page closes'],
    ['agent-rack/LaunchDirectorySettings.vue', 'type="submit"', 'saves the fields beside it'],
    ['agent-rack/LaunchDirectorySettings.vue', '@click="cancel"', 'closes the form'],
    ['agent-rack/LaunchDirectorySettings.vue', '@click="selected = ', 'previews a folder'],
    ['settings/PluginsTab.vue', "door === 'button'", 'restarts the bridge'],
    ['settings/PluginsTab.vue', 'arm.press(DISCARD', 'puts the switches that wait back at once'],
    ['settings/SetupTab.vue', 'show_all = !show_all', 'opens the rest of the list'],
    ['settings/SetupTab.vue', 'press_door(post)', 'runs the fix of a check once'],
    ['settings/SetupTab.vue', 'restarts &&', 'restarts the bridge'],
    ['settings/LayaCard.vue', '@click="open = !open"', 'opens a line'],
    ['settings/LayaCard.vue', "run('start')", 'loads the model once'],
    ['settings/LayaCard.vue', 'v-if="view.install"', 'installs the model once'],
    ['settings/UpdateCard.vue', '@click="reload_page"', 'reloads the page'],
    ['settings/UpdateCard.vue', "press('check')", 'asks for updates once'],
    ['settings/UpdateCard.vue', 'arm.press(UPDATE', 'updates once'],
    ['agent-rack/VotesSwitch.vue', 'ref="button_el"', 'opens the panel'],
    ['agent-rack/VotesSwitch.vue', 'open_laya_review(', 'opens the turns to grade'],
];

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

/** What is wrong with a control, or null. `used` gathers the reasons that were needed. */
function fault(control: Control, listed: ReadonlySet<string>, used: Set<number>): string | null {
    const at = `${control.file}:${control.line} ${control.tag.slice(0, 160)}`;
    if (control.key === null) {
        const reason = NO_SETTING.findIndex(([file, tag]) => (file === '*' || file === control.file) && control.tag.includes(tag));
        if (reason < 0) return `${at}\n  names no setting, and NO_SETTING has no reason for it`;
        used.add(reason);
        return null;
    }
    if (control.bound && Object.hasOwn(FROM_THE_BRIDGE, control.key)) return null;
    // A template literal is held as the shape it makes: what a machine or a loop fills in is a `*`.
    const shape = control.bound ? /^`([^`]*)`$/.exec(control.key)?.[1]?.replace(/\$\{[^}]*\}/g, '*') : control.key;
    if (shape === undefined) return `${at}\n  its key is an expression that FROM_THE_BRIDGE does not know`;
    if (listed.has(shape)) return null;
    const like = new RegExp(`^${shape.split('*').map((part) => part.replace(/[.\\+?^$()[\]{}|]/g, '\\$&')).join('[^.]+')}$`);
    return shape.includes('*') && [...listed].some((key) => like.test(key)) ? null : `${at}\n  no list has the setting ${shape}`;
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
        const used = new Set<number>();
        assert.deepEqual(all.flatMap((control) => fault(control, LISTED, used) ?? []), []);
        assert.deepEqual(NO_SETTING.filter((_, index) => !used.has(index)), [], 'a reason that no control needs any more');
    });

    test('and every setting that a browser keeps has a control there', () => {
        const drawn = all.flatMap(({ key, bound }) => (key ? [bound ? key.replace(/^`|`$/g, '').replace(/\$\{[^}]*\}/g, '*') : key] : []));
        const missing = Object.keys(BROWSER_SETTINGS).filter(
            (key) => !drawn.some((shape) => shape === `browser.${key}` || (shape.endsWith('*') && `browser.${key}`.startsWith(shape.slice(0, -1))))
        );
        assert.deepEqual(missing, []);
    });
});

describe('a planted control', () => {
    const planted = (tag: string, listed: ReadonlySet<string> = LISTED): string | null => {
        const [control] = controls_of('settings/Planted.vue', `<template><div v-if="on">${tag}</div></template>`);
        return fault(control!, listed, new Set());
    };

    test('that names nothing fails, whatever it is drawn with', () => {
        for (const tag of [
            '<input type="checkbox" />', '<select><option>a</option></select>', '<textarea />', '<button>Lamp</button>', '<div role="switch" />',
            '<SettingSwitch :on="lamp" label="Lamp" />', '<SettingChoice name="lamp" />', '<p contenteditable />',
        ]) assert.match(planted(tag) ?? '', /names no setting/, tag);
    });

    test('of a setting that no list has fails', () => {
        assert.match(planted('<SettingSwitch data-setting="lamp" />') ?? '', /no list has the setting lamp/);
        assert.match(planted('<input :data-setting="`shelf.${row.id}.lamp`" />') ?? '', /no list has the setting shelf\.\*\.lamp/);
        assert.match(planted('<input :data-setting="some.key" />') ?? '', /does not know/);
    });

    test('of a browser’s setting whose entry was taken out fails', () => {
        const tag = '<select data-setting="browser.density" />';
        assert.equal(planted(tag), null);
        assert.match(planted(tag, new Set([...LISTED].filter((key) => key !== 'browser.density'))) ?? '', /no list has the setting browser\.density/);
    });
});
