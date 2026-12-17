import test from 'node:test';
import assert from 'node:assert/strict';
import { fork_eligible, fork_offers, lead_launch_value } from '../../src/agent-rack/launch-fork.ts';
import { parse_lead_launch_request } from '../../src/agent-rack/lead-client.ts';

test('installed Claude and Codex profiles offer all three choices, independent of profile id', () => {
    for (const kind of ['claude', 'codex', 'shell', 'antigravity']) {
        assert.equal(fork_eligible({ kind, cli_found: true }), kind === 'claude' || kind === 'codex');
        assert.equal(fork_eligible({ kind, cli_found: false }), false);
    }
    assert.deepEqual(parse_lead_launch_request(lead_launch_value('custom-cx', true)), { profile: 'custom-cx', runner_trial: true });
});

const ALL = { lead_available: true, runner_on: true, eligible: true };

test('COORDINATOR+RUNNER is offered only where both COORDINATOR and RUNNER are', () => {
    assert.deepEqual(fork_offers(ALL), { lead: true, runner: true, lead_runner: true });
    // The runner switched off: COORDINATOR stays, and nothing of the trial is drawn.
    assert.deepEqual(fork_offers({ ...ALL, runner_on: false }), { lead: true, runner: false, lead_runner: false });
    // A bridge that cannot launch a COORDINATOR: RUNNER stays a plain session's choice.
    assert.deepEqual(fork_offers({ ...ALL, lead_available: false }), { lead: false, runner: true, lead_runner: false });
    // SHELL or an account with no CLI.
    assert.deepEqual(fork_offers({ ...ALL, eligible: false }), { lead: false, runner: false, lead_runner: false });
});

test('the lead action carries the opt-in only when asked, and every hop reads it back the same', () => {
    assert.equal(lead_launch_value('auto', false), '{"profile":"auto"}');
    assert.equal(lead_launch_value('claude-a', true), '{"profile":"claude-a","runner_trial":true}');
    assert.deepEqual(parse_lead_launch_request(lead_launch_value('auto', true)), { profile: 'auto', runner_trial: true });
    assert.deepEqual(parse_lead_launch_request(lead_launch_value('auto', false)), { profile: 'auto' });
});

test('the opt-in is only ever true: anything else refuses the whole request', () => {
    for (const value of [false, 'true', 1, null, {}]) {
        assert.equal(parse_lead_launch_request(JSON.stringify({ profile: 'auto', runner_trial: value })), null, String(value));
    }
    // A RESUME may carry it: the bridge refuses one that asks for the other arm (lead/runs.py § THE SCRIPT RUNNER TRIAL).
    assert.deepEqual(
        parse_lead_launch_request('{"profile":"auto","resume":"R7","runner_trial":true}'),
        { profile: 'auto', resume: 'R7', runner_trial: true },
    );
});
