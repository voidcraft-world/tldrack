import test from 'node:test';
import assert from 'node:assert/strict';
import { parse_session_row, type PortSnapshotRow } from '../../src/engine/terminal/terminal-status-logic.ts';
import { to_rack_session } from '../../src/engine/terminal/rack-view.ts';
import { build_rack_rows } from '../../src/engine/terminal/multi-terminal-layout.ts';
import { PAUSE_CHOICES, parse_pause_value, pause_button_title, pause_known, pause_value, set_pause } from '../../src/agent-rack/pause-client.ts';
import { is_paused_family, is_set_aside, paused_title, until_label } from '../../src/engine/terminal/paused-sessions.ts';
import { relock_local_access, unlock_local_access } from '../../src/engine/terminal/local-network-gate.ts';

function snapshot_row(overrides: Partial<PortSnapshotRow> & { session: string }): PortSnapshotRow {
    return { state: 'free', display: 'free', age_seconds: 1, message: null, title: null, attached: false, live: true, ...overrides };
}

test('parse_session_row keeps a boolean pause and a sane end, and drops anything else', () => {
    assert.equal(parse_session_row({ session: 'a', state: 'free', paused: true })?.paused, true);
    assert.equal(parse_session_row({ session: 'a', state: 'free', paused: 'yes' })?.paused, undefined);
    assert.equal(parse_session_row({ session: 'a', state: 'free' })?.paused, undefined, 'an older bridge sends none');
    assert.equal(parse_session_row({ session: 'a', state: 'free', paused: true, paused_until: 1_900_000_000 })?.paused_until, 1_900_000_000);
    for (const bad of ['soon', -5, 0, Number.NaN, null]) {
        assert.equal(parse_session_row({ session: 'a', state: 'free', paused: true, paused_until: bad })?.paused_until, undefined);
    }
});

test('the pause rides to the rack row, and its absence says the bridge keeps none', () => {
    const rows = build_rack_rows({
        sessions: [
            to_rack_session(snapshot_row({ session: 'a', paused: true, paused_until: 1_900_000_000 })),
            to_rack_session(snapshot_row({ session: 'b', paused: false, paused_until: 1_900_000_000 })),
            to_rack_session(snapshot_row({ session: 'c' })),
        ],
        focused: null,
        max_sessions: 8,
    });
    const by_name = new Map(rows.filter((row) => row.kind === 'session').map((row) => [row.session, row]));
    assert.equal(by_name.get('a')?.paused, true);
    assert.equal(by_name.get('a')?.paused_until, 1_900_000_000);
    assert.equal(by_name.get('b')?.paused_until, undefined, 'an end without a pause is not carried');
    assert.equal(pause_known(by_name.get('b')!), true);
    assert.equal(pause_known(by_name.get('c')!), false, 'no field: draw no control');
});

test('the action carries a state, and its end is worked out from the clock where the call is made', () => {
    const now = 1_800_000_000_000;
    assert.deepEqual(parse_pause_value(pause_value(null), now), { paused: false });
    assert.deepEqual(parse_pause_value(pause_value('hold'), now), { paused: true, until: null });
    assert.deepEqual(parse_pause_value(pause_value('3d'), now), { paused: true, until: 1_800_000_000 + 3 * 86_400 });
    for (const bad of [undefined, null, '', 'toggle', 'on', 1, true, '2d']) assert.equal(parse_pause_value(bad, now), null);
    assert.equal(PAUSE_CHOICES[0].days, null, 'the first choice, and the default, holds until resumed');
});

test('the rule: quiet and paused is set aside; an ask, work or a gone head is not', () => {
    assert.equal(is_set_aside({ live: true, state: 'free', paused: true }), true);
    assert.equal(is_set_aside({ live: true, state: 'done', paused: true }), true, 'an unread ✅ is quiet');
    assert.equal(is_set_aside({ live: false, state: 'free', paused: true }), false);
    for (const state of ['busy', 'attention'] as const) assert.equal(is_set_aside({ live: true, state, paused: true }), false);
    assert.equal(is_set_aside({ live: true, state: 'background', paused: true }), true, 'a job left running is not a turn');
    assert.equal(is_set_aside({ live: true, state: 'free', paused: true, open_work: {} }), false, 'a new ⚠️ is an ask');
    assert.equal(is_set_aside({ live: true, state: 'free', paused: true, open_work: { seen: true } }), true, 'a parked ⚠️ is not');
    assert.equal(is_set_aside({ live: true, state: 'done', paused: true, work_done: { answer: true } }), false);
    assert.equal(is_paused_family([{ state: 'free', paused: true }, { state: 'free' }]), true);
    assert.equal(is_paused_family([{ state: 'free', paused: true, dim: true }]), false);
    assert.equal(is_paused_family([]), false);
});

test('what was on screen at the press no longer asks, and a running turn is still drawn', () => {
    const seen = { live: true, paused: true, pause_seen: true } as const;
    assert.equal(is_set_aside({ ...seen, state: 'free', open_work: {} }), true);
    assert.equal(is_set_aside({ ...seen, state: 'done', work_done: { answer: true } }), true);
    assert.equal(is_set_aside({ ...seen, state: 'attention' }), true);
    assert.equal(is_set_aside({ ...seen, state: 'busy' }), false);
    assert.equal(parse_session_row({ session: 'a', state: 'free', pause_seen: true })?.pause_seen, true);
    assert.equal(parse_session_row({ session: 'a', state: 'free', pause_seen: 'yes' } as never)?.pause_seen, undefined);
    assert.equal(to_rack_session(snapshot_row({ session: 'a', pause_seen: true })).pause_seen, true);
});

test('the words: what a press does, and until when', () => {
    assert.match(pause_button_title(false), /^Pause this session/);
    assert.match(pause_button_title(true), /resume it$/);
    assert.equal(paused_title(undefined), 'Paused until you resume it');
    const now = Date.UTC(2026, 11, 8, 12);
    assert.match(paused_title(now / 1000 + 3 * 86_400, now), /^Paused until \S+ /);
    assert.notEqual(until_label(now / 1000 + 3 * 86_400, now), until_label(now / 1000 + 30 * 86_400, now));
});

test('set_pause posts the session and the wish, and a refusal or a dead bridge is false', async (t) => {
    // A loopback call is refused until this device opened its gate (`local-network-gate.ts`).
    unlock_local_access();
    t.after(relock_local_access);
    const calls: { url: string; body: unknown }[] = [];
    let answer: () => Response = () => new Response('{}', { status: 200 });
    t.mock.method(globalThis, 'fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
        calls.push({ url: String(input), body: JSON.parse(String(init?.body)) });
        return answer();
    });
    const url = (path: string): string => `http://127.0.0.1:7682${path}`;
    assert.equal(await set_pause(url, 'vc-2', { paused: true, until: 1_900_000_000 }), true);
    assert.deepEqual(calls, [{ url: 'http://127.0.0.1:7682/session-pause', body: { session: 'vc-2', paused: true, until: 1_900_000_000 } }]);
    answer = () => new Response('{}', { status: 404 });
    assert.equal(await set_pause(url, 'vc-2', { paused: false }), false, 'an older bridge has no such route');
    answer = () => { throw new TypeError('fetch failed'); };
    assert.equal(await set_pause(url, 'vc-2', { paused: false }), false);
});
