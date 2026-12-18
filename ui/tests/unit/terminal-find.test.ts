import test from 'node:test';
import assert from 'node:assert/strict';
import { create_terminal_find, PENDING_MS } from '../../src/agent-rack/terminal-find.ts';
import { MESSAGE_TERMINAL_FIND } from '../../src/events/messages.ts';

function harness() {
    const posts: unknown[][] = [];
    const state = { now: 1000, framed: true };
    const find = create_terminal_find({
        frame: () => (state.framed ? { postMessage: (...args: unknown[]) => void posts.push(args) } : null),
        now: () => state.now,
    });
    return { posts, state, find };
}

test('a find is posted at once and again on every load, with its session', () => {
    const { posts, find } = harness();
    find.deliver();
    assert.equal(posts.length, 0, 'a load with nothing asked posts nothing');
    find.ask('build', 'Pull main');
    const message = { type: MESSAGE_TERMINAL_FIND, session: 'build', text: 'Pull main' };
    assert.deepEqual(posts, [[message, '*']]);
    find.deliver();
    assert.deepEqual(posts, [[message, '*'], [message, '*']]);
});

test('a newer find replaces the one waiting', () => {
    const { posts, find } = harness();
    find.ask('build', 'Pull main');
    find.ask('review', 'Check the login flow');
    find.deliver();
    assert.deepEqual((posts.at(-1)![0] as { session: string }).session, 'review');
});

test('a find outlives a missing frame and not its wait', () => {
    const { posts, state, find } = harness();
    state.framed = false;
    find.ask('build', 'Pull main');
    assert.equal(posts.length, 0);
    state.framed = true;
    state.now += PENDING_MS;
    find.deliver();
    assert.equal(posts.length, 1);
    state.now += 1;
    find.deliver();
    find.deliver();
    assert.equal(posts.length, 1, 'a load long after the press marks nothing');
});
