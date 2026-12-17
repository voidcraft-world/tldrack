import { readFileSync } from 'node:fs';
import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { script_runs_reply_schema, script_run_trace_reply_schema } from '@tldrack/schemas/script-runs.ts';
import ScriptRunsBar from '../../src/agent-rack/ScriptRunsBar.vue';
import ScriptRunTimeline from '../../src/agent-rack/ScriptRunTimeline.vue';
import SessionInspector from '../../src/agent-rack/SessionInspector.vue';
import TrialArmsBar from '../../src/agent-rack/TrialArmsBar.vue';
import { row_action, type ScriptRunDetail, type ScriptRunsView } from '../../src/agent-rack/script-runs-client.ts';
import { ring_head } from '../../src/agent-rack/script-run-timeline.ts';
import type { TrialArm, TrialArmsView } from '../../src/agent-rack/trial-arms-client.ts';

const fixture = JSON.parse(readFileSync('../schemas/tests/fixtures/script-run-trace.json', 'utf8'));
const { runs } = script_runs_reply_schema.parse(fixture.list);
const { run, events } = script_run_trace_reply_schema.parse(fixture.trace);
const now_s = run.started_at + run.elapsed_s;
const context = { labels: { 'rs-dev-a': 'First' }, memory_drawn: true };
const detail: ScriptRunDetail = { id: run.id, status: 'ready', run, events, source: { open: false, status: 'idle' } };

afterEach(() => vi.unstubAllGlobals());

test('the live run exposes its deadline, selects its session and opens and closes a single trace', async () => {
    const state: ScriptRunsView = {
        open: true, status: 'ready', head: ring_head(runs, now_s), runs, more: 2, unreadable: 1, row: null,
        clock_offset_s: now_s - Date.now() / 1000,
    };
    const bar = mount(ScriptRunsBar, { props: { ...context, runs: state } });
    expect(bar.findAll('.run__open')).toHaveLength(runs.length);
    expect(bar.find('[aria-label="Elapsed against the deadline"]').exists()).toBe(true);
    await bar.get('button.run__session').trigger('click');
    expect(bar.emitted('select')).toEqual([[run.session]]);
    await bar.get('.run__open').trigger('click');
    expect(bar.emitted('act')).toEqual([[row_action(run.id)]]);
    await bar.setProps({ runs: { ...state, row: detail } });
    await vi.waitFor(() => expect(bar.find('.trace__lane').exists()).toBe(true));
    await bar.get('.run__open').trigger('click');
    await bar.get('.script-runs__more').trigger('click');
    await bar.get('.script-runs__head').trigger('click');
    expect(bar.emitted('act')?.slice(1)).toEqual([['row-close'], ['more'], ['close']]);
    await bar.setProps({ runs: { ...state, open: false, runs: [] } });
    expect(bar.find('.script-runs__list').exists()).toBe(false);
});

test('trace selection toggles, memory links respect visibility and source is shown as plain text', async () => {
    const trace = mount(ScriptRunTimeline, { props: { ...context, detail, now_s } });
    const call = trace.get('.trace__bar');
    await call.trigger('click');
    expect(trace.get('.trace__picked').text()).toBeTruthy();
    await call.trigger('click');
    expect(trace.find('.trace__picked').exists()).toBe(false);
    await trace.get('.touched__key button').trigger('click');
    expect(trace.emitted('open_key')).toEqual([['claims/rs-dev-b']]);
    await trace.get('.trace__source-toggle').trigger('click');
    const source = { open: true, status: 'ready' as const, text: '<b>literal</b>' };
    await trace.setProps({ memory_drawn: false, detail: { ...detail, source } });
    expect(trace.find('.touched__key button').exists()).toBe(false);
    expect(trace.get('.trace__code').text()).toBe(source.text);
    expect(trace.find('.trace__code b').exists()).toBe(false);
    await trace.get('.trace__source-toggle').trigger('click');
    expect(trace.emitted('act')).toEqual([['source-open'], ['source-close']]);
});

test('the trial distinguishes a missing cost from zero and keeps its comparison after refresh fails', async () => {
    const arm: TrialArm = {
        conversations: 1, by_cohort: { lead: 1, worker: 0, plain: 0 }, outside_sample: 0, transcripts_missing: 0,
        ids_not_in_ledger: 0, ids_outside_window: 0, calls: 2, matched: 1, unmatched: 1, coverage: 0.5,
        observed_bytes: 1024, rack_bytes: { lower: 100, estimate: 120, upper: 140 }, share: 0.12, turns: 3,
        cost: { costed: 0, missing: 1, partial: 0, usd: 0 }, runner: { conversations: 1, calls: 2 },
        per_conversation: { rack_calls: 2, rack_bytes: 120, turns: 3, usd: null },
    };
    const off = { ...arm, per_conversation: { ...arm.per_conversation, usd: 0 }, cost: { ...arm.cost, costed: 1, missing: 0 } };
    const trial: TrialArmsView = {
        open: true, sample: 'phase2', status: 'ready', error: null,
        report: {
            sample: 'phase2', sample_rule: 'Active sessions', trial_start: 60, indexed_at: 150,
            logged_conversations: 2, window: { start: 0, end: 120, days: 1 }, arms: { on: arm, off },
            pre_trial: 0, unassigned: 0, crossed: 0, reconcile: { conversations: 3, accounted: 2, ok: false },
        },
    };
    const view = mount(TrialArmsBar, { props: { trial } });
    expect(view.text()).toContain('MISMATCH');
    const cost = view.findAll('tr').find(row => row.text().includes('COST'));
    expect(cost?.text()).toContain('—');
    expect(cost?.text()).toContain('$0.00');
    const [, all, refresh] = view.findAll('.trial__tool');
    await all.trigger('click');
    await refresh.trigger('click');
    expect(view.emitted('act')).toEqual([['all'], ['refresh']]);
    await view.setProps({ trial: { ...trial, status: 'failed', error: 'Offline' } });
    expect(view.get('[role=status]').text()).toContain('Offline');
    expect(view.get('table').text()).toContain('1 UNMATCHED');
});

test('inspection switches between a live session, a replay and a failed read without keeping stale evidence', async () => {
    HTMLDialogElement.prototype.showModal = vi.fn();
    HTMLDialogElement.prototype.close = vi.fn();
    HTMLElement.prototype.scrollTo = vi.fn();
    const reading = {
        session: 'first', state: 'busy', reason: 'Working', recording: true,
        frames: [{ label: 'Worker', detail: 'First' }], evidence: [{ label: 'Index', value: 'idle' }],
        incidents: [{ id: 'old', at: 30, kind: 'Delayed' }], recent_sessions: ['archived'],
    };
    const request = vi.fn<typeof fetch>()
        .mockResolvedValueOnce(Response.json(reading))
        .mockResolvedValueOnce(Response.json({ ...reading, replay: { recorded: 'busy', computed: 'free', match: false } }))
        .mockResolvedValueOnce(Response.json({ error: 'Expired' }, { status: 404 }));
    vi.stubGlobal('fetch', request);
    const view = mount(SessionInspector, { props: {
        origin: 'https://rack.example', initial: 'first', sessions: [{ session: 'first', live: true, state: 'busy' }], ended: ['ended'],
    } });
    await flushPromises();
    expect(view.get('select').text()).toContain('archived (ended)');
    await view.get('.incident').trigger('click');
    await flushPromises();
    expect(String(request.mock.calls[1][0])).toContain('incident=old');
    expect(view.get('.replay [role=status]').text()).toBe('Decisions differ');
    await view.get('select').setValue('ended');
    await flushPromises();
    expect(String(request.mock.calls[2][0])).toContain('session=ended');
    expect(view.get('[role=alert]').text()).toBe('Expired');
    expect(view.find('.replay').exists()).toBe(false);
    view.unmount();
    expect(request.mock.calls[2][1]?.signal?.aborted).toBe(true);
});
