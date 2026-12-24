import { VueFlow } from '@vue-flow/core';
import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import AgentCanvasPane from '../../src/agent-rack/AgentCanvasPane.vue';
import { FEATURE_SWITCH_POLL_MS } from '../../src/agent-rack/feature-switch.ts';
import { PLAYBOOKS_PAGE, SETTINGS_PAGE } from '../../src/config/pages.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import PlaybookBoard from '../../src/playbooks/PlaybookBoard.vue';
import { books, directories } from '../../src/playbooks/sample-playbooks.ts';
import PlaybooksPage from '../../src/playbooks/PlaybooksPage.vue';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn() }));

/** What the bridge says of the switch; null: it does not answer. */
let on: boolean | null;
beforeEach(() => {
    vi.useFakeTimers();
    vi.mocked(local_fetch).mockImplementation(async () => {
        if (on === null) throw new TypeError('Failed to fetch');
        return Response.json({ features: [{ key: 'playbooks', on }] });
    });
});
afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

async function next_read(): Promise<void> {
    await vi.advanceTimersByTimeAsync(FEATURE_SWITCH_POLL_MS);
    await flushPromises();
}

test('the page claims nothing before an answer, then says off, on, and keeps its last answer through a hiccup', async () => {
    on = null;
    const page = mount(PlaybooksPage);
    expect(page.get('main').text()).toBe('');
    await flushPromises();
    expect(page.get('[role=alert]').text()).toContain('not answering');
    on = false;
    await next_read();
    expect(page.text()).toContain('Playbooks are off');
    expect(page.get('main a').attributes('href')).toBe(new URL(`${SETTINGS_PAGE}#features`, location.href).href);
    on = true;
    document.dispatchEvent(new Event('visibilitychange')); // back from Settings: read at once
    await flushPromises();
    expect(page.get('main').text()).toBe('No playbooks yet.');
    on = null;
    await next_read();
    expect(page.get('main').text()).toBe('No playbooks yet.');
    const reads = vi.mocked(local_fetch).mock.calls.length;
    page.unmount();
    document.dispatchEvent(new Event('visibilitychange'));
    await next_read();
    expect(local_fetch).toHaveBeenCalledTimes(reads);
});

test('the canvas pane draws PLAYBOOKS beside PLANS only while the switch is on, and it opens a window of its own', async () => {
    on = false;
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    observe_board();
    const pane = mount(AgentCanvasPane, {
        props: { src: null, rack: null, session: null, layout: 'column', bridge_origin: 'http://127.0.0.1:7682' },
        global: { stubs: { AgentOfficeView: true } },
    });
    const names = () => pane.findAll('[aria-label="View controls"] button').map((button) => button.text());
    await flushPromises();
    expect(names()).toEqual(['MAP', '3D view', 'TRAINING', 'PLANS', 'REVIEW']);
    expect(local_fetch).toHaveBeenCalledWith('http://127.0.0.1:7682/features', expect.anything());
    on = true;
    await next_read();
    expect(names()).toEqual(['MAP', '3D view', 'TRAINING', 'PLANS', 'PLAYBOOKS', 'REVIEW']);
    await pane
        .findAll('button')
        .find((button) => button.text() === 'PLAYBOOKS')!
        .trigger('click');
    expect(open).toHaveBeenCalledWith(new URL(PLAYBOOKS_PAGE, location.href).href, 'tldrack-playbooks');
    on = false;
    await next_read();
    expect(names()).not.toContain('PLAYBOOKS');
});

function observe_board() {
    vi.stubGlobal(
        'ResizeObserver',
        class {
            observe() {}
            unobserve() {}
            disconnect() {}
        }
    );
}

test('the sample waits for the switch, shows both invented playbooks, and leaves no edits behind', async () => {
    vi.useRealTimers();
    observe_board();
    on = false;
    history.replaceState(null, '', '#sample');
    const page = mount(PlaybooksPage);
    await flushPromises();
    expect(page.text()).toContain('Playbooks are off');
    on = true;
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => expect(page.findAll('.book')).toHaveLength(2));
    await page.get('.tray').trigger('click');
    expect(page.get('.book').text()).toContain('4 steps');
    await page.findAll('.book')[1].trigger('click');
    await flushPromises();
    const run = page.get('.ground').text();
    for (const word of ['running', 'done', 'waiting', 'asks', 'Compare branches', 'Run server tests', 'setup guide'])
        expect(run).toContain(word);
    expect(page.find('.tray').exists()).toBe(false);
    expect(page.find('.details input').exists()).toBe(false);
    await page.get('.book').trigger('click');
    expect(page.get('.book').text()).toContain('4 steps');
    history.replaceState(null, '', location.pathname);
    window.dispatchEvent(new Event('hashchange'));
    await flushPromises();
    expect(page.get('main').text()).toBe('No playbooks yet.');
    history.replaceState(null, '', '#sample');
    window.dispatchEvent(new Event('hashchange'));
    await flushPromises();
    expect(page.get('.book').text()).toContain('3 steps');
    history.replaceState(null, '', location.pathname);
});

async function board_page() {
    vi.useRealTimers();
    observe_board();
    const page = mount(PlaybookBoard, { props: { books, directories }, attachTo: document.body });
    await flushPromises();
    const flow = page.getComponent(VueFlow);
    const button = (text: string) => page.findAll('button').find((item) => item.text() === text)!;
    return { page, flow, button };
}

test('drop two directories, draw and remove their line, then delete and restore a step with the toolbar', async () => {
    const { page, flow, button } = await board_page();
    await button('+ New').trigger('click');
    for (const [index, path] of directories.slice(0, 2).entries()) {
        const transfer = new Map<string, string>();
        const dataTransfer = { setData: transfer.set.bind(transfer), getData: transfer.get.bind(transfer) };
        await button(path).trigger('dragstart', { dataTransfer });
        await page.get('.ground').trigger('drop', { dataTransfer, clientX: 150 + index * 320, clientY: 120 });
    }
    const [first, last] = flow.props('nodes')!;
    expect(first.data.directory).toBe(directories[0]);
    expect(last.data.directory).toBe(directories[1]);
    flow.vm.$emit('nodeDragStop', { node: { id: first.id, position: { x: 23.4, y: -123.7 } } });
    await flushPromises();
    expect(flow.props('nodes')![0].position).toEqual({ x: 23, y: -124 });
    flow.vm.$emit('connect', { source: first.id, target: last.id });
    await flushPromises();
    expect(flow.props('edges')).toHaveLength(1);
    expect(flow.props('edges')![0].domAttributes?.tabindex).toBe(0);
    flow.vm.$emit('edgeClick', { edge: flow.props('edges')![0] });
    await flushPromises();
    await button('Delete').trigger('click');
    expect(flow.props('edges')).toHaveLength(0);
    await button('Undo').trigger('click');
    expect(flow.props('edges')).toHaveLength(1);
    await page.get('.step').trigger('click');
    await button('Delete').trigger('click');
    expect(flow.props('nodes')).toHaveLength(1);
    expect(flow.props('edges')).toHaveLength(0);
    await button('Undo').trigger('click');
    expect(flow.props('nodes')).toHaveLength(2);
    expect(flow.props('edges')).toHaveLength(1);
});

test('keyboard activation adds a step, Runs after connects it, and Delete then Ctrl+Z works even after focus is gone', async () => {
    const { page, flow, button } = await board_page();
    // Native buttons and checkboxes receive a click with detail zero from Enter or Space.
    await button('You').trigger('click', { detail: 0 });
    const last = flow.props('nodes')!.at(-1)!;
    expect(last.data.kind).toBe('you');
    await page.get('fieldset input').setValue(true);
    expect(flow.props('edges')).toHaveLength(3);
    await page.get('fieldset input').setValue(false);
    expect(flow.props('edges')).toHaveLength(2);
    await page.get('.step').trigger('click', { detail: 0 });
    await page.findAll('fieldset input')[1].setValue(true);
    expect(page.get('[role=alert]').text()).toContain('loop');
    expect(page.findAll<HTMLInputElement>('fieldset input')[1].element.checked).toBe(false);
    await page.get('.details input').trigger('keydown', { key: 'Delete' });
    expect(flow.props('nodes')).toHaveLength(4);
    await page.get('.step').trigger('keydown', { key: 'Delete' });
    expect(flow.props('nodes')).toHaveLength(3);
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, bubbles: true }));
    await flushPromises();
    expect(flow.props('nodes')).toHaveLength(4);
    expect(flow.props('edges')).toHaveLength(2);
});

test('the selected agent edits its own fields and displays literal text', async () => {
    const { page, flow } = await board_page();
    await page.get('.details input').setValue('<b>First</b>');
    await page.get('select').setValue(directories[2]);
    await page.get('textarea').setValue('Run checks');
    const skills = page.get('input[placeholder]');
    await skills.setValue('/skill');
    expect(page.get('[role=alert]').text()).toContain('without a slash');
    await skills.setValue('review, tools:test');
    await page.get('.details input[type=checkbox]').setValue(false);
    expect(flow.props('nodes')![0].data).toMatchObject({
        title: '<b>First</b>',
        directory: directories[2],
        instruction: 'Run checks',
        skills: ['review', 'tools:test'],
        ask_first: false,
    });
    expect(page.get('.step').text()).toContain('<b>First</b>');
    expect(page.find('.step b').exists()).toBe(false);
});
