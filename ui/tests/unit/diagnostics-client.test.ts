import assert from 'node:assert/strict';
import test from 'node:test';
import { read_inspection } from '../../src/agent-rack/diagnostics-client.ts';

const origin = 'https://rack.example:8443';
const signal = new AbortController().signal;
const reading = {
    session: 'alpha', state: 'background', reason: 'One work process is still active.',
    frames: [{ label: 'Worker', detail: 'alpha' }], evidence: [{ label: 'Index', value: 'idle' }],
    recording: true, incidents: [{ id: 'record', at: 4500, kind: 'No progress' }],
};
const replay = { recorded: 'stuck', computed: 'stuck', match: true };

test('inspection is read-only and ignores unknown fields', async () => {
    const result = await read_inspection(origin, { session: 'alpha' }, signal, async (input, init) => {
        assert.equal(String(input), origin + '/diagnostics?session=alpha');
        assert.equal(init?.method ?? 'GET', 'GET');
        assert.equal(init?.cache, 'no-store');
        return Response.json({ ...reading, extra: 'discard' });
    });
    assert.deepEqual(result, reading);
});

test('replay reads a single incident even when a name has changed', async () => {
    const result = await read_inspection(origin, { incident: 'one&session=beta' }, signal, async input => {
        assert.equal(String(input), origin + '/diagnostics?incident=one%26session%3Dbeta');
        return Response.json({ ...reading, replay });
    });
    assert.deepEqual(result.replay, replay);
});

test('rejects malformed or mixed live and replay responses', async () => {
    for (const changes of [{ session: 'beta' }, { replay }, { frames: [{}] }, { evidence: [false] },
        { incidents: [{ ...reading.incidents[0], at: 'now' }] }, { recording: 1 }]) {
        await assert.rejects(read_inspection(origin, { session: 'alpha' }, signal,
            async () => Response.json({ ...reading, ...changes })), /unexpected/);
    }
    await assert.rejects(read_inspection(origin, { incident: 'record' }, signal, async () => Response.json(reading)), /unexpected/);
});

test('an expired incident gives the operator the bridge error', async () => {
    await assert.rejects(read_inspection(origin, { incident: 'record' }, signal,
        async () => Response.json({ error: 'Expired' }, { status: 404 })), /Expired/);
});

test('network failures and non-JSON responses stay readable', async () => {
    await assert.rejects(read_inspection(origin, { session: 'alpha' }, signal,
        async () => { throw new Error('failed'); }), /Could not reach/);
    await assert.rejects(read_inspection(origin, { session: 'alpha' }, signal,
        async () => new Response('', { status: 503 })), /503/);
});
