import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { PLAYBOOK_LINE_MAX } from '@tldrack/schemas/playbooks';
import { VueFlow } from '@vue-flow/core';
import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { answer_focus } from '../../src/agent-rack/rack-focus.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import PlaybookBoard from '../../src/playbooks/PlaybookBoard.vue';
import { UPDATE, playbooks_bridge } from '../playbooks-bridge.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn(), local_event_source: () => null }));
afterEach(() => vi.unstubAllGlobals());
let id = 0;
async function running(artifact?: string) {
    vi.stubGlobal('ResizeObserver', class {
        observe() {}
        unobserve() {}
        disconnect() {}
    });
    const origin = `http://run-${++id}.test:7682`;
    set_bridge_origin(origin);
    const bridge = playbooks_bridge();
    const body = structuredClone(UPDATE);
    const work = body.steps[0]!;
    if (artifact && work.kind === 'agent') work.artifact = artifact;
    const run = bridge.start(bridge.write(body).id);
    const killed: string[] = [];
    vi.mocked(local_fetch).mockImplementation(async (input, init) => {
        const url = new URL(String(input));
        if (url.pathname === '/kill-session') {
            expect(init?.method).toBe('POST');
            expect(new Headers(init?.headers).get('X-VC-Decision-Secret')).toBe('a'.repeat(64));
            killed.push(url.searchParams.get('session')!);
            return Response.json({ ok: true, killed: true });
        }
        return bridge.fetch(input, init);
    });
    const page = mount(PlaybookBoard, { attachTo: document.body });
    await flushPromises();
    await vi.waitFor(() => expect(page.findAll('.step.live')).toHaveLength(3), { timeout: 4000 });
    const button = (text: string) => page.findAll('button').find((item) => item.text() === text)!;
    const read = async () => {
        document.dispatchEvent(new Event('visibilitychange'));
        await flushPromises();
        await flushPromises();
    };
    const click = async (text: string) => {
        await button(text).trigger('click');
        await flushPromises();
    };
    return { page, run, bridge, click, read, killed, origin };
}

test('a missing output holds the producer and its exact link survives in history', async () => {
    const { page, run, bridge, read, click, origin } = await running('Before and after');
    bridge.move(run, 'fern', { state: 'running', needs: 'stopped' });
    await read();
    expect(page.get('.outputs .artifact').text()).toContain('Missing');
    expect(page.get('.details').text()).toContain('SKIP');
    expect(page.get('.details').text()).not.toContain('DONE');
    expect(page.find('.details .result').exists()).toBe(false);
    const delivery = { key: '17-1234', id: 'a'.repeat(24), revision: 'b'.repeat(64) };
    bridge.move(run, 'fern', { state: 'done', delivery });
    run.steps[0].session!.name = null;
    await read();
    const url = origin + '/plugin/agent-canvas/artifact?key=17-1234&id=' + delivery.id + '&revision=' + delivery.revision;
    expect(page.get('.outputs a.artifact').attributes('href')).toBe(url);
    expect(page.get('.vue-flow__node a.artifact').attributes('href')).toBe(url);
    for (const step of ['moss', 'review']) bridge.move(run, step, { state: 'done' });
    await read();
    await click('History');
    const link = page.get('.history a.artifact');
    expect(link.text()).toContain('Before and after');
    expect(link.attributes('href')).toBe(url);
    expect(link.element.closest('button')).toBeNull();
    page.unmount();
});

const hostile = '<img src=x onerror=alert(1)>' + 'g'.repeat(460);

test('forty sub-steps leave the cards in place. A hold names its holder and questions cycle without opening sessions', async () => {
    const { page, run, bridge, read } = await running();
    const locations = () => page.getComponent(VueFlow).props('nodes')!.map(({ position }) => ({ ...position }));
    const before = locations();
    bridge.move(run, 'fern', { state: 'running', needs: 'asks', line: hostile, caveats: [{ text: hostile, again: true }],
        sub_steps: Array.from({ length: 40 }, (_, i) => ({ n: i + 1, state: i === 39 ? 'doing' : i === 38 ? 'todo' : 'done', text: hostile + i })),
    });
    bridge.move(run, 'moss', { needs: 'held', line: 'greenhouse is using this directory' });
    await read();
    expect(page.get('.next').text()).toContain('1 needs you');
    expect(page.get('.sub').text()).toContain('40/40 doing');
    expect(page.get('.caveats').text()).toContain('1 caveat');
    expect(page.findAll('.details ol li')).toHaveLength(40);
    expect(page.get('.details ul').text()).toContain(hostile);
    expect(page.get('.reason').text()).toContain(hostile);
    expect(page.find('img').exists()).toBe(false);
    expect(locations()).toEqual(before);
    await page.findAll('.step')[1].trigger('click');
    expect(page.get('.reason').text()).toMatch(/^greenhouse.*automatically/);
    expect(page.get('.details').text()).not.toContain('CLOSE');
    bridge.move(run, 'moss', { state: 'running', needs: 'gone' });
    await read();
    expect(page.get('.next').text()).toContain('2 need you');
    await page.get('.next').trigger('click');
    expect(page.get('.details h3').text()).toBe(UPDATE.steps[0].title);
    await page.get('.next').trigger('click');
    expect(page.get('.details h3').text()).toBe(UPDATE.steps[1].title);
    expect(bridge.log.some(({ path }) => path === '/focus')).toBe(false);
});

test('a stopped attempt needs two presses on the same session, and only a press retries', async () => {
    const { page, run, bridge, click, read, killed } = await running();
    bridge.move(run, 'fern', { state: 'running', needs: 'stopped' });
    await read();
    bridge.state.refuse = { status: 422, body: { code: 'session_alive', error: 'close it first' } };
    await click('RETRY');
    expect(page.get('[role=alert]').text()).toContain('close it first');
    await click('CLOSE SESSION');
    expect(killed).toEqual([]);
    run.steps[0].session!.name = 'garden-2';
    await read();
    await click('CLOSE SESSION');
    expect(killed).toEqual([]);
    await click('CLOSE SESSION? PRESS AGAIN');
    expect(killed).toEqual(['garden-2']);
    expect(bridge.actions()).toHaveLength(1);
    bridge.move(run, 'fern', { state: 'running', needs: 'gone', session: { ...run.steps[0].session!, name: null } });
    await read();
    expect(page.get('.details').text()).not.toContain('CLOSE SESSION');
    bridge.state.refuse = { status: 503, body: { error: 'no listing' } };
    await click('RETRY');
    expect(page.get('[role=alert]').text()).toContain('tmux. Nothing changed');
    expect(bridge.actions().at(-1)).toEqual({ action: 'retry', step: 'fern', if_rev: run.steps[0].rev, run: run.id });
    bridge.move(run, 'fern', { state: 'ready', session: null, started_at: null });
    bridge.state.refuse = { status: 409, body: { ok: false, error: 'changed', code: 'stale_rev', run } };
    await click('RETRY');
    expect(page.get('[role=alert]').text()).toContain('run changed');
    expect(page.get('.details').text()).not.toContain('RETRY');
});

test('YOU has DONE on the board. Results stay readable and closing reports sessions left open', async () => {
    const { page, run, bridge, click, read, origin } = await running();
    bridge.move(run, 'fern', { state: 'running' });
    await read();
    await page.get('.details .visit').trigger('click');
    answer_focus({ bridge: origin, session: 'vc-fern', shown: true });
    await vi.waitFor(() => expect(page.get('.ground [role=status]').text()).toContain('is open'));
    bridge.move(run, 'fern', { state: 'done', result: hostile });
    bridge.move(run, 'moss', { state: 'done' });
    await read();
    await page.findAll('.step')[2].trigger('click');
    await page.get('.details input').setValue('Do not send from the card');
    const if_rev = run.steps[2].rev;
    bridge.move(run, 'review', { state: 'done', by: 'operator', result: null });
    bridge.state.refuse = { status: 200, body: { ok: true, run } };
    await page.get('.finish').trigger('click');
    await flushPromises();
    expect(bridge.actions()).toEqual([{ action: 'done', step: 'review', if_rev, run: run.id }]);
    expect(page.findAll('.results li')).toHaveLength(3);
    expect(page.get('.results').text()).toContain(hostile);
    expect(page.get('.results').text()).toContain('by operator');
    expect(page.find('img').exists()).toBe(false);
    expect(page.find('.controls').exists()).toBe(false);
    await click('CLOSE SESSIONS');
    expect(bridge.actions()).toHaveLength(1);
    bridge.state.refuse = { status: 503, body: { error: 'unavailable' } };
    await click('CLOSE SESSIONS? PRESS AGAIN');
    expect(page.get('[role=alert]').text()).toContain('tmux. Nothing changed');
    await click('CLOSE SESSIONS');
    bridge.state.refuse = { status: 200, body: { ok: true, closed: ['fern'], left: ['moss'] } };
    await click('CLOSE SESSIONS? PRESS AGAIN');
    expect(bridge.actions().at(-1)).toEqual({ action: 'close_sessions', run: run.id, if_rev: run.rev });
    expect(page.text()).toContain('Left open · Update the server');
    await click('Back to editing');
    expect(page.text()).not.toContain('is open on the rack');
    expect(page.text()).not.toContain('Left open');
    bridge.start(run.playbook);
    await read();
    expect(page.get('.run').text()).toContain('RUNNING');
    expect(page.find('.ground [role=status]').exists()).toBe(false);
});

test('SKIP and DONE use the open panel’s step revision and a stopped run has no presses on steps', async () => {
    const { page, run, bridge, click, read } = await running();
    bridge.move(run, 'fern', { state: 'running' });
    await read();
    for (const action of ['skip', 'done']) {
        bridge.state.refuse = { status: 422, body: { ok: false, code: 'bad_state', error: 'cannot settle' } };
        await click(action.toUpperCase());
        expect(bridge.actions().at(-1)).toEqual({ action, step: 'fern', run: run.id, if_rev: run.steps[0].rev });
    }
    await click('STOP');
    await click('STOP? PRESS AGAIN');
    expect(page.find('.controls').exists()).toBe(false);
    expect(page.get('.results').text()).toContain('running');
});

test('the panel keeps the optional DONE line through updates and marks only recurring caveats', async () => {
    const { page, run, bridge, read, click } = await running();
    const field = () => page.get<HTMLInputElement>('.details .result input');
    expect(field().element.maxLength).toBe(PLAYBOOK_LINE_MAX);
    await field().setValue('  ' + hostile + '  ');
    bridge.move(run, 'fern', {
        state: 'running', needs: 'asks', line: 'Proceed?',
        caveats: [{ text: 'Needs dry soil', again: true }, { text: 'Out of pots', again: false }],
    });
    await read();
    expect(field().element.value).toBe('  ' + hostile + '  ');
    const [always, once] = page.findAll('.details ul li');
    expect(always.text()).toContain('next run too');
    expect(once.text()).toBe('Out of pots');
    await click('SKIP');
    expect(bridge.actions().at(-1)).not.toHaveProperty('text');
    expect(field().element.value).toBe('  ' + hostile + '  ');
    const if_rev = run.steps[0].rev;
    bridge.move(run, 'fern', { state: 'done', by: 'operator', result: hostile });
    bridge.state.refuse = { status: 200, body: { ok: true, run } };
    await click('DONE');
    expect(bridge.actions().at(-1)).toEqual({ action: 'done', run: run.id, step: 'fern', if_rev, text: hostile });
    expect(page.find('.details input').exists()).toBe(false);
    expect(page.get('.details').text()).toContain(hostile);
    expect(page.find('img').exists()).toBe(false);
});

test('DONE omits blank results and rejects invalid lines without sending a press', async () => {
    const { page, bridge, click } = await running();
    const field = page.get('.details .result input');
    for (const invalid of ['x'.repeat(PLAYBOOK_LINE_MAX + 1), 'one\u2028two']) {
        await field.setValue(invalid);
        expect(field.attributes('aria-invalid')).toBe('true');
        await click('DONE');
        expect(bridge.actions()).toEqual([]);
    }
    await field.setValue('   ');
    await click('DONE');
    expect(bridge.actions()).toHaveLength(1);
    expect(bridge.actions()[0]).not.toHaveProperty('text');
});

test('a new run clears the last step error even if the operator never left the board', async () => {
    const { page, bridge, run, click, read } = await running();
    await page.get('.details input').setValue('First run only');
    bridge.state.refuse = { status: 422, body: { code: 'bad_state', error: 'cannot settle this step' } };
    await click('DONE');
    await read();
    expect(page.get('[role=alert]').text()).toContain('cannot settle this step');
    bridge.move(run, 'fern', { state: 'done' });
    bridge.move(run, 'moss', { state: 'done' });
    bridge.move(run, 'review', { state: 'done', by: 'operator', result: null });
    bridge.start(run.playbook);
    await read();
    expect(page.find('[role=alert]').exists()).toBe(false);
    expect(page.get<HTMLInputElement>('.details input').element.value).toBe('');
});

test('live task completion is distinct from delivery and recorded sub-steps', async () => {
    const { page, run, bridge, read } = await running();
    bridge.move(run, 'fern', { state: 'running', observed_tasks: { done: 2, total: 2 } });
    await read();
    expect(page.get('.step.live').text()).toContain('2/2 tasks');
    expect(page.get('.details').text()).toContain('Live task list · 2 of 2 complete');
    expect(page.get('.details').text()).not.toContain('Sub-steps');
    expect(page.get('.details').text()).toContain('running');
    bridge.move(run, 'fern', { state: 'done', observed_tasks: undefined });
    await read();
    expect(page.text()).not.toContain('2/2 tasks');
    page.unmount();
});
