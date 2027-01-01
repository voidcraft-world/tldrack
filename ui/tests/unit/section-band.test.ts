import test from 'node:test';
import assert from 'node:assert/strict';
import { DEFAULT_BAND_SHARE, MAX_BAND_SHARE, MIN_BAND_SHARE, clamp_band_share, parse_band_share, reveal_scroll, band_share, read_band, save_band_share } from '../../src/agent-rack/section-band.ts';

test('a kept share that is no share falls back, and one out of range is held to it', () => {
    for (const raw of [null, '', ' ', 'tall', '-1', '0', '{}', 'NaN']) assert.equal(parse_band_share(raw), DEFAULT_BAND_SHARE, String(raw));
    assert.equal(parse_band_share('62.5'), 62.5);
    assert.equal(parse_band_share('2'), MIN_BAND_SHARE);
    assert.equal(parse_band_share('900'), MAX_BAND_SHARE);
    assert.equal(clamp_band_share(Number.NaN), DEFAULT_BAND_SHARE);
});

test('an opened section is scrolled into view, and its head never past the top', () => {
    const view = { top: 100, bottom: 300 };
    assert.equal(reveal_scroll({ top: 120, bottom: 280 }, view), 0, 'it shows already');
    assert.equal(reveal_scroll({ top: 260, bottom: 340 }, view), 40, 'just enough');
    assert.equal(reveal_scroll({ top: 260, bottom: 900 }, view), 160, 'taller than the band: its head at the top');
    assert.equal(reveal_scroll({ top: 80, bottom: 900 }, view), 0, 'its head is past the top already');
});

test('the section size rounds on disk and remains usable when the browser refuses storage', t => {
    const saved = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
    const prior = band_share.value;
    t.after(() => {
        band_share.value = prior;
        if (saved) Object.defineProperty(globalThis, 'localStorage', saved);
        else Reflect.deleteProperty(globalThis, 'localStorage');
    });
    const storage = new Map<string, string>();
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
        getItem: storage.get.bind(storage), setItem: storage.set.bind(storage),
    } });
    band_share.value = 34.56;
    save_band_share();
    band_share.value = 0;
    read_band();
    assert.equal(band_share.value, 34.6);
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() { throw new Error('blocked'); } });
    band_share.value = 38;
    save_band_share();
    read_band();
    assert.equal(band_share.value, 38);
});
