/**
 * TRIAL (`trial-arms-client.ts`): the comparison read defensively (a missing figure stays missing), and the gates:
 * the runner switch first, then the folded head, so a rack with the runner off, or a folded section, sends no
 * `/ledger/trial-arms` request at all; a late answer is dropped. The owner runs against a fake bridge, so every
 * request it sends is counted.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
    TRIAL_ARMS_ROUTE,
    create_trial_arms_owner,
    fetch_trial_arms,
    parse_trial_action,
    parse_trial_report,
} from '../../src/agent-rack/trial-arms-client.ts';
import type { FetchImpl } from '../../src/agent-rack/worktree-client.ts';
import { build_rack_payload } from '../../src/engine/terminal/rack-view.ts';

const BRIDGE = 'http://rack.test:7682';
const base_url = (path: string): string => `${BRIDGE}${path}`;

/** One arm as `bridge/tldrack/ledger/trial_arms.py` `_arm` writes it. */
function wire_arm(extra: Record<string, unknown> = {}): Record<string, unknown> {
    return {
        conversations: 2,
        by_cohort: { lead: 1, worker: 0, plain: 1 },
        outside_sample: 1,
        ids_not_in_ledger: 0,
        ids_outside_window: 0,
        transcripts_missing: 0,
        files_by_origin: { source: 3 },
        rack: {
            observed_bytes: 1000,
            calls: 6,
            calls_cli: 5,
            calls_http: 1,
            matched: 5,
            unmatched: 1,
            coverage: 5 / 6,
            mixed_calls: 0,
            background: 0,
            deferred_unseen: 0,
            rack_bytes: { lower: 80, estimate: 90, upper: 100 },
            share: { lower: 0.08, estimate: 0.09, upper: 0.1 },
            median_conversation_share: 0.09,
        },
        turns: 7,
        cost: { costed: 1, missing: 1, partial: 0, usd: 2.5 },
        runner: { conversations: 1, calls: 3 },
        per_conversation: { rack_calls: 3, rack_bytes: 45, turns: 3.5, usd: 2.5 },
        ...extra,
    };
}

function wire_report(extra: Record<string, unknown> = {}): Record<string, unknown> {
    return {
        sample: 'phase2',
        sample_rule: 'every LEAD and worker conversation, and every plain one with at least one rack call',
        trial_start: 1_797_000_000,
        logged_conversations: 4,
        window: { start: 1_796_000_000, end: 1_797_100_000, days: 30 },
        ports: [7681, 7682],
        arms: { on: wire_arm(), off: wire_arm({ runner: { conversations: 0, calls: 0 } }) },
        pre_trial: 3,
        unassigned: 1,
        crossed: 0,
        reconcile: { conversations: 9, accounted: 9, ok: true },
        indexed_at: 1_797_100_100,
        ...extra,
    };
}

function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

test('the comparison is read down to what the section draws', () => {
    const report = parse_trial_report(wire_report());
    assert.ok(report?.arms);
    assert.equal(report.arms.on.share, 0.09);
    assert.deepEqual(report.arms.on.rack_bytes, { lower: 80, estimate: 90, upper: 100 });
    assert.deepEqual(report.arms.on.cost, { costed: 1, missing: 1, partial: 0, usd: 2.5 });
    assert.equal(report.arms.off.runner.calls, 0);
    assert.deepEqual(report.reconcile, { conversations: 9, accounted: 9, ok: true });
});

test('a figure the bridge had none for stays missing, never zero', () => {
    const empty = wire_arm({
        conversations: 0,
        rack: { ...(wire_arm().rack as object), coverage: null, share: { lower: null, estimate: null, upper: null } },
        per_conversation: { rack_calls: null, rack_bytes: null, turns: null, usd: null },
    });
    const report = parse_trial_report(wire_report({ arms: { on: empty, off: wire_arm() } }));
    assert.ok(report?.arms);
    assert.equal(report.arms.on.coverage, null);
    assert.equal(report.arms.on.share, null);
    assert.deepEqual(report.arms.on.per_conversation, { rack_calls: null, rack_bytes: null, turns: null, usd: null });
});

test('an answer missing a count the section draws is not read at all', () => {
    const { turns: _turns, ...no_turns } = wire_arm();
    assert.equal(parse_trial_report(wire_report({ arms: { on: no_turns, off: wire_arm() } })), null);
    assert.equal(parse_trial_report(wire_report({ sample: 'best' })), null);
    assert.equal(parse_trial_report(wire_report({ reconcile: null })), null);
    assert.equal(parse_trial_report([]), null);
    // A ledger with no sessions at all: the bridge says so with no window, and that is a report.
    const bare = parse_trial_report({ sample: 'all', sample_rule: '', trial_start: null, logged_conversations: 0, window: null });
    assert.equal(bare?.arms, null);
    assert.equal(bare?.trial_start, null);
});

test('the action words are a closed set', () => {
    for (const word of ['open', 'close', 'refresh', 'phase2', 'all']) assert.equal(parse_trial_action(word), word);
    for (const word of ['toggle', '', null, 3, { open: true }]) assert.equal(parse_trial_action(word), null);
});

test('the bridge answers are read as on, off, missing or a failure in its own words', async () => {
    const answer = (response: Response | Error): FetchImpl => async () => {
        if (response instanceof Error) throw response;
        return response;
    };
    assert.equal((await fetch_trial_arms(base_url, answer(json(200, wire_report())), 'phase2')).kind, 'ok');
    assert.deepEqual(await fetch_trial_arms(base_url, answer(json(403, { code: 'runner_off' })), 'phase2'), { kind: 'off' });
    assert.deepEqual(await fetch_trial_arms(base_url, answer(json(404, {})), 'phase2'), { kind: 'missing' });
    assert.deepEqual(await fetch_trial_arms(base_url, answer(json(503, { error: 'No conversations indexed yet.' })), 'all'), {
        kind: 'failed',
        error: 'No conversations indexed yet.',
    });
    assert.equal((await fetch_trial_arms(base_url, answer(new Error('down')), 'all')).kind, 'failed');
    assert.equal((await fetch_trial_arms(base_url, answer(json(200, { arms: 'x' })), 'all')).kind, 'failed');
});

/** The owner against a fake bridge. `answers` are handed out in order; each request is held until `release`d. */
function rig(runner_on = true) {
    const state = { runner: runner_on, asked: [] as string[], offs: 0, changes: 0 };
    const pending: { path: string; resolve: (response: Response) => void }[] = [];
    const fetch_impl: FetchImpl = (input) =>
        new Promise((resolve) => {
            const path = String(input).slice(BRIDGE.length);
            state.asked.push(path);
            pending.push({ path, resolve });
        });
    const owner = create_trial_arms_owner({
        base_url,
        fetch_impl,
        on_change: () => {
            state.changes += 1;
        },
        runner_on: () => state.runner,
        on_off: () => {
            state.offs += 1;
        },
    });
    async function release(response: Response): Promise<void> {
        const next = pending.shift();
        assert.ok(next, 'a request was waiting');
        next.resolve(response);
        for (let i = 0; i < 5; i += 1) await Promise.resolve();
        await new Promise((done) => setTimeout(done, 0));
    }
    return { state, owner, release, pending };
}

test('with the runner off there is no section and no request, whatever is pressed', () => {
    const { state, owner } = rig(false);
    assert.equal(owner.view(), undefined);
    for (const press of ['open', 'refresh', 'all']) owner.act(press);
    assert.deepEqual(state.asked, []);
    owner.dispose();
});

test('a folded section asks nothing; opening reads once, and so do a sample change and REFRESH', async () => {
    const { state, owner, release } = rig();
    assert.deepEqual(owner.view(), { open: false, sample: 'phase2', status: 'idle', report: null, error: null });
    owner.act('refresh'); // folded: nothing to refresh
    owner.act('all'); // nor a sample to change
    assert.deepEqual(state.asked, []);

    owner.act('open');
    assert.deepEqual(state.asked, [`${TRIAL_ARMS_ROUTE}?sample=phase2`]);
    assert.equal(owner.view()?.status, 'loading');
    await release(json(200, wire_report()));
    assert.equal(owner.view()?.status, 'ready');
    assert.equal(owner.view()?.report?.arms?.on.conversations, 2);
    owner.act('open'); // already open: no second read
    owner.act('phase2'); // already this sample
    assert.equal(state.asked.length, 1);

    owner.act('all');
    assert.equal(state.asked.at(-1), `${TRIAL_ARMS_ROUTE}?sample=all`);
    await release(json(200, wire_report({ sample: 'all' })));
    owner.act('refresh');
    assert.equal(state.asked.length, 3);
    // A refresh that fails keeps the last report beside the error.
    await release(json(503, { error: 'The trial comparison is being read. Please retry.' }));
    assert.equal(owner.view()?.status, 'failed');
    assert.match(owner.view()?.error ?? '', /being read/);
    assert.equal(owner.view()?.report?.sample, 'all');
    owner.dispose();
});

test('an answer that lands after the section folded, or the page went, changes nothing', async () => {
    const { state, owner, release } = rig();
    owner.act('open');
    owner.act('close');
    await release(json(200, wire_report()));
    assert.deepEqual(owner.view(), { open: false, sample: 'phase2', status: 'idle', report: null, error: null });

    owner.act('open');
    owner.act('all'); // the phase2 answer is now late
    await release(json(200, wire_report()));
    assert.equal(owner.view()?.status, 'loading');
    await release(json(200, wire_report({ sample: 'all' })));
    assert.equal(owner.view()?.report?.sample, 'all');

    owner.act('refresh');
    owner.dispose();
    const before = state.changes;
    await release(json(200, wire_report()));
    assert.equal(state.changes, before);
});

test('the runner going off folds the section, and a 403 asks the page to reread the switch', async () => {
    const { state, owner, release } = rig();
    owner.act('open');
    await release(json(200, wire_report()));
    state.runner = false;
    assert.equal(owner.view(), undefined);
    state.runner = true;
    assert.equal(owner.view()?.open, false, 'switched back on, it starts folded');

    owner.act('open');
    await release(json(403, { code: 'runner_off' }));
    assert.equal(state.offs, 1);
    assert.equal(owner.view()?.open, false);

    owner.act('open');
    await release(json(404, {}));
    assert.equal(owner.view()?.status, 'missing');
    owner.dispose();
});

test('the payload carries the section only when the host has one', () => {
    const view = { open: false, sample: 'phase2' as const, status: 'idle' as const, report: null, error: null };
    const base = { rows: [], focused: null, reachable: true, max_sessions: 10, attached: true };
    assert.equal('trial_arms' in build_rack_payload(base), false);
    assert.deepEqual(build_rack_payload({ ...base, trial_arms: view }).trial_arms, view);
});
