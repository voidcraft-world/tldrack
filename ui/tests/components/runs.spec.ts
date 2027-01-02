import { readFileSync } from 'node:fs';
import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { script_runs_reply_schema, script_run_trace_reply_schema } from '@tldrack/schemas/script-runs.ts';
import ScriptRunsBar from '../../src/agent-rack/ScriptRunsBar.vue';
import ScriptRunTimeline from '../../src/agent-rack/ScriptRunTimeline.vue';
import SessionInspector from '../../src/agent-rack/SessionInspector.vue';
import { row_action, type ScriptRunDetail, type ScriptRunsView } from '../../src/agent-rack/script-runs-client.ts';
import { ring_head } from '../../src/agent-rack/script-run-timeline.ts';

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

test('inspection switches between a live session, a replay and a failed read without keeping stale evidence', async () => {
    HTMLDialogElement.prototype.showModal = vi.fn();
    HTMLDialogElement.prototype.close = vi.fn();
    HTMLElement.prototype.scrollTo = vi.fn();
    const reading = {
        session: 'first', state: 'busy', reason: 'Working', recording: true, instructions: [{ reason: 'Path match', count: 2 }],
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
    expect(view.text()).toContain('Path match');
    expect(view.get('select').text()).toContain('archived (ended)');
    await view.get('.incident').trigger('click');
    await flushPromises();
    expect(String(request.mock.calls[1][0])).toContain('incident=old');
    expect(view.text()).not.toContain('Path match');
    expect(view.get('.replay [role=status]').text()).toBe('Decisions differ');
    await view.get('select').setValue('ended');
    await flushPromises();
    expect(String(request.mock.calls[2][0])).toContain('session=ended');
    expect(view.get('[role=alert]').text()).toBe('Expired');
    expect(view.find('.replay').exists()).toBe(false);
    view.unmount();
    expect(request.mock.calls[2][1]?.signal?.aborted).toBe(true);
});
