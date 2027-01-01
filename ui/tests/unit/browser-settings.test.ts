import assert from 'node:assert/strict';
import { beforeEach, describe, test } from 'node:test';

import { setting_browser_report_schema } from '@tldrack/schemas/settings.ts';

import {
    BROWSER_SETTINGS,
    apply_browser_lines,
    browser_client,
    browser_device,
    browser_settings,
    type BrowserEntry,
    type BrowserKey,
} from '../../src/settings/browser-settings.ts';

const store = new Map<string, string>();
let full = false;
globalThis.localStorage = {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => {
        if (full) throw new Error('quota');
        store.set(key, value);
    },
    removeItem: (key: string) => void store.delete(key),
} as unknown as Storage;

const entries = Object.entries(BROWSER_SETTINGS) as [BrowserKey, BrowserEntry][];

/** Another value than the one it holds. */
function other(entry: BrowserEntry): string | number | boolean {
    const now = entry.read();
    if (entry.kind === 'switch') return !now;
    if (entry.kind === 'number') return now === entry.max ? entry.min! : entry.max!;
    return entry.choices!().find((choice) => choice.value !== now)!.value!;
}

beforeEach(() => {
    store.clear();
    full = false;
});

describe('each setting, through its own parser and writer', () => {
    for (const [key, entry] of entries) {
        test(`${key} starts at its default, takes another value, and goes back`, () => {
            const before = entry.read();
            assert.equal(before, entry.default);
            const asked = other(entry);
            assert.deepEqual(apply_browser_lines([{ key, seen: before, asked }]), [{ key, ok: true, note: null }]);
            assert.equal(entry.read(), asked);
            assert.deepEqual([...store.keys()], [entry.storage_key], 'one key of storage, the one that its owner reads');
            assert.deepEqual(apply_browser_lines([{ key, seen: asked, asked: before }]), [{ key, ok: true, note: null }]);
            assert.equal(entry.read(), before);
        });
    }
});

test('the report is one that the bridge takes, and every sentence of it is one plain line', () => {
    const settings = browser_settings();
    assert.equal(settings.length, entries.length);
    setting_browser_report_schema.parse({ op: 'report', client: browser_client(), device: browser_device(''), settings });
    for (const { does, title } of settings) assert.match(`${title} ${does}`, /^[^\n\r\t]+$/);
});

test('a typeface that no menu has is listed as it is, and one that is no plain line is left out', () => {
    const typeface = BROWSER_SETTINGS.terminal_typeface;
    const stored = (font_family: string) => store.set(typeface.storage_key, JSON.stringify({ font_family }));
    stored('Invented Mono, monospace');
    const listed = browser_settings().find((setting) => setting.key === 'terminal_typeface');
    assert.equal(listed?.value, 'Invented Mono, monospace');
    assert.ok(listed?.choices?.some((choice) => choice.value === listed.value));
    stored('Invented\u0007Mono');
    assert.equal(
        browser_settings().some((setting) => setting.key === 'terminal_typeface'),
        false
    );
});

describe('applying several lines', () => {
    const fx = BROWSER_SETTINGS.terminal_fx;
    const glow = BROWSER_SETTINGS.terminal_fx_glow;

    test('a preset and a level of it: the preset first, whatever the order asked', () => {
        const seen = glow.read();
        const [level, preset] = apply_browser_lines([
            { key: 'terminal_fx_glow', seen, asked: 33 },
            { key: 'terminal_fx', seen: fx.read(), asked: 'custom' },
        ]);
        assert.deepEqual([level!.ok, preset!.ok], [true, true]);
        assert.deepEqual([fx.read(), glow.read()], ['custom', 33]);
    });

    test('a level makes the preset Custom, and a preset that it undid says so', () => {
        const results = apply_browser_lines([
            { key: 'terminal_fx', seen: fx.read(), asked: 'retro' },
            { key: 'terminal_fx_glow', seen: glow.read(), asked: 33 },
        ]);
        assert.deepEqual(results, [
            { key: 'terminal_fx', ok: false, note: 'another line of this request changed it again' },
            { key: 'terminal_fx_glow', ok: true, note: null },
        ]);
    });

    test('one that moved since, one that is not offered and one that is unknown are left alone, and the rest is applied', () => {
        const results = apply_browser_lines([
            { key: 'density', seen: 'compact', asked: 'comfortable' },
            { key: 'motion', seen: BROWSER_SETTINGS.motion.read(), asked: !BROWSER_SETTINGS.motion.read() },
            { key: 'terminal_font_size', seen: BROWSER_SETTINGS.terminal_font_size.read(), asked: 4_000 },
            { key: 'no_such', seen: 1, asked: 2 },
        ]);
        assert.deepEqual(
            results.map(({ key, ok, note }) => [key, ok, note]),
            [
                ['density', false, 'it was compact when asked and is dense now'],
                ['motion', true, null],
                ['terminal_font_size', false, 'this browser does not offer that value'],
                ['no_such', false, 'this browser has no such setting'],
            ]
        );
        assert.equal(BROWSER_SETTINGS.density.read(), 'dense');
    });

    test('a browser that stores nothing says so for each', () => {
        full = true;
        for (const [key, entry] of entries) {
            const [result] = apply_browser_lines([{ key, seen: entry.read(), asked: other(entry) }]);
            assert.deepEqual(result, { key, ok: false, note: 'this browser did not store it' });
        }
    });

    test('the page that wrote hears of it as every other tab does', () => {
        const heard: [string, string | null][] = [];
        const page = globalThis as { window?: unknown; StorageEvent?: unknown };
        page.StorageEvent = class {
            constructor(_type: string, init: { key: string; newValue: string | null }) {
                heard.push([init.key, init.newValue]);
            }
        };
        page.window = { dispatchEvent: () => true };
        try {
            apply_browser_lines([
                { key: 'density', seen: 'dense', asked: 'compact' },
                { key: 'motion', seen: BROWSER_SETTINGS.motion.read(), asked: !BROWSER_SETTINGS.motion.read() },
            ]);
        } finally {
            delete page.window;
            delete page.StorageEvent;
        }
        assert.deepEqual(heard.map(([key]) => key).sort(), [
            BROWSER_SETTINGS.density.storage_key,
            BROWSER_SETTINGS.motion.storage_key,
        ].sort());
        for (const [key, value] of heard) assert.equal(value, store.get(key));
    });
});

test('the id of a browser is made once and kept; one that keeps nothing has none', () => {
    const made = browser_client();
    assert.match(made ?? '', /^[0-9a-f]{32}$/);
    assert.equal(browser_client(), made);
    store.clear();
    full = true;
    assert.equal(browser_client(), null);
});

test('a browser is named by its kind and machine', () => {
    const chrome = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36';
    const phone = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
    assert.equal(browser_device(chrome), 'Chrome on a Mac');
    assert.equal(browser_device(`${chrome} Edg/140.0.0.0`), 'Edge on a Mac');
    assert.equal(browser_device(phone), 'Safari on an iPhone');
    assert.equal(browser_device(''), 'A browser');
});

test('the layout falls back to its default when the browser blocks even reads', t => {
    t.mock.method(globalThis.localStorage, 'getItem', () => { throw new Error('storage denied'); });
    assert.equal(BROWSER_SETTINGS.density.read(), BROWSER_SETTINGS.density.default);
});
