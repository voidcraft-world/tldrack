import test from 'node:test';
import assert from 'node:assert/strict';
import {
    fetch_live_agents,
    parse_live_agents,
} from '../../src/engine/terminal/live-agents-client.ts';

// The row the coordinator ships for this very session, `~`-collapsed and in
// unix SECONDS (`sources.py::session_timestamp_seconds` owns that fact).
const ROW = {
    pid: 2285,
    session_id: '5cc995ba-263f-4de5-8256-fc1da30f9369',
    cwd: '~/code/my-app',
    status: 'idle',
    name: 'fix-login-flow',
    kind: 'interactive',
    updated_at: 1788473406,
};

test('parse_live_agents reads the wire shape', () => {
    const agents = parse_live_agents({ agents: [ROW], count: 1 });
    assert.deepEqual(agents, [ROW]);
});

test('parse_live_agents is null only when there is no agents array', () => {
    // Null means "tmux is the only source", so it must be reserved for a body
    // that is not the document we know — not for an empty rack.
    assert.equal(parse_live_agents(null), null);
    assert.equal(parse_live_agents('nope'), null);
    assert.equal(parse_live_agents({}), null);
    assert.equal(parse_live_agents({ agents: 'busy' }), null);
    assert.deepEqual(parse_live_agents({ agents: [] }), []);
});

test('a row without a real pid is dropped; everything else takes a null', () => {
    const agents = parse_live_agents({
        agents: [
            { pid: 'x', cwd: '~/a' },
            { pid: 0 },
            { pid: -3 },
            { pid: 1.5 },
            null,
            { pid: 7 },
            { pid: 8, cwd: '', name: '', kind: '', updated_at: 'soon', status: 'sleeping' },
        ],
    });
    assert.deepEqual(agents, [
        { pid: 7, session_id: '', cwd: null, status: 'idle', name: null, kind: null, updated_at: null },
        { pid: 8, session_id: '', cwd: null, status: 'idle', name: null, kind: null, updated_at: null },
    ]);
});

test('an unknown status degrades to idle, mirroring the plugin', () => {
    // `sources.py`: `status if status in LIVE_STATUSES else "idle"`. A newer
    // Claude Code writing a fifth word must not blank the agent.
    const [agent] = parse_live_agents({ agents: [{ ...ROW, status: 'thinking' }] }) ?? [];
    assert.equal(agent.status, 'idle');
    const [waiting] = parse_live_agents({ agents: [{ ...ROW, status: 'waiting' }] }) ?? [];
    assert.equal(waiting.status, 'waiting');
});

test('`shell` passes through — idle WITH background work, no longer coerced to idle', () => {
    const [agent] = parse_live_agents({ agents: [{ ...ROW, status: 'shell' }] }) ?? [];
    assert.equal(agent.status, 'shell');
});

test('fetch_live_agents hits the coordinator route and parses the answer', async () => {
    const urls: string[] = [];
    const ok = async (url: string): Promise<Response> => {
        urls.push(url);
        return new Response(JSON.stringify({ agents: [ROW], count: 1 }), { status: 200 });
    };
    const agents = await fetch_live_agents((p) => `http://127.0.0.1:7682${p}`, ok as never);
    assert.deepEqual(urls, ['http://127.0.0.1:7682/plugin/coordinator/live']);
    assert.equal(agents?.length, 1);
});

test('fetch_live_agents returns null for an absent plugin, a network failure, or bad JSON', async () => {
    const not_found = async (): Promise<Response> => new Response('{"error":"?"}', { status: 404 });
    assert.equal(await fetch_live_agents((p) => p, not_found as never), null);
    const boom = async (): Promise<Response> => { throw new Error('offline'); };
    assert.equal(await fetch_live_agents((p) => p, boom as never), null);
    const garbage = async (): Promise<Response> => new Response('not json', { status: 200 });
    assert.equal(await fetch_live_agents((p) => p, garbage as never), null);
});
