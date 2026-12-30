/** When the 3D view may start (`terminal-first.ts`): once, after the terminal or when there is none, and never after the page left. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ATTACHED_BEAT_MS, CAP_MS, create_terminal_first } from '../../src/agent-rack/terminal-first.ts';

function harness() {
    let now = 0;
    let due = 0;
    const live = new Map<object, { at: number; fn: () => void }>();
    const idle: (() => void)[] = [];
    const first = create_terminal_first({
        on_due: () => (due += 1),
        when_idle: (run) => void idle.push(run),
        timers: {
            set: (fn, ms) => {
                const handle = {};
                live.set(handle, { at: now + ms, fn });
                return handle;
            },
            clear: (handle) => void live.delete(handle as object),
        },
    });
    return {
        first,
        due: () => due,
        pending: () => live.size,
        advance: (ms: number) => {
            now += ms;
            for (const [handle, { at, fn }] of live) if (at <= now && live.delete(handle)) fn();
        },
        rest: () => idle.splice(0).forEach((run) => run()),
    };
}

test('an attached terminal is given a beat, and then the page has to be idle', () => {
    const { first, due, advance, rest, pending } = harness();
    first.attached();
    rest();
    assert.equal(due(), 0, 'before the beat');
    advance(ATTACHED_BEAT_MS);
    assert.equal(due(), 0, 'before an idle moment');
    rest();
    assert.equal(due(), 1);
    assert.equal(pending(), 0, 'the cap is gone');
});

test('it is due once, whatever is said after or twice', () => {
    const { first, due, advance, rest } = harness();
    first.attached();
    first.attached();
    first.no_terminal();
    rest();
    assert.equal(due(), 1);
    advance(CAP_MS);
    first.attached();
    first.no_terminal();
    advance(CAP_MS);
    rest();
    assert.equal(due(), 1);
});

test('a rack with no session waits for an idle moment and no terminal', () => {
    const { first, due, rest } = harness();
    first.no_terminal();
    assert.equal(due(), 0);
    rest();
    assert.equal(due(), 1);
});

test('a terminal that never says it is attached holds it for the cap and no longer', () => {
    const { due, advance } = harness();
    advance(CAP_MS - 1);
    assert.equal(due(), 0);
    advance(1);
    assert.equal(due(), 1);
});

test('a page that left is never told', () => {
    const { first, due, advance, rest, pending } = harness();
    first.attached();
    advance(ATTACHED_BEAT_MS);
    first.dispose();
    rest();
    advance(CAP_MS);
    first.attached();
    first.no_terminal();
    rest();
    assert.deepEqual([due(), pending()], [0, 0]);
});
