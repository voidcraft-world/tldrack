import test from 'node:test';
import assert from 'node:assert/strict';
import { fork_eligible } from '../../src/agent-rack/launch-fork.ts';
import { parse_lead_launch_request } from '../../src/agent-rack/lead-client.ts';

test('installed Claude and Codex profiles can start a coordinator, whatever their id, and nothing else can', () => {
    for (const kind of ['claude', 'codex', 'shell', 'antigravity']) {
        assert.equal(fork_eligible({ kind, cli_found: true }), kind === 'claude' || kind === 'codex');
        assert.equal(fork_eligible({ kind, cli_found: false }), false);
    }
});

test('a launch names no script runner: what an older page sends of it is dropped, and the coordinator starts', () => {
    assert.deepEqual(parse_lead_launch_request('{"profile":"auto"}'), { profile: 'auto' });
    assert.deepEqual(parse_lead_launch_request('{"profile":"auto","resume":"R7","runner_trial":true}'), { profile: 'auto', resume: 'R7' });
});
