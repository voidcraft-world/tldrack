import assert from 'node:assert/strict';
import test from 'node:test';
import { fx_active, fx_levels, fx_signal, load_fx, parse_fx, save_fx, with_fx_level } from '../../src/engine/terminal/terminal-fx.ts';

test('Native and zero intensity cost no overlay. Corrupt storage selects safe defaults', () => {
    for (const raw of [null, '', 'null', '{}', '{"preset":"__proto__"}', '{"preset":"constructor"}']) {
        assert.equal(fx_active(parse_fx(raw)), false);
    }
    const options = parse_fx('{"preset":"custom","intensity":120,"custom":{"heat":-1,"scan":23.5,"glow":"100"}}');
    assert.equal(options.intensity, 100);
    assert.equal(options.custom.heat, 0);
    assert.equal(options.custom.scan, 24);
    assert.equal(options.custom.glow, 0);
    assert.equal(fx_active(options), true);
    assert.equal(fx_active({ ...options, intensity: 0 }), false);
    assert.equal(fx_levels({ ...options, preset: 'retro' }).scan, 86);
    assert.equal(fx_levels(options).scan, 24);
});

test('context pressure uses percent consumed, and missing readings stay clear', () => {
    const row = { session: 'a', live: true, state: 'busy' as const };
    const pressure = (context_left?: number) => fx_signal({ ...row, context_left }).pressure;
    assert.deepEqual([undefined, 51, 50, 25, 10, 0].map(pressure), [null, null, '#42dafa', '#ffb344', '#ff435a', '#ff435a']);
    assert.equal(fx_signal(row).pulse, 'thinking');
    assert.equal(fx_signal({ ...row, waiting_decisions: 1 }).pulse, 'waiting');
    assert.equal(fx_signal({ ...row, activity: { zone: 'tests', tool: null, detail: null } }).pulse, 'tests');
    assert.equal(fx_signal({ ...row, exited: { code: 1 } }).pulse, 'error');
    assert.equal(fx_signal({ ...row, exited: { code: 0 } }).pulse, 'done');
    assert.equal(fx_signal().speed, 0);
});

test('a manual change preserves the other levels across reloads and storage denial falls back to native', t => {
    const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
    t.after(() => {
        if (original) Object.defineProperty(globalThis, 'localStorage', original);
        else Reflect.deleteProperty(globalThis, 'localStorage');
    });
    const data = new Map<string, string>();
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
        getItem: data.get.bind(data), setItem: data.set.bind(data),
    } });
    const before = load_fx();
    const custom = with_fx_level(before, 'scan', 42);
    assert.equal(save_fx(custom), true);
    assert.deepEqual(fx_levels(load_fx()), { ...fx_levels(before), scan: 42 });
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() { throw new Error('blocked'); } });
    assert.equal(save_fx(custom), false);
    assert.deepEqual(load_fx(), parse_fx(null));
});
