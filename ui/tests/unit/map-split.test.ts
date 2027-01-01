import assert from 'node:assert/strict';
import test from 'node:test';
import { SPLIT_STORAGE_KEY } from '../../src/agent-rack/rack-window-geometry.ts';
import { RACK_PREFS_KEY } from '../../src/config/rack-prefs.ts';
import { read_width, save_width, split_grip } from '../../src/project-map/split.ts';

test('the width respects both floors and an absolute ceiling across screen sizes', () => {
    for (const width of [NaN, Infinity, 0, 390, 950]) {
        assert.deepEqual(split_grip(width, null), { min: 240, now: 240, max: 240 });
    }
    assert.deepEqual(split_grip(1000, 500), { min: 240, now: 288, max: 288 });
    assert.deepEqual(split_grip(1100.8, 0), { min: 240, now: 240, max: 388 });
    assert.deepEqual(split_grip(1440, NaN), { min: 240, now: 312, max: 520 });
    assert.equal(split_grip(1440, 340.6).now, 341);
    assert.deepEqual(split_grip(10000, 9900), { min: 240, now: 520, max: 520 });
});

test('restore only a valid width, leaving rack geometry and office preferences alone', (t) => {
    const office = JSON.stringify({ office: false, office_quality: 'light' });
    const initial = new Map([
        [RACK_PREFS_KEY, office],
        [SPLIT_STORAGE_KEY, '613'],
    ]);
    const storage = new Map(initial);
    const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
    t.after(() => {
        if (previous) Object.defineProperty(globalThis, 'localStorage', previous);
        else Reflect.deleteProperty(globalThis, 'localStorage');
    });
    Object.defineProperty(globalThis, 'localStorage', {
        configurable: true,
        value: {
            getItem: (key: string) => storage.get(key) ?? null,
            setItem: (key: string, value: string) => storage.set(key, value),
            removeItem: (key: string) => storage.delete(key),
        },
    });
    assert.equal(read_width(), null);
    save_width(480);
    assert.equal(split_grip(1024, read_width()).now, 312);
    assert.equal(split_grip(1440, read_width()).now, 480);
    const key = [...storage.keys()].find((key) => !initial.has(key))!;
    for (const raw of ['', ' ', 'oops', '-1', 'Infinity', '0', '99px']) {
        storage.set(key, raw);
        assert.equal(read_width(), null);
    }
    save_width(null);
    assert.deepEqual(storage, initial);
    Object.defineProperty(globalThis, 'localStorage', {
        configurable: true,
        get() {
            throw new Error('Denied');
        },
    });
    assert.equal(read_width(), null);
    save_width(320);
    save_width(null);
});
