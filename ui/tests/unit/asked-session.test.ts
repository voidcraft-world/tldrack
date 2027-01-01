/** What is known of the session that the rack's address asks for, list by list (`src/agent-rack/asked-session.ts`). */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { create_asked_session } from '../../src/agent-rack/asked-session.ts';

const NONE = { running: [], starting: [] };
const up = (session: string) => ({ running: [{ session }], starting: [] });
const made = (session: string) => ({ running: [], starting: [session] });

function asking(session = 'vc-2') {
    const asked = create_asked_session();
    asked.ask({ session });
    return { ...asked, state: () => asked.view()?.state };
}

test('nobody asks: nothing is found, said or read again', () => {
    const asked = create_asked_session();
    assert.equal(asked.observe(up('vc-2')), null);
    assert.equal(asked.view(), undefined);
    assert.equal(asked.unsettled(), false);
});

test('one list without it settles nothing, and a second does', () => {
    const asked = asking();
    assert.equal(asked.unsettled(), false, 'no list yet');
    asked.observe(NONE);
    assert.deepEqual([asked.state(), asked.unsettled()], ['looking', true]);
    asked.observe(NONE);
    assert.deepEqual([asked.state(), asked.unsettled()], ['ended', false]);
});

test('one that is still being made is waited for, and opened when it is up', () => {
    const asked = asking();
    for (let i = 0; i < 4; i++) assert.equal(asked.observe(made('vc-2')), null);
    assert.equal(asked.state(), 'starting');
    assert.equal(asked.observe(up('vc-2')), 'vc-2');
});

test('one that was being made and never came is ended', () => {
    const asked = asking();
    asked.observe(made('vc-2'));
    asked.observe(NONE);
    asked.observe(NONE);
    assert.equal(asked.state(), 'ended');
});

test('once it was called ended, one that starts under its name is another until somebody says otherwise', () => {
    const asked = asking();
    asked.observe(NONE);
    asked.observe(NONE);
    asked.observe(made('vc-2'));
    assert.equal(asked.state(), 'ended');
    assert.equal(asked.observe(up('vc-2')), null);
    assert.equal(asked.state(), 'later');
    asked.observe(NONE);
    assert.equal(asked.state(), 'ended');
});

test('asking again starts over, and dropping it ends it', () => {
    const asked = asking();
    asked.observe(NONE);
    asked.observe(NONE);
    asked.ask({ session: 'vc-3' });
    assert.deepEqual(asked.view(), { session: 'vc-3', state: 'looking' });
    assert.equal(asked.observe(up('vc-3')), 'vc-3');
    asked.drop();
    assert.equal(asked.view(), undefined);
});
