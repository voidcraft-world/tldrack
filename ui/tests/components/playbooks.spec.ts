import type { PlaybookBody, PlaybookRun } from '@tldrack/schemas/playbooks';
import { VueFlow } from '@vue-flow/core';
import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import AgentCanvasPane from '../../src/agent-rack/AgentCanvasPane.vue';
import { FEATURE_SWITCH_POLL_MS } from '../../src/agent-rack/feature-switch.ts';
import { PLAYBOOKS_PAGE, SETTINGS_PAGE } from '../../src/config/pages.ts';
import { local_event_source, local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import PlaybookBoard from '../../src/playbooks/PlaybookBoard.vue';
import RunTiming from '../../src/playbooks/RunTiming.vue';
import { SAVE_AFTER_MS } from '../../src/playbooks/playbooks-client.ts';
import PlaybooksPage from '../../src/playbooks/PlaybooksPage.vue';
import { answer_focus } from '../../src/agent-rack/rack-focus.ts';
import { bridge_origin, set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { LOOPED, LOOP_RUNS, SYNC, UPDATE, directories, playbooks_bridge, type PlaybooksBridge } from '../playbooks-bridge.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn(), local_event_source: vi.fn(() => null) }));

/** What the bridge says of the switch; null: it does not answer. */
let on: boolean | null;
let bridge: PlaybooksBridge;
let bridges = 0;
beforeEach(() => {
    vi.useFakeTimers();
    bridge = playbooks_bridge();
    // The decision secret is cached per bridge, so each test has one of its own.
    set_bridge_origin(`http://board-${++bridges}.test:7682`);
    vi.mocked(local_fetch).mockImplementation(async (input, init) => {
        if (on === null) throw new TypeError('Failed to fetch');
        bridge.state.on = on;
        return bridge.fetch(input, init);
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
    observe_board();
    on = null;
    const page = mount(PlaybooksPage);
    expect(page.get('main').text()).toBe('');
    await flushPromises();
    expect(page.get('[role=alert]').text()).toContain('not answering');
    on = false;
    await next_read();
    expect(page.text()).toContain('Playbooks are off');
    expect(page.get('main a').attributes('href')).toBe(new URL(`${SETTINGS_PAGE}#features`, location.href).href);
    expect(bridge.log.some(({ path }) => path !== '/features')).toBe(false);
    on = true;
    document.dispatchEvent(new Event('visibilitychange')); // back from Settings: read at once
    await vi.waitFor(() => expect(page.get('main').text()).toContain('No playbooks yet.'));
    on = null;
    await next_read();
    expect(page.get('main').text()).toContain('No playbooks yet.');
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
        props: {
            src: null,
            rack: null,
            session: null,
            layout: 'column',
            grip: { now: 400, min: 280, max: 800 },
            bridge_origin: 'http://127.0.0.1:7682',
        },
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

/** The board over the scripted bridge, UPDATE on it. Only the clocks of the page are real. */
async function board_page(bodies = [SYNC, UPDATE], before = () => {}) {
    vi.useRealTimers();
    observe_board();
    on = true;
    for (const body of bodies) bridge.write(structuredClone(body));
    before();
    const page = mount(PlaybookBoard, { attachTo: document.body });
    await vi.waitFor(() => expect(page.findAll('.book:not(.draft)')).toHaveLength(bodies.length));
    if (bodies.length) await vi.waitFor(() => expect(page.find('.step').exists()).toBe(true));
    const flow = page.getComponent(VueFlow);
    const button = (text: string) => page.findAll('button').find((item) => item.text() === text)!;
    /** Coming back to the page reads at once, as the bridge's event would. */
    const reread = async () => {
        document.dispatchEvent(new Event('visibilitychange'));
        await flushPromises();
        await flushPromises();
    };
    const saved = () => vi.waitFor(() => expect(page.get('.saved').text()).toBe('Saved'), { timeout: SAVE_AFTER_MS + 1000 });
    return { page, flow, button, reread, saved };
}

test('drop two directories, draw and remove their line, then delete and restore a step with the toolbar', async () => {
    const { page, flow, button, saved } = await board_page();
    await button('+ New').trigger('click');
    await flushPromises();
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
    expect(page.get('.step').text()).not.toMatch(/ready|waiting/i);
    await page.get('.title').setValue('Two gardens');
    await saved();
    expect(bridge.playbooks).toHaveLength(3);
    expect(bridge.playbooks[0].body).toMatchObject({
        title: 'Two gardens',
        steps: [{ directory: directories[0] }, { directory: directories[1], after: [first.id] }],
    });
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
    const artifact = page.get('input[placeholder="Optional output title"]');
    await artifact.setValue('  Report  ');
    expect(flow.props('nodes')![0].data.artifact).toBe('Report');
    expect(page.get('.artifact').text()).toContain('Planned');
    await artifact.setValue('');
    expect(flow.props('nodes')![0].data).not.toHaveProperty('artifact');
    expect(page.find('.artifact').exists()).toBe(false);
    const skills = page.get('input[placeholder="Comma-separated names"]');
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
    await page.get('.details input').setValue('  ');
    expect(page.get('.step').text()).toContain('<b>First</b>');
    expect(page.find('.step b').exists()).toBe(false);
});

test('a step is offered the skills of the directory that is picked, and RUN says which one is not there', async () => {
    const skill = (name: string, from: 'directory' | 'account', partial = false) => ({ name, about: `<i>${name}</i>`, from, partial });
    const { page, flow, button } = await board_page([SYNC, UPDATE], () => {
        bridge.state.skills = {
            [directories[0]]: [skill('check-deps', 'directory'), skill('prune', 'directory'), skill('tidy', 'account', true)],
            [directories[1]]: [skill('mist', 'directory')],
        };
    });
    const offer = () => page.find('select[aria-label="Add a skill"]');
    const offered = () =>
        offer()
            .findAll('option')
            .slice(1)
            .map((option) => (option.element as HTMLOptionElement).value);
    await vi.waitFor(() => expect(offered()).toEqual(['prune', 'tidy'])); // check-deps is named already
    expect(offer().text()).toContain('only on some accounts');
    expect(offer().find('i').exists()).toBe(false);
    await offer().setValue('prune');
    expect(flow.props('nodes')![0].data.skills).toEqual(['check-deps', 'prune']);
    expect(offered()).toEqual(['tidy']);
    expect((offer().element as HTMLSelectElement).value).toBe('');
    await page.get('.details select').setValue(directories[1]);
    await vi.waitFor(() => expect(offered()).toEqual(['mist']));
    await page.get('.details select').setValue(directories[2]);
    await vi.waitFor(() => expect(bridge.log.at(-1)?.query.directory).toBe(directories[2]));
    await flushPromises();
    expect(offer().exists()).toBe(false);
    await button('RUN').trigger('click');
    await page.get('form.sheet').trigger('submit');
    await vi.waitFor(() => expect(page.get('.run').text()).toContain('RUNNING'));
    expect(page.get('.hint.problem').text()).toContain('/check-deps, /prune (Update the client)');
});

test('from an empty page a dependency update over two directories is ready to run in four presses', async () => {
    const { page, flow, button, saved } = await board_page([], () => {
        bridge.state.skills = { [directories[1]]: [{ name: 'deps-update', about: null, from: 'directory', partial: false }] };
    });
    await vi.waitFor(() => expect(page.text()).toContain('No playbooks yet.'));
    let presses = 0;
    const press = async (element: { trigger: (name: string) => Promise<void> }) => {
        presses++;
        await element.trigger('click');
        await flushPromises();
    };
    const offered = (title: string) => page.findAll('.starter').find((item) => item.text().includes(title))!;
    await press(offered('Update dependencies'));
    expect(document.activeElement).toBe(page.get('.offer input').element);
    const box = (path: string) =>
        page.get(
            `.offer input[id="${page
                .findAll('.offer label')
                .find((item) => item.text() === path)!
                .attributes('for')}"]`
        );
    expect(button('Make the playbook').attributes('disabled')).toBeDefined();
    const pick = async (path: string) => {
        presses++;
        await box(path).setValue(true);
    };
    await pick(directories[1]);
    await pick(directories[0]);
    presses++;
    await page.get('.offer form').trigger('submit'); // what a press on its button does in a browser
    await vi.waitFor(() => expect(flow.props('nodes')).toHaveLength(2));
    expect(presses).toBe(4);
    expect(flow.props('nodes')!.map(({ data }) => [data.directory, data.skills, data.ask_first])).toEqual([
        [directories[0], [], true],
        [directories[1], ['deps-update'], true],
    ]);
    expect(page.get<HTMLInputElement>('.title').element.value).toBe('Update dependencies');
    expect(page.get('.details').text()).toContain('agent step');
    expect(page.find('.offer').exists()).toBe(false);
    await saved();
    expect(bridge.playbooks).toHaveLength(1);
    await button('RUN').trigger('click');
    expect(button('START THE RUN').attributes('disabled')).toBeUndefined();
});

test('+ New makes an empty playbook at once and offers the starters on it: a typed title stays, and Undo brings the offer back', async () => {
    const { page, flow, button } = await board_page();
    expect(page.find('.offer').exists()).toBe(false);
    await button('+ New').trigger('click');
    expect(page.get('.offer').text()).toContain('Drag a directory here');
    await page.get('.title').setValue('Monday round');
    await page.findAll('.starter')[1].trigger('click');
    await button('Back').trigger('click');
    await flushPromises();
    expect(document.activeElement).toBe(page.get('.starter').element);
    await page.findAll('.starter')[1].trigger('click');
    await page.get('.offer input').setValue(true);
    await page.get('.offer form').trigger('submit');
    await vi.waitFor(() => expect(flow.props('nodes')).toHaveLength(1));
    expect(flow.props('nodes')![0].data).toMatchObject({ title: 'Sync fern', ask_first: false });
    expect(page.get<HTMLInputElement>('.title').element.value).toBe('Monday round');
    await button('Undo').trigger('click');
    expect(page.find('.offer').exists()).toBe(true);
});

test('a starter whose skills are still being read makes nothing once another playbook is open', async () => {
    const { page, flow, button } = await board_page();
    await button('+ New').trigger('click');
    await page.get('.starter').trigger('click');
    await page.get('.offer input').setValue(true);
    let answer = () => {};
    const { fetch } = bridge;
    bridge.fetch = async (input, init) => {
        if (String(input).includes('/playbooks/skills')) await new Promise<void>((done) => (answer = done));
        return fetch(input, init);
    };
    await page.get('.offer form').trigger('submit');
    expect(button('Making…').exists()).toBe(true);
    expect(page.get('.offer fieldset').attributes('disabled')).toBeDefined();
    await page.findAll('.book')[1].trigger('click');
    await vi.waitFor(() => expect(flow.props('nodes')!.length).toBeGreaterThan(1));
    const shown = flow.props('nodes')!.map(({ id }) => id);
    answer();
    await flushPromises();
    expect(flow.props('nodes')!.map(({ id }) => id)).toEqual(shown);
    await page.findAll('.book')[0].trigger('click');
    expect(page.find('.offer').exists()).toBe(true);
});

test('with no saved directory the starters say what they need, and where', async () => {
    const saved = directories.splice(0);
    try {
        const { page } = await board_page([]);
        await vi.waitFor(() => expect(page.find('.offer').exists()).toBe(true));
        expect(page.get('.starter').attributes('disabled')).toBeDefined();
        expect(page.get('.offer a').attributes('href')).toBe(new URL(`${SETTINGS_PAGE}#directories`, location.href).href);
    } finally {
        directories.push(...saved);
    }
});

test('text that is being typed outlives a poll and a failed save, and is saved with RETRY', async () => {
    const { page, button, reread, saved } = await board_page();
    bridge.state.refuse = { status: 507, body: { ok: false, code: 'full', error: 'the store of playbooks is full' } };
    await page.get('textarea').setValue('Water it. ');
    await vi.waitFor(() => expect(page.get('.saved').text()).toBe('Not saved'), { timeout: 2000 });
    expect(page.get('.wide').text()).toContain('What you wrote is still here');
    await reread();
    expect(page.get<HTMLTextAreaElement>('textarea').element.value).toBe('Water it. ');
    const leave = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(leave);
    expect(leave.defaultPrevented).toBe(true);
    await button('Retry').trigger('click');
    await saved();
    expect(bridge.playbooks[0].body.steps[0]).toMatchObject({ instruction: 'Water it. ' });
    const late = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(late);
    expect(late.defaultPrevented).toBe(false);
});

test('a conflict shows when each version was made, and keeps the one that is picked', async () => {
    const { page, button, saved } = await board_page();
    const theirs = bridge.write({ ...UPDATE, title: 'Theirs' }, bridge.playbooks[0].id);
    await page.get('.title').setValue('Mine');
    await vi.waitFor(() => expect(page.text()).toContain('changed somewhere else'), { timeout: 2000 });
    expect(page.text()).toContain('Keep mine, from ' + new Date().toLocaleDateString());
    await button('Keep the other, from ' + new Date(theirs.updated_at * 1000).toLocaleString()).trigger('click');
    await saved();
    expect(page.get<HTMLInputElement>('.title').element.value).toBe('Theirs');
    expect(bridge.playbooks[0].body.title).toBe('Theirs');
});

test('the selected playbook can opt into parallel runs, switch by note, and stop only the selected run', async () => {
    const { page, button, reread } = await board_page([SYNC]);
    expect(button('One at a time').attributes('aria-pressed')).toBe('true');
    expect(page.get('.entry.current [aria-label="Delete playbook"]').attributes('title')).toBe('Delete playbook');
    await button('Parallel').trigger('click');
    for (const [name, note] of [['RUN', 'North'], ['Run another', 'South']] as const) {
        await button(name).trigger('click');
        expect(page.get('.sheet').text()).toContain('same files');
        await page.get('.sheet textarea').setValue(note);
        await button('START THE RUN').trigger('click');
        await vi.waitFor(() => expect(bridge.runs[0]?.note).toBe(note));
        await reread();
    }
    expect(bridge.playbooks[0].body.parallel).toBe(true);
    const choices = page.findAll('.runs button');
    expect(choices).toHaveLength(2);
    expect(choices[1].text()).toContain('North');
    await choices[1].trigger('click');
    await vi.waitFor(() => expect(choices[1].attributes('aria-pressed')).toBe('true'));
    await button('STOP').trigger('click');
    await button('STOP? PRESS AGAIN').trigger('click');
    await vi.waitFor(() => expect(bridge.runs.map(({ state }) => state)).toEqual(['open', 'stopped']));
    await vi.waitFor(() => expect(button('Back to live run')).toBeDefined());
    await button('Back to live run').trigger('click');
    await vi.waitFor(() => expect(page.get('.run').text()).toContain('Run 2'));
});

test('Run another shows the newer instructions and closes if the saved version changes during review', async () => {
    const body = { ...SYNC, parallel: true };
    const { page, button, reread } = await board_page([body], () => bridge.start(bridge.playbooks[0].id));
    const id = bridge.playbooks[0].id;
    await vi.waitFor(() => expect(button('Run another')).toBeDefined());
    await button('Run another').trigger('click');
    const steps = body.steps.map((step) => ({ ...step, skills: ['report'], instruction: 'Check the revised report.' }));
    bridge.write({ ...body, steps }, id);
    await reread();
    await vi.waitFor(() => expect(page.find('.sheet').exists()).toBe(false));
    await button('Run another').trigger('click');
    expect(page.get('.sheet').text()).toContain('/report Check the revised report.');
    expect(bridge.runs).toHaveLength(1);
});

test('RUN opens a sheet that names each directory, its second press sends the notes, and STOP takes two', async () => {
    const { page, button } = await board_page();
    await button('RUN').trigger('click');
    const sheet = page.get('form.sheet');
    for (const words of [directories[0], directories[1], 'You do this step', 'approves what these steps say', 'does not lock'])
        expect(sheet.text()).toContain(words);
    expect(bridge.actions()).toEqual([]);
    const [run_note, , moss_note] = sheet.findAll('textarea');
    await run_note.setValue('Skip the beta');
    await moss_note.setValue('Minor only');
    bridge.state.refuse = { status: 422, body: { ok: false, code: 'unknown_directory', error: 'not a saved directory', steps: ['moss'] } };
    await sheet.trigger('submit');
    await vi.waitFor(() => expect(sheet.get('[role=alert]').text()).toContain('Update the server'));
    expect(run_note.element.value).toBe('Skip the beta');
    await sheet.trigger('submit');
    await vi.waitFor(() => expect(page.get('.run').text()).toContain('RUNNING'));
    expect(bridge.actions().at(-1)).toMatchObject({ action: 'run', note: 'Skip the beta', notes: [{ step: 'moss', text: 'Minor only' }] });
    expect(page.find('form.sheet').exists()).toBe(false);
    expect(page.find('.tray').exists()).toBe(false);
    expect(page.findAll('.details input')).toHaveLength(1);
    expect(page.get('.details label').text()).toContain('Result for later steps');
    await button('STOP').trigger('click');
    expect(page.text()).toContain('Sessions that are at work go on');
    expect(bridge.runs[0].state).toBe('open');
    await button('STOP? PRESS AGAIN').trigger('click');
    await vi.waitFor(() => expect(page.get('.run').text()).toContain('stopped'));
    await button('Back to editing').trigger('click');
    expect(page.find('.title').exists()).toBe(true);
});

test('a playbook that cannot run says why before anything is sent', async () => {
    const { page, button } = await board_page([{ ...SYNC, steps: [{ ...SYNC.steps[0], instruction: ' ' } as never] }]);
    await button('RUN').trigger('click');
    expect(page.get('form.sheet [role=alert]').text()).toContain('Sync the client');
    expect(button('START THE RUN').attributes('disabled')).toBeDefined();
    await page.get('form.sheet').trigger('keydown', { key: 'Escape' });
    expect(page.find('form.sheet').exists()).toBe(false);
});

test('a running board moves by itself, starts at the step that asks, and draws its text as text', async () => {
    const { page, reread } = await board_page([UPDATE], () => {
        const run = bridge.start(bridge.playbooks[0].id);
        bridge.move(run, 'moss', {
            state: 'running',
            needs: 'asks',
            line: '<b>Old</b> or new guide?',
            sub_steps: [{ n: 1, text: 'Compare branches', state: 'done' }],
        });
        bridge.move(run, 'fern', { needs: 'held', line: 'Another session is at work' });
    });
    const step = (at: number) => page.findAll('.step')[at].text();
    await vi.waitFor(() => expect(step(1)).toContain('asks'));
    expect(step(1)).toContain('<b>Old</b> or new guide?');
    expect(step(1)).toContain('Compare branches');
    expect(page.get('.details').text()).toContain('Update the server');
    expect(step(0)).toContain('Another session is at work');
    expect(step(2)).toContain('waiting');
    expect(page.get('.book').text()).toContain('needs you');
    const [run] = bridge.runs;
    bridge.move(run, 'moss', { state: 'running', needs: 'stopped' });
    bridge.move(run, 'fern', { state: 'running' });
    await reread();
    await vi.waitFor(() => expect(step(1)).toContain('did not say that it is done'));
    expect(step(0)).toContain('running');
    bridge.move(run, 'fern', { state: 'done' });
    bridge.move(run, 'moss', { state: 'done', note: 'Mind the frost' });
    await reread();
    await vi.waitFor(() => expect(step(2)).toContain('Your turn.'));
    expect(page.get('.details').text()).toContain('Mind the frost');
    expect(page.get('.details').text()).toContain('Done.');
});

test('a press on a step opens its session on the rack, and one with no session only shows the step', async () => {
    const { page, reread } = await board_page([UPDATE]);
    const open = vi.spyOn(window, 'open').mockReturnValue(window);
    const run = bridge.start(bridge.playbooks[0].id);
    bridge.move(run, 'fern', { state: 'running' });
    await reread();
    await vi.waitFor(() => expect(page.get('.step').attributes('title')).toBe('Open vc-fern on the rack'));
    await page.findAll('.step')[1].trigger('click');
    expect(bridge.log.some(({ path }) => path === '/focus')).toBe(false);
    await page.get('.step').trigger('click');
    await vi.waitFor(() => expect(open).toHaveBeenCalledWith(expect.stringMatching(/index\.html#session=vc-fern&lineage=[0-9a-f-]{36}$/), 'tldrack-rack'), {
        timeout: 2000,
    });
    expect(bridge.log.find(({ path }) => path === '/focus')?.query).toEqual({ session: 'vc-fern', target: 'rack' });
    open.mockReturnValue(null);
    await page.get('.step').trigger('click');
    await vi.waitFor(() => expect(page.get('.ground [role=status]').text()).toContain('blocked'), { timeout: 2000 });
});

test('the rack sends the page to a run: at its address, and again while it is open', async () => {
    window.history.replaceState(null, '', '/playbooks.html');
    const { page } = await board_page([UPDATE, SYNC], () => {
        // SYNC is listed first, so UPDATE is there because of the address.
        const run = bridge.start(bridge.playbooks.find(({ body }) => body.title === UPDATE.title)!.id);
        bridge.move(run, 'fern', { state: 'running' });
        bridge.start(bridge.playbooks.find(({ body }) => body.title === SYNC.title)!.id);
        window.history.replaceState(null, '', `/playbooks.html#run=${run.id}`);
    });
    const on_board = () => page.get('.bar strong').text();
    await vi.waitFor(() => expect(on_board()).toBe(UPDATE.title));
    expect(location.hash).toBe('');
    window.location.hash = `#run=${bridge.runs[0].id}`;
    await vi.waitFor(() => expect(on_board()).toBe(SYNC.title));
    expect(location.hash).toBe('');
    window.location.hash = '#run=RUN-0000dead';
    await vi.waitFor(() => expect(page.get('.ground [role=status]').text()).toBe('That playbook run is not on this bridge.'));
    expect(on_board()).toBe(SYNC.title);
    window.location.hash = '#elsewhere';
    await flushPromises();
    expect(location.hash).toBe('#elsewhere');
    page.unmount();
    window.history.replaceState(null, '', '/');
});

test('run timing shares a clock across overlapping attempts, untimed steps and a stopped run', async () => {
    const run = bridge.start(bridge.write(structuredClone(UPDATE)).id);
    const start = run.started_at;
    bridge.move(run, 'fern', { state: 'running', started_at: start + 10, attempt: 2 });
    bridge.move(run, 'moss', { state: 'running', started_at: start + 30 });
    bridge.move(run, 'fern', { state: 'done', ended_at: start + 50 });
    const chart = mount(RunTiming, { props: { run, now: start + 100, picked: 'fern' } });
    const bars = () => chart.findAll<HTMLElement>('.interval').map(({ element: { style } }) => [style.getPropertyValue('--start'), style.width]);
    expect(bars()).toEqual([['10%', '40%'], ['30%', '70%']]);
    const rows = chart.findAll('button');
    expect(rows[0].attributes('aria-pressed')).toBe('true');
    expect(rows[0].attributes('title')).toContain('attempt 2');
    expect(rows[2].text()).toContain('waiting');
    await rows[1].trigger('click');
    expect(chart.emitted('select')).toEqual([['moss']]);
    await chart.setProps({ now: start + 200 });
    expect(bars()).toEqual([['5%', '20%'], ['15%', '85%']]);
    expect(rows[0].text()).toContain('40s');
    expect(rows[1].text()).toContain('2m50s');
    await chart.setProps({ run: { ...run, state: 'stopped', ended_at: start + 100 }, now: start + 300 });
    expect(bars()).toEqual([['10%', '40%'], ['30%', '70%']]);
    expect(chart.find('.active').exists()).toBe(false);
    await chart.setProps({ run, now: start });
    expect(bars()).toEqual([['0%', '0%'], ['0%', '0%']]);
    chart.unmount();
});

test('inline boards follow the requested run, inspect locally and only offer live sessions from that run', async () => {
    observe_board();
    on = true;
    const run = bridge.start(bridge.write(structuredClone(UPDATE)).id);
    bridge.move(run, 'fern', { state: 'running' });
    bridge.move(run, 'moss', { state: 'running' });
    const target = { playbook: run.playbook, run: run.id, step: 'moss' };
    const session = (step: string, name: string, id = run.id) => ({
        live: true, session: name, state: 'free' as const,
        playbook: { ...target, run: id, step, title: UPDATE.title, step_title: step },
    });
    const sessions = [session('fern', 'renamed'), session('moss', 'moss'), session('fern', 'older', 'RUN-0000dead')];
    const open = vi.spyOn(window, 'open');
    vi.mocked(local_event_source).mockClear();
    const page = mount(PlaybooksPage, { props: { target, sessions }, attachTo: document.body });
    await vi.waitFor(() => expect(page.get('.details h3').text()).toBe('Update the server'));
    expect(page.find('.book').exists()).toBe(false);
    expect(page.find('.cleanup').exists()).toBe(false);
    expect(local_event_source).not.toHaveBeenCalled();
    await page.setProps({ target: { ...target, step: 'fern' } });
    expect(page.get('.details h3').text()).toBe('Update the client');
    await page.get('[aria-label="Previous step"]').trigger('click');
    expect(page.get('nav').text()).toContain('Step 3 of 3');
    await page.get('[aria-label="Next step"]').trigger('click');
    expect(page.get('nav').text()).toContain('Step 1 of 3');
    await page.findAll('.step')[1].trigger('click');
    expect(page.get('.details h3').text()).toBe('Update the server');
    expect(page.emitted('select')).toBeUndefined();
    await page.get('.step').trigger('click');
    await page.get('.visit').trigger('click');
    expect(page.emitted('select')).toEqual([['renamed']]);
    expect(bridge.log.some(({ path }) => path === '/focus')).toBe(false);
    for (const step of ['fern', 'moss', 'review']) bridge.move(run, step, { state: 'done' });
    await page.setProps({ heard: 1 });
    await vi.waitFor(() => expect(page.get('.cleanup').text()).toBe('Close 2 sessions'), { timeout: 2_000 });
    const timing = page.get('[aria-label="Run timing"]');
    expect(timing.findAll('.interval')).toHaveLength(2);
    await timing.findAll('button')[1].trigger('click');
    expect(page.get('.details h3').text()).toBe('Update the server');
    await timing.get('button').trigger('click');
    const press = async (label: string) => page.findAll('button').find((b) => b.text() === label)!.trigger('click');
    await press('Results');
    expect(page.get('ol[aria-label="Playbook steps"]').text()).toContain('Done.');
    await press('Board');
    await page.get('.cleanup').trigger('click');
    expect(bridge.actions()).toEqual([]);
    bridge.state.refuse = { status: 200, body: { ok: true, closed: ['fern'], left: ['moss'] } };
    await page.get('.cleanup').trigger('click');
    await flushPromises();
    expect(bridge.actions()).toEqual([{ action: 'close_sessions', run: run.id, if_rev: run.rev }]);
    expect(page.text()).toContain('Left open · Update the server');
    await page.setProps({ sessions: sessions.slice(1) });
    expect(page.get('.cleanup').text()).toBe('Close 1 session');
    expect(page.find('.visit').exists()).toBe(false);
    await page.setProps({ sessions: [] });
    expect(page.find('.cleanup').exists()).toBe(false);
    expect(page.get('.details').text()).toContain('Done.');
    await press('Back to rack');
    expect(page.emitted('close')).toHaveLength(1);
    expect(open).not.toHaveBeenCalled();
    page.unmount();
    const calls = bridge.log.length;
    await next_read();
    expect(bridge.log).toHaveLength(calls);
});

test('a missing inline run never exposes another playbook, and a chat without a run opens only its own board', async () => {
    observe_board();
    on = true;
    const playbook = bridge.write(structuredClone(UPDATE)).id;
    bridge.start(bridge.write(structuredClone(SYNC)).id);
    const page = mount(PlaybooksPage, { props: { target: { playbook, run: 'RUN-0000dead' } } });
    await vi.waitFor(() => expect(page.text()).toContain('not on this bridge'));
    expect(page.find('.run').exists()).toBe(false);
    await page.setProps({ target: { playbook } });
    await vi.waitFor(() => expect(page.get('.bar strong').text()).toBe(UPDATE.title));
    expect(page.find('[aria-label="Playbook title"]').exists()).toBe(false);
    expect(page.get('.details').text()).toContain('Update it.');
    page.unmount();
});

test('a terminal sends the page to a playbook: its directory is marked on the board and in the RUN sheet, and nothing starts', async () => {
    window.history.replaceState(null, '', '/playbooks.html');
    const { page, button } = await board_page([UPDATE, SYNC], () => {
        // SYNC is listed first, so UPDATE is there because of the address.
        const { id } = bridge.playbooks.find(({ body }) => body.title === UPDATE.title)!;
        window.history.replaceState(null, '', `/playbooks.html#playbook=${id}&directory=${encodeURIComponent(directories[1] + '/ui')}`);
    });
    await vi.waitFor(() => expect(page.get<HTMLInputElement>('.title').element.value).toBe(UPDATE.title));
    expect(location.hash).toBe('');
    const marked = (inside: string) =>
        page
            .findAll(inside)
            .filter((item) => item.find('.your-pane').exists())
            .map((item) => item.text());
    await vi.waitFor(() => expect(marked('.step')).toHaveLength(1));
    expect(marked('.step')[0]).toContain('Update the server');
    expect(marked('.tray')).toEqual([expect.stringContaining(directories[1])]);
    expect(page.find('form.sheet').exists()).toBe(false); // RUN is two presses here, whoever wrote the address
    await button('RUN').trigger('click');
    expect(marked('form.sheet .steps label')).toEqual([expect.stringContaining('Update the server')]);
    window.location.hash = '#playbook=P-0000dead';
    await vi.waitFor(() => expect(page.get('.ground [role=status]').text()).toBe('That playbook is not on this bridge any more.'));
    expect(page.find('.your-pane').exists()).toBe(false);
    expect(bridge.log.some(({ action }) => action)).toBe(false);
    page.unmount();
    window.history.replaceState(null, '', '/');
});

test('a terminal with no playbook yet gets the starters, with its directory picked', async () => {
    window.history.replaceState(null, '', `/playbooks.html#directory=${encodeURIComponent(directories[1])}`);
    const { page } = await board_page([]);
    await vi.waitFor(() => expect(page.find('.starter').exists()).toBe(true));
    await page.get('.starter').trigger('click');
    expect(page.findAll<HTMLInputElement>('.offer input').map(({ element }) => element.checked)).toEqual(
        directories.map((_, at) => at === 1)
    );
    expect(page.get('.pick:has(.your-pane) label').text()).toBe(directories[1]);
    page.unmount();
    window.history.replaceState(null, '', '/');
});

test('another playbook starts at its first step, and an empty one cannot run', async () => {
    const { page, button } = await board_page();
    await page
        .findAll('.book')
        .find((book) => book.text().includes(SYNC.title))!
        .trigger('click');
    await vi.waitFor(() => expect(page.get<HTMLInputElement>('.title').element.value).toBe(SYNC.title));
    expect(page.get<HTMLInputElement>('.details input').element.value).toBe(SYNC.steps[0].title);
    await button('+ New').trigger('click');
    await flushPromises();
    await button('RUN').trigger('click');
    expect(page.get('form.sheet [role=alert]').text()).toBe('Add a step first.');
    await button('Cancel').trigger('click');
    expect(page.find('form.sheet').exists()).toBe(false);
});

test('leaving the page saves at once, and a conflict can keep what is here', async () => {
    const { page, button, saved } = await board_page();
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    await page.get('.title').setValue('Typed last');
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => expect(bridge.playbooks[0].body.title).toBe('Typed last'), { timeout: SAVE_AFTER_MS / 2 });
    hidden.mockReturnValue(false);
    bridge.write({ ...UPDATE, title: 'Theirs' }, bridge.playbooks[0].id);
    await page.get('.title').setValue('Mine');
    await vi.waitFor(() => expect(page.text()).toContain('Keep mine'), { timeout: 2000 });
    await button(
        page
            .findAll('button')
            .find((item) => item.text().startsWith('Keep mine'))!
            .text()
    ).trigger('click');
    await saved();
    expect(bridge.playbooks[0].body.title).toBe('Mine');
});

test('a step whose session is not on the rack any more says so, and the stream closes with the page', async () => {
    const stream = { addEventListener: vi.fn(), close: vi.fn() };
    vi.mocked(local_event_source).mockReturnValue(stream as never);
    const { page } = await board_page([UPDATE], () => {
        const run = bridge.start(bridge.playbooks[0].id);
        bridge.move(run, 'fern', { state: 'running', needs: 'gone', caveats: [{ text: 'The gate sticks', again: false }] });
    });
    await vi.waitFor(() => expect(page.get('.details').text()).toContain('The gate sticks'));
    await page.get('.step').trigger('click');
    answer_focus({ bridge: bridge_origin(), session: 'vc-fern', shown: false });
    await vi.waitFor(() => expect(page.get('.ground [role=status]').text()).toBe('vc-fern is not on the rack any more.'), { timeout: 600 });
    await page.get('.step').trigger('click');
    answer_focus({ bridge: bridge_origin(), session: 'vc-fern', shown: true });
    await vi.waitFor(() => expect(page.get('.ground [role=status]').text()).toBe('vc-fern is open on the rack.'), { timeout: 600 });
    // The rack's frames come for every session's hooks, so none of them may start a read here.
    expect(stream.addEventListener.mock.calls.map(([name]) => name).sort()).toEqual(['changed', 'open']);
    page.unmount();
    expect(stream.close).toHaveBeenCalled();
});

test('one drag covers a third directory, including the instruction, settings and a downstream review', async () => {
    const { page, flow, button, saved } = await board_page();
    const [, caveats, usual] = page.findAll('.details textarea');
    await caveats.setValue(' gate \ngate');
    expect(page.get('[role=alert]').text()).toContain('different lines');
    await caveats.setValue('  <b>Gate</b>  \n\n Check rain ');
    await usual.setValue('a'.repeat(501));
    expect(page.get('[role=alert]').text()).toContain('500');
    await usual.setValue('Bring tools\nCheck soil');
    expect(page.find('[role=alert]').exists()).toBe(false);
    const transfer = new Map<string, string>();
    const dataTransfer = { setData: transfer.set.bind(transfer), getData: transfer.get.bind(transfer) };
    await button(directories[2]).trigger('dragstart', { dataTransfer });
    await page.get('.step strong').trigger('drop', { dataTransfer });
    const nodes = flow.props('nodes')!;
    expect(nodes).toHaveLength(4);
    expect(nodes[3].data).toMatchObject({
        directory: directories[2],
        instruction: 'Update it.',
        skills: ['check-deps'],
        ask_first: true,
        usual: ['Bring tools', 'Check soil'],
        caveats: ['<b>Gate</b>', 'Check rain'],
    });
    expect(nodes[2].data.after).toEqual(['fern', 'moss', nodes[3].id]);
    expect(page.find('.details b').exists()).toBe(false);
    await button('Undo').trigger('click');
    expect(flow.props('nodes')).toHaveLength(3);
    await button('Redo').trigger('click');
    await saved();
    expect(bridge.playbooks[0].body.steps[3]).toMatchObject(nodes[3].data);
    await page.get('.step.you').trigger('drop', { dataTransfer });
    expect(page.get('[role=alert]').text()).toContain('agent step');
    expect(flow.props('nodes')).toHaveLength(4);
});

test('Wrap fits a run in rows and restores its saved layout without changing the selected step or playbook', async () => {
    observe_board();
    on = true;
    const steps = Array.from({ length: 10 }, (_, i) => ({
        ...UPDATE.steps[0], id: 's' + i, title: 'Inspect ' + i, after: i ? ['s' + (i - 1)] : [], position: { x: i * 320, y: 0 },
    }));
    const run = bridge.start(bridge.write({ ...UPDATE, steps }).id);
    const target = { playbook: run.playbook, run: run.id, step: 's4' };
    const page = mount(PlaybookBoard, { props: { target }, attachTo: document.body });
    await vi.waitFor(() => expect(page.findAll('.step')).toHaveLength(10));
    const flow = page.getComponent(VueFlow);
    const positions = () => flow.props('nodes')!.map(({ position }) => position);
    const original = positions();
    const wrap = page.get('button[aria-label="Wrap"]');
    await wrap.trigger('click');
    expect(wrap.attributes('aria-pressed')).toBe('true');
    expect(new Set(positions().map(({ y }) => y)).size).toBeGreaterThan(1);
    // The browser measures a card that its text made tall. Wrap then lays the board out so that no other card is on it.
    const height = 320;
    const covered = () => {
        const [tall, ...others] = positions();
        return others.filter(({ x, y }) => Math.abs(x - tall!.x) < 1 && y < tall!.y + height).length;
    };
    expect(covered()).toBeGreaterThan(0);
    flow.vm.$emit('nodesChange', [{ id: 's0', type: 'dimensions', dimensions: { width: 280, height } }]);
    await flushPromises();
    expect(covered()).toBe(0);
    expect(flow.props('edges')).toHaveLength(9);
    expect(page.get('.details h3').text()).toBe('Inspect 4');
    expect(page.get('.step .tags').text()).toContain('01');
    expect(page.find('.step .path').exists()).toBe(false);
    // With every card that tall, each row clears the one above it.
    flow.vm.$emit(
        'nodesChange',
        steps.map(({ id }) => ({ id, type: 'dimensions', dimensions: { width: 260, height } }))
    );
    await flushPromises();
    const rows = [...new Set(positions().map(({ y }) => y))].sort((a, b) => a - b);
    expect(rows.length).toBeGreaterThan(1);
    for (const [i, top] of rows.slice(1).entries()) expect(top - rows[i]).toBeGreaterThan(height);
    await wrap.trigger('click');
    expect(positions()).toEqual(original);
    expect(page.get('.step .path').text()).toBe(directories[0]);
    expect(bridge.actions()).toEqual([]);
    page.unmount();
});

test('shift click selects a group, a drag moves the whole group and tidy follows the lines', async () => {
    const { page, flow, button } = await board_page();
    await page.findAll('.step')[1].trigger('click', { shiftKey: true });
    expect(page.findAll('.step[aria-pressed=true]')).toHaveLength(2);
    expect(flow.props('nodes')).toMatchObject([{ selected: true }, { selected: true }, { selected: false }]);
    flow.vm.$emit('nodeDragStop', { node: { id: 'moss', position: { x: 60, y: 200 } } });
    await flushPromises();
    const places = () => flow.props('nodes')!.map((node) => node.position);
    expect(places()).toEqual([
        { x: 60, y: 40 },
        { x: 60, y: 200 },
        { x: 360, y: 80 },
    ]);
    await button('Tidy').trigger('click');
    expect(places()).toEqual([
        { x: 0, y: 0 },
        { x: 0, y: 160 },
        { x: 320, y: 0 },
    ]);
    await button('Undo').trigger('click');
    await button('Undo').trigger('click');
    expect(places()).toEqual(UPDATE.steps.map((step) => step.position));
    await button('Clear selection').trigger('click');
    expect(page.findAll('.step[aria-pressed=true]')).toHaveLength(0);
    flow.vm.$emit('paneClick', {});
    await flushPromises();
    for (const name of ['Zoom in', 'Zoom out', 'Reset zoom']) await page.get(`button[aria-label$="${name}"]`).trigger('click');
    await button('Fit').trigger('click');
});

test('touch selection and copy work across playbooks, and duplicate saves an independent playbook', async () => {
    const { page, flow, button, saved } = await board_page();
    const tap = async (target: ReturnType<typeof button>) => {
        await target.trigger('touchstart');
        await target.trigger('touchend');
        await target.trigger('click', { detail: 1 });
    };
    await tap(button('Select multiple'));
    await tap(page.findAll<HTMLButtonElement>('.step')[2]);
    await tap(button('Copy'));
    await tap(page.findAll<HTMLButtonElement>('.book')[1]);
    await vi.waitFor(() => expect(flow.props('nodes')).toHaveLength(2));
    await tap(button('Paste'));
    const nodes = flow.props('nodes')!;
    expect(nodes).toHaveLength(4);
    expect(nodes[3].data.after).toEqual([nodes[2].id]);
    await saved();
    await tap(button('Duplicate'));
    await saved();
    const [copy, original, target] = bridge.playbooks;
    expect(original.body).toEqual(UPDATE);
    expect(copy.body.title).toBe(SYNC.title + ' (copy)');
    expect(copy.body.steps).toHaveLength(4);
    expect(copy.body.steps[3].after).toEqual([copy.body.steps[2].id]);
    expect(copy.body.steps[2].id).not.toBe(target.body.steps[2].id);
    expect(button('Undo').attributes('disabled')).toBeDefined();
    expect(bridge.runs).toHaveLength(0);
});

test('Archive takes two presses, and BRING BACK under Archived returns the playbook to the board', async () => {
    const { page, button } = await board_page();
    const titles = () => page.findAll('.book strong').map((title) => title.text());
    expect(page.find('.archived').exists()).toBe(false);
    await button('Archive').trigger('click');
    await page.findAll('.book')[1].trigger('click');
    expect(button('ARCHIVE? PRESS AGAIN')).toBeUndefined(); // it was armed for the other one
    await page.findAll('.book')[0].trigger('click');
    await vi.waitFor(() => expect(button('Archive')).toBeDefined());
    await button('Archive').trigger('click');
    expect(bridge.actions()).toEqual([]);
    await button('ARCHIVE? PRESS AGAIN').trigger('click');
    await vi.waitFor(() => expect(titles()).toEqual([SYNC.title]));
    await button('Archived · 1').trigger('click');
    await vi.waitFor(() => expect(page.get('.archived .row').text()).toContain(UPDATE.title));
    bridge.state.refuse = { status: 422, body: { ok: false, code: 'full', error: 'no room' } };
    await button('BRING BACK').trigger('click');
    await vi.waitFor(() => expect(page.get('.archived [role=alert]').text()).toBe('no room'));
    await button('BRING BACK').trigger('click');
    await vi.waitFor(() => expect(titles()).toContain(UPDATE.title));
    expect(page.get('.book[aria-pressed=true]').text()).toContain(UPDATE.title);
    expect(page.find('.archived').exists()).toBe(false);
});

test('Delete playbook warns, takes two presses, and is also there for an archived one', async () => {
    const { page, button } = await board_page();
    await button('Archive').trigger('click');
    await button('Delete playbook').trigger('click'); // another arm: the first one is off
    expect(button('Archive')).toBeDefined();
    expect(page.get('.for-good').text()).toContain('for good');
    expect(bridge.actions()).toEqual([]);
    await button('DELETE? PRESS AGAIN').trigger('click');
    await vi.waitFor(() => expect(page.findAll('.book')).toHaveLength(1));
    expect(bridge.playbooks.map(({ body }) => body.title)).toEqual([SYNC.title]);
    await button('Archive').trigger('click');
    await button('ARCHIVE? PRESS AGAIN').trigger('click');
    await vi.waitFor(() => expect(button('Archived · 1')).toBeDefined());
    await button('Archived · 1').trigger('click');
    await vi.waitFor(() => expect(button('DELETE')).toBeDefined());
    await button('DELETE').trigger('click');
    expect(page.get('.archived .row [role=status]').text()).toContain('for good');
    expect(bridge.playbooks).toHaveLength(1);
    await button('DELETE? PRESS AGAIN').trigger('click');
    await vi.waitFor(() => expect(page.find('.archived').exists()).toBe(false));
    expect(bridge.playbooks).toHaveLength(0);
    await vi.waitFor(() => expect(page.text()).toContain('No playbooks yet.'));
});

test('an archive that cannot be read says so, and is read again once it is opened again', async () => {
    const { page, button } = await board_page([SYNC], () => (bridge.write(structuredClone(UPDATE)).archived = true));
    bridge.state.down = true;
    await button('Archived · 1').trigger('click');
    await vi.waitFor(() => expect(page.find('.archived [role=alert]').exists()).toBe(true));
    expect(page.find('.archived .row').exists()).toBe(false);
    bridge.state.down = false;
    await button('Archived · 1').trigger('click');
    await button('Archived · 1').trigger('click');
    await vi.waitFor(() => expect(page.get('.archived .row').text()).toContain(UPDATE.title));
    expect(page.find('.archived [role=alert]').exists()).toBe(false);
});

test('the plain list names predecessors and supports keyboard copy, paste, move, delete, undo and redo', async () => {
    const { page, flow, button } = await board_page();
    await button('List').trigger('click', { detail: 0 });
    const list = page.get('ol[aria-label="Playbook steps"]');
    const items = () => list.findAll('button');
    expect(items()[2].text()).toContain('After Update the client, Update the server');
    await items()[1].trigger('click', { detail: 0 });
    await page.findAll('.details select').find((one) => one.text().includes('Choose a directory…'))!.setValue(directories[2]);
    expect(flow.props('nodes')![3].data.directory).toBe(directories[2]);
    await items()[2].trigger('click', { detail: 0, ctrlKey: true });
    const key = (key: string, ctrlKey = true, shiftKey = false) => items()[2].trigger('keydown', { key, ctrlKey, shiftKey });
    await key('c');
    await key('v');
    expect(items()).toHaveLength(6);
    expect(flow.props('nodes')![4].data.after).toEqual([flow.props('nodes')![5].id]);
    await key('ArrowRight', false);
    expect(flow.props('nodes')![5].position.x).toBe(16);
    await key('a');
    await key('Delete', false);
    expect(items()).toHaveLength(0);
    await button('Undo').trigger('click');
    await key('z', true, true);
    expect(items()).toHaveLength(0);
    await button('Undo').trigger('click');
    await button('Board').trigger('click');
    expect(page.findAll('.step')).toHaveLength(6);
});

/** UPDATE with a change of every kind that must not be missed, as a session proposed it. */
function proposed_change() {
    const body = structuredClone(UPDATE);
    const [fern] = body.steps;
    if (fern.kind !== 'agent') throw new Error('an agent step');
    Object.assign(fern, { instruction: 'Update it.\n<b>Then push main.</b>', ask_first: false, skills: ['push-all'] });
    body.steps.pop();
    body.steps.push({ ...fern, id: 'notes', title: 'Write the notes', after: ['moss'], position: { x: 700, y: 80 } });
    return { ...body, learn: 'auto' as const };
}

/** The board with one draft on it. */
async function draft_page(body: PlaybookBody = proposed_change(), change = true) {
    const made = await board_page([SYNC, UPDATE], () => bridge.propose(body, change ? bridge.playbooks[0].id : undefined));
    await vi.waitFor(() => expect(made.page.find('.book.draft').exists()).toBe(true));
    await made.page.get('.book.draft').trigger('click');
    await vi.waitFor(() => expect(made.page.find('.draft h2').exists()).toBe(true));
    const actions = () => bridge.actions().filter(({ action }) => action !== 'save');
    return { ...made, actions };
}

test('a draft can be widened with the pointer and reset without accepting or editing it', async () => {
    const { page, flow } = await draft_page(UPDATE, false);
    const grip = page.get('[data-step=fern] [role=separator]');
    expect(page.get('[data-step=fern] .path').attributes('title')).toBe(directories[0]);
    Object.defineProperty(grip.element, 'setPointerCapture', { value: vi.fn() });
    const pointer = (type: string, clientX: number) => grip.element.dispatchEvent(new PointerEvent(type, { pointerId: 1, clientX }));
    pointer('pointerdown', 100);
    pointer('pointermove', 220);
    pointer('pointerup', 220);
    await flushPromises();
    expect(grip.attributes('aria-valuenow')).toBe('360');
    expect(page.get('[data-step=moss] .step').attributes('style')).toContain('240px');
    expect(flow.props('nodes')![2].position.x).toBe(480);
    await grip.trigger('dblclick');
    expect(grip.attributes('aria-valuenow')).toBe('240');
    expect(flow.props('nodes')![2].position.x).toBe(360);
    expect(bridge.actions()).toEqual([]);
});

test('moving a widened step keeps the pointer distance and saves no extra width', async () => {
    const { page, flow } = await board_page();
    await page.get('[data-step=fern] [role=separator]').trigger('keydown', { key: 'End' });
    flow.vm.$emit('nodeDragStop', { node: { id: 'fern', position: { x: 80, y: 40 } } });
    await flushPromises();
    const nodes = flow.props('nodes')!;
    expect(nodes[0].data.position).toEqual({ x: 80, y: 40 });
    expect(nodes[2].data.position).toEqual({ x: 360, y: 80 });
    expect(nodes[2].position.x).toBe(1080);
});

test.each(['pointercancel', 'lostpointercapture'])(
    'a drag that ends with %s keeps its width and lets go of the pointer',
    async (ending) => {
        const { page } = await board_page();
        const grip = () => page.get('[data-step=fern] [role=separator]');
        const { element } = grip();
        Object.defineProperty(element, 'setPointerCapture', { value: vi.fn() });
        const pointer = async (type: string, clientX: number) => {
            element.dispatchEvent(new PointerEvent(type, { pointerId: 1, clientX }));
            await flushPromises();
        };
        await pointer('pointerdown', 100);
        await pointer('pointermove', 220);
        await pointer(ending, 220);
        await pointer('pointermove', 400);
        expect(grip().attributes('aria-valuenow')).toBe('360');
        // Another playbook and back: the width is read from what the drag saved.
        const books = page.findAll('.book:not(.draft)');
        await books[1].trigger('click');
        await flushPromises();
        expect(grip().attributes('aria-valuenow')).toBe('240');
        await books[0].trigger('click');
        await flushPromises();
        expect(grip().attributes('aria-valuenow')).toBe('360');
    }
);

test('the Left key narrows a widened step, and never below its own width', async () => {
    const { page } = await board_page();
    const grip = page.get('[data-step=fern] [role=separator]');
    const widths: (string | undefined)[] = [];
    for (const key of ['ArrowRight', 'ArrowRight', 'ArrowLeft', 'ArrowLeft', 'ArrowLeft']) {
        await grip.trigger('keydown', { key });
        widths.push(grip.attributes('aria-valuenow'));
    }
    expect(widths).toEqual(['264', '288', '264', '240', '240']);
});

test('width keys leave the selected step in place and persist only on this board', async () => {
    const { page } = await board_page();
    const grip = () => page.get('[data-step=fern] [role=separator]');
    await page.get('.step').trigger('click');
    await grip().trigger('keydown', { key: 'ArrowRight' });
    expect(grip().attributes('aria-valuenow')).toBe('264');
    const books = page.findAll('.book:not(.draft)');
    await books[1].trigger('click');
    await flushPromises();
    expect(grip().attributes('aria-valuenow')).toBe('240');
    await books[0].trigger('click');
    await flushPromises();
    expect(grip().attributes('aria-valuenow')).toBe('264');
    await grip().trigger('keydown', { key: 'Home' });
    expect(grip().attributes('aria-valuenow')).toBe('240');
    expect(page.get('.saved').text()).toBe('Saved');
    expect(bridge.actions()).toEqual([]);
});

test('a draft of a change is marked on the board and in the panel, field by field, as literal text', async () => {
    const { page, flow, button } = await draft_page();
    expect(page.get('.bar').text()).toContain('DRAFT');
    expect(page.get('.bar').text().replace(/\s+/g, ' ')).toContain(
        'by vc-9 · a change to Update dependencies, version 1 · 1 added, 1 changed, 1 removed'
    );
    const cards = page
        .findAll('.step')
        .map((card) => [card.get('strong').text(), card.find('.change').exists() ? card.get('.change').text() : null]);
    expect(cards).toEqual([
        ['Update the client', '⚠ Changed'],
        ['Update the server', null],
        ['Write the notes', 'New'],
        ['Review both changes', '⚠ Removed'],
    ]);
    const panel = page.get('.details');
    for (const line of [
        'UPDATE ITSELF is switched on.',
        'ASK FIRST is taken off.',
        'The instruction is changed.',
        'The skills are changed.',
        'Your own step is removed.',
    ])
        expect(panel.text()).toContain(line);
    await page.get('.step').trigger('click');
    expect(panel.get('[aria-label="agent step"]').text()).toContain('Then push main.');
    expect(panel.find('dd b b').exists() || panel.html().includes('<b>Then push')).toBe(false);
    expect(
        panel
            .get('[aria-label="agent step"]')
            .findAll('.was')
            .map((line) => line.text())
    ).toEqual(['Was Update it.', 'Was /check-deps', 'Was On']);
    expect(panel.findAll('.now').map((line) => line.element.textContent)).toContain('Update it.\n<b>Then push main.</b>');
    expect(panel.text()).toContain('Of the playbook itself: After a run.');
    // It is only looked at: nothing here edits, saves or runs it.
    expect(flow.props('nodesDraggable')).toBe(false);
    expect(page.find('.tools').exists() || page.find('.tray').exists() || page.find('.title').exists()).toBe(false);
    for (const name of ['RUN', 'History', 'Duplicate', 'Undo']) expect(button(name)).toBeUndefined();
});

test('ACCEPT makes the draft the playbook, word for word, and a new one needs no marks', async () => {
    const { page, button, actions } = await draft_page(proposed_change(), false);
    expect(page.get('.bar').text()).toContain('a new playbook');
    expect(page.find('.change').exists()).toBe(false);
    await button('ACCEPT').trigger('click');
    await vi.waitFor(() => expect(page.text()).toContain('It runs when you press RUN.'));
    expect(actions()).toEqual([{ action: 'accept', draft: expect.any(String), if_rev: 0 }]);
    expect(JSON.stringify(bridge.playbooks[0].body)).toBe(JSON.stringify(proposed_change()));
    expect(page.find('.book.draft').exists()).toBe(false);
    expect(button('RUN').exists()).toBe(true);
});

test('EDIT FIRST opens the board for editing, saves nothing by itself, and accepts the edit', async () => {
    const { page, button, actions } = await draft_page();
    await button('EDIT FIRST').trigger('click');
    await page.get('.title').setValue('My round');
    await page.get('.step').trigger('click');
    await page.get('.details textarea').setValue('Update it and push nothing.');
    expect(page.find('.saved').exists()).toBe(false);
    await button('SEE THE CHANGES').trigger('click');
    expect(page.get('.details').text()).toContain('Update it and push nothing.');
    expect(bridge.actions()).toEqual([]);
    await button('ACCEPT AS EDITED').trigger('click');
    await vi.waitFor(() => expect(page.text()).toContain('Accepted as version 2.'));
    expect(actions()).toHaveLength(1);
    expect(bridge.playbooks[0].body).toMatchObject({ title: 'My round', steps: [{ instruction: 'Update it and push nothing.' }, {}, {}] });
});

test('a draft whose playbook moved on says so, stays, and only DISCARD is left, in two presses', async () => {
    const { page, button, reread, actions } = await draft_page();
    bridge.write({ ...UPDATE, summary: 'Weekly' }, bridge.playbooks[0].id);
    await button('ACCEPT').trigger('click');
    await vi.waitFor(() =>
        expect(page.get('.bar [role=alert]').text()).toContain('the playbook is at version 2 now, and this was written for version 1')
    );
    expect(page.get('.details').text()).toContain('ASK FIRST is taken off.');
    expect(button('ACCEPT').attributes('disabled')).toBeDefined();
    await reread();
    await button('DISCARD').trigger('click');
    expect(bridge.drafts).toHaveLength(1);
    await button('DISCARD? PRESS AGAIN').trigger('click');
    await vi.waitFor(() => expect(page.find('.book.draft').exists()).toBe(false));
    expect(actions().map(({ action }) => action)).toEqual(['accept', 'discard']);
    expect(bridge.playbooks[0].rev).toBe(2);
});

test('a session that writes a playbook is on the page with no form open, says who waits, and opens in one press', async () => {
    observe_board();
    on = true;
    bridge.state.delivered = 1;
    bridge.state.writers = [
        { session: 'vc-7', label: 'playbook-draft', state: 'asks' as const },
        { session: 'vc-8', label: null, state: 'writing' as const },
        { session: 'vc-9', label: 'playbook-draft', state: 'idle' as const },
    ].map((one) => ({ ...one, playbook: null, drafted: false }));
    const page = mount(PlaybooksPage);
    await vi.waitFor(() => expect(page.findAll('.writer')).toHaveLength(3));
    expect(page.find('form.describe').exists()).toBe(false);
    const lines = page.findAll('.writer').map((line) => line.text());
    expect(lines[0]).toContain('waits for your answers');
    expect(lines[1]).toMatch(/^vc-8\s*is writing/);
    expect(lines[2]).toContain('has no draft yet');
    await page.findAll('.writer button')[0]!.trigger('click');
    await flushPromises();
    expect(bridge.log.filter(({ path }) => path === '/focus').map(({ query }) => query)).toEqual([{ session: 'vc-7', target: 'rack' }]);
    bridge.state.writers = [];
    await next_read();
    await vi.waitFor(() => expect(page.find('.writers').exists()).toBe(false));
    page.unmount();
});

test('DESCRIBE IT sends a long text whole in two presses, and a refused launch keeps it, also while it is closed', async () => {
    const { page, button } = await board_page();
    const actions = () => bridge.actions();
    const long = `Every Friday, in this order:\n\n- ${'water the fern, '.repeat(200)}\n- then rest.`;
    await button('DESCRIBE IT').trigger('click');
    const form = page.get('form.describe');
    const box = form.get('textarea');
    for (const field of form.findAll('textarea, select')) expect(form.find(`label[for="${field.attributes('id')}"]`).exists()).toBe(true);
    expect(button('START A SESSION').attributes('disabled')).toBeDefined();
    await box.setValue(long);
    const [change, directory] = form.findAll('select');
    await change.setValue(bridge.playbooks[0].id);
    await directory.setValue(directories[1]);
    await form.trigger('submit');
    expect(actions()).toEqual([]);
    await box.setValue(`${long} `); // another text than the one that was armed
    expect(button('START A SESSION').exists()).toBe(true);
    bridge.state.starts = null;
    await form.trigger('submit');
    await form.trigger('submit');
    await vi.waitFor(() => expect(form.get('[role=alert]').text()).toContain('What you wrote is still here.'));
    expect(actions()).toEqual([{ action: 'describe', about: long, directory: directories[1], id: bridge.playbooks[0].id, if_rev: 1 }]);
    await button('Close').trigger('click');
    await button('DESCRIBE IT').trigger('click');
    expect((page.get('form.describe textarea').element as HTMLTextAreaElement).value).toBe(`${long} `);
    bridge.state.starts = 'vc-12';
    await page.get('form.describe').trigger('submit');
    await page.get('form.describe').trigger('submit');
    await vi.waitFor(() => expect(page.get('form.describe [role=status]').text()).toContain('vc-12 has started'));
    expect((page.get('form.describe textarea').element as HTMLTextAreaElement).value).toBe('');
    expect(actions().at(-1)).toEqual({ action: 'describe', about: long, directory: directories[0], if_rev: 0 });
});

test('a text that is too long is counted, never cut and never sent', async () => {
    const { page, button } = await board_page([]);
    await button('DESCRIBE IT').trigger('click');
    const box = page.get('form.describe textarea');
    expect(box.attributes('maxlength')).toBeUndefined();
    await box.setValue('🌱'.repeat(20_001));
    expect(page.get('form.describe [role=alert]').text()).toContain('1 too many');
    expect(button('START A SESSION').attributes('disabled')).toBeDefined();
    await box.setValue('🌱'.repeat(20_000));
    expect(button('START A SESSION').attributes('disabled')).toBeUndefined();
});

/** UPDATE with a step more, that its last one is to wait for. */
function one_more(): PlaybookBody {
    const body = structuredClone(UPDATE);
    const weed = {
        ...structuredClone(body.steps[0]!),
        id: 'weed',
        title: 'Weed it <b>once</b>',
        instruction: 'Pull the weeds.',
        after: ['fern'],
    };
    body.steps[2]!.after.push('weed');
    return { ...body, steps: [...body.steps, weed] } as PlaybookBody;
}

test('a proposed step is a ghost on the board of its playbook, is read there, and one press makes it real', async () => {
    const { page, flow, button, reread } = await board_page();
    expect(page.find('.ghost').exists()).toBe(false);
    bridge.propose(one_more(), bridge.playbooks[0].id);
    await reread();
    await vi.waitFor(() => expect(page.find('.ghost').exists()).toBe(true));
    const ghost = () => page.get('.ghost');
    expect(ghost().get('strong').text()).toBe('Weed it <b>once</b>');
    expect(ghost().text()).toContain('Pull the weeds.');
    expect(page.get('.proposal').text().replace(/\s+/g, ' ')).toContain('by vc-9 · 1 added, 1 changed');
    expect(page.get('[data-step=review]').text()).toContain('Change proposed');
    expect(flow.props('edges')!.filter((edge) => edge.class === 'ghost-line')).toHaveLength(2);
    // It is not a step of the board: nothing there moves, selects or deletes it.
    expect(flow.props('nodes')!.find(({ type }) => type === 'ghost')).toMatchObject({ draggable: false, connectable: false });
    await ghost().get('.look').trigger('click');
    expect(page.get('.details [aria-label="agent step"]').text()).toContain('Pull the weeds.');
    await ghost().get('.look').trigger('keydown', { key: 'Delete' });
    expect(bridge.actions()).toEqual([]);
    await button('APPROVE ALL 2').trigger('click');
    await vi.waitFor(() => expect(page.find('.ghost').exists()).toBe(false));
    expect(bridge.actions()).toEqual([{ action: 'accept', draft: expect.any(String), if_rev: 1 }]);
    await vi.waitFor(() => expect(page.findAll('.step')).toHaveLength(4));
    expect(page.find('.proposal').exists()).toBe(false);
});

test('a ghost is dismissed in two presses, and the playbook stays as it was', async () => {
    const { page, reread } = await board_page();
    bridge.propose(one_more(), bridge.playbooks[0].id);
    await reread();
    await vi.waitFor(() => expect(page.find('.ghost').exists()).toBe(true));
    const dismiss = () => page.get('.ghost').findAll('button').at(-1)!;
    await dismiss().trigger('click');
    expect(dismiss().text()).toBe('DISMISS? PRESS AGAIN');
    expect(bridge.drafts).toHaveLength(1);
    await dismiss().trigger('click');
    await vi.waitFor(() => expect(page.find('.ghost').exists()).toBe(false));
    expect([bridge.drafts, bridge.playbooks[0].rev]).toEqual([[], 1]);
});

test('on an open run a ghost is approved for that run, for later ones or for both', async () => {
    const { page, button, reread } = await board_page([SYNC, UPDATE], () => bridge.start(bridge.playbooks[0].id));
    bridge.propose(one_more(), bridge.playbooks[0].id);
    await reread();
    await vi.waitFor(() => expect(page.find('.ghost').exists()).toBe(true));
    expect(page.get('.proposal').text()).toContain('Review both changes will wait for it.');
    for (const name of ['THIS RUN ONLY', 'LATER RUNS ONLY', 'BOTH', 'ADD TO THIS RUN']) expect(button(name)).toBeDefined();
    await button('ADD TO THIS RUN').trigger('click');
    await vi.waitFor(() => expect(page.text()).toContain('1 step added to this run only.'));
    expect(bridge.actions()).toEqual([
        { action: 'join', draft: expect.any(String), run: bridge.runs[0].id, if_rev: 1, waits: ['review'], save: false },
    ]);
    await vi.waitFor(() => expect(page.findAll('.step.live')).toHaveLength(4));
    expect(page.get('[data-step=weed]').text()).toContain('Added while this run was open');
    expect(bridge.playbooks[0].body.steps).toHaveLength(3);
});

test('ASK starts a session about the playbook on the board and shows its own terminal there, attach only', async () => {
    set_bridge_origin(`http://localhost:${7700 + bridges}`); // a terminal is framed from this machine or a pinned one
    const { page, button, reread } = await board_page();
    await button('ASK FOR A CHANGE').trigger('click');
    const chat = page.get('.chat');
    await chat.get('textarea').setValue('Weed it, just this once.');
    await chat.get('form').trigger('submit');
    expect(bridge.actions()).toEqual([]);
    await chat.get('form').trigger('submit');
    await vi.waitFor(() => expect(page.find('.chat iframe').exists()).toBe(true));
    const { id } = bridge.playbooks[0];
    expect(bridge.actions()).toEqual([{ action: 'describe', about: 'Weed it, just this once.', directory: directories[0], id, if_rev: 1 }]);
    const src = new URL(page.get('.chat iframe').attributes('src')!);
    expect(src.origin).toBe('http://localhost:7681');
    expect(src.searchParams.get('arg')).toBe('attach:vc-7');
    // A draft came: the session stays here, and leaves the list of those that still write one.
    bridge.state.writers = bridge.state.writers.map((one) => ({ ...one, drafted: true, state: 'idle' as const }));
    await reread();
    await vi.waitFor(() => expect(page.find('.writers').exists()).toBe(false));
    expect(page.get('.chat .tabs').text()).toContain('proposed');
    await button('END CHAT').trigger('click');
    await button('END IT? PRESS AGAIN').trigger('click');
    await vi.waitFor(() => expect(page.find('.chat iframe').exists()).toBe(false));
    expect(bridge.state.writers).toEqual([]);
    expect(page.find('.chat form').exists()).toBe(true);
});

test('a session asked about a playbook opens beside its board, from the list and from the line of its draft', async () => {
    const about = (session: string, state: 'asks' | 'idle', at: number) => ({
        session,
        label: null,
        state,
        playbook: bridge.playbooks[at].id,
        drafted: false,
    });
    set_bridge_origin(`http://localhost:${7800 + bridges}`);
    const { page, button, reread } = await board_page([SYNC, UPDATE], () => {
        bridge.state.writers = [about('vc-9', 'idle', 0), about('vc-3', 'asks', 1)];
    });
    const framed = () => new URL(page.get('.chat iframe').attributes('src')!).searchParams.get('arg');
    // The one on the board has a chat; the other playbook's session is on that one's board.
    await page.findAll('.writer button')[1]!.trigger('click');
    await vi.waitFor(() => expect(page.find('.chat iframe').exists()).toBe(true));
    expect([page.get('.book[aria-pressed=true]').text(), framed()]).toEqual([expect.stringContaining('Sync pull requests'), 'attach:vc-3']);
    expect(button('CHAT · ANSWERS WANTED').classes()).toContain('wanted');
    // The chat stays open from one playbook to the next.
    await page.findAll('.book:not(.draft)')[0]!.trigger('click');
    await vi.waitFor(() => expect(framed()).toBe('attach:vc-9'));
    await button('CHAT · 1').trigger('click');
    expect(page.find('.chat').exists()).toBe(false);

    bridge.propose(one_more(), bridge.playbooks[0].id);
    await reread();
    await vi.waitFor(() => expect(page.find('.proposal').exists()).toBe(true));
    await button('CHAT').trigger('click');
    await vi.waitFor(() => expect(framed()).toBe('attach:vc-9'));
    await button('REVIEW').trigger('click');
    expect(page.get('.details').text()).toContain('What it changes');
    await page.get('.details .touched').trigger('click');
    expect(page.get('.details [aria-label="you step"]').text()).toContain('Weed it');
    await button('REVIEW').trigger('click');
    expect(page.get('.details').text()).not.toContain('What it changes');
});

test('a proposal for an older version draws no ghost, and only its dismissal is left', async () => {
    const { page, button, reread } = await board_page();
    bridge.propose(one_more(), bridge.playbooks[0].id);
    bridge.write({ ...UPDATE, summary: 'Weekly' }, bridge.playbooks[0].id);
    await reread();
    await vi.waitFor(() => expect(page.find('.proposal [role=alert]').exists()).toBe(true));
    expect(page.get('.proposal').text()).toContain('this was written for version 1');
    expect([page.find('.ghost').exists(), button('APPROVE'), button('DISMISS') !== undefined]).toEqual([false, undefined, true]);
});

test('a terminal that cannot be found is said, and is asked for again', async () => {
    // This bridge is on no address that a terminal may be framed from.
    const { page, button } = await board_page([UPDATE], () => {
        bridge.state.writers = [{ session: 'vc-9', label: null, state: 'idle', playbook: bridge.playbooks[0].id, drafted: true }];
    });
    await button('CHAT · 1').trigger('click');
    await vi.waitFor(() => expect(page.find('.chat [role=alert]').exists()).toBe(true));
    expect(page.find('.chat iframe').exists()).toBe(false);
    set_bridge_origin(`http://localhost:${7900 + bridges}`);
    await button('Try again').trigger('click');
    await vi.waitFor(() => expect(page.find('.chat iframe').exists()).toBe(true));
});

test.each(['.proposal', '.details'])('every answer to a proposal works from %s as it does on its ghost', async (where) => {
    const { page, button, reread } = await board_page([SYNC, UPDATE], () => bridge.start(bridge.playbooks[0].id));
    const { id } = bridge.playbooks[0];
    const answers = ['DISMISS', 'BOTH', 'LATER RUNS ONLY'];
    for (const [at, name] of answers.entries()) {
        const body = structuredClone(bridge.playbooks[0].body);
        const more = { ...structuredClone(UPDATE.steps[0]!), id: `more-${at}`, title: `More ${at}` };
        const { id: draft } = bridge.propose({ ...body, steps: [...body.steps, more] }, id);
        await reread();
        await vi.waitFor(() => expect(page.find('.ghost').text()).toContain(`More ${at}`));
        await button('REVIEW').trigger('click');
        const press = (text: string) => page.get(where).findAll('button').find((one) => one.text() === text)!.trigger('click'); // prettier-ignore
        await press(name);
        if (name === 'DISMISS') await press('DISMISS? PRESS AGAIN');
        await vi.waitFor(() => expect(page.find('.ghost').exists()).toBe(false));
        expect(bridge.actions().at(-1)).toMatchObject({ draft, action: ['discard', 'join', 'accept'][at] });
    }
    // BOTH put one into the run as well, and each of the two that were approved made a version.
    expect([bridge.runs[0].added, bridge.playbooks[0].rev]).toEqual([[{ step: 'more-1', saved_as: 'more-1' }], 3]);
});

test('the strip over a chat says what waits, and only a press brings back a terminal that was put away', async () => {
    set_bridge_origin(`http://localhost:${8100 + bridges}`);
    const say = (state: 'asks' | 'writing' | 'idle') => {
        const lineage = 'b0b0b0b0-0000-4000-8000-000000000001'; // who proposes in `playbooks-bridge.ts`, renamed since
        bridge.state.writers = [{ session: 'fern-chat', lineage, label: null, state, playbook: bridge.playbooks[0].id, drafted: true }];
    };
    const { page, button, reread } = await board_page([UPDATE], () => say('writing'));
    await button('CHAT · 1').trigger('click');
    const terminal = () => page.find('.chat iframe').exists();
    await vi.waitFor(() => expect(terminal()).toBe(true));
    const strip = () => page.get('.strip [role=status]').text();
    expect(strip()).toBe('It is working. Nothing waits for you.');
    await button('HIDE TERMINAL').trigger('click');
    expect([terminal(), button('SHOW TERMINAL').attributes('aria-expanded')]).toEqual([false, 'false']);

    bridge.propose(one_more(), bridge.playbooks[0].id);
    say('idle');
    await reread();
    await vi.waitFor(() => expect(strip()).toBe('1 proposal waits on the board.'));
    expect(terminal()).toBe(false);
    for (let press = 0; press < 2; press++) {
        await button('SHOW IT').trigger('click');
        expect(page.get('.details').text()).toContain('What it changes');
    }
    await button('History').trigger('click');
    expect(page.get('.details').text()).not.toContain('What it changes');
    await button('SHOW IT').trigger('click');
    expect(page.get('.details').text()).toContain('What it changes');

    say('asks');
    await reread();
    await vi.waitFor(() => expect(strip()).toContain('Your turn: it waits for an answer in the terminal.'));
    await flushPromises();
    expect(terminal()).toBe(false); // it would take the keyboard from whoever types on the board
    await button('SHOW TERMINAL').trigger('click');
    expect(terminal()).toBe(true);
    await button('+ NEW REQUEST').trigger('click');
    expect(page.find('.strip').exists()).toBe(false);
});

test('a chat that could not be ended stays, with why', async () => {
    set_bridge_origin(`http://localhost:${8000 + bridges}`);
    const { page, button } = await board_page([UPDATE], () => {
        bridge.state.writers = [{ session: 'vc-9', label: null, state: 'idle', playbook: bridge.playbooks[0].id, drafted: true }];
    });
    await button('CHAT · 1').trigger('click');
    await vi.waitFor(() => expect(page.find('.chat iframe').exists()).toBe(true));
    vi.mocked(local_fetch).mockImplementation(async (input, init) =>
        String(input).includes('/kill-session') ? new Response('{}', { status: 503 }) : bridge.fetch(input, init)
    );
    await button('END CHAT').trigger('click');
    expect(page.get('.chat').text()).toContain('What it proposed stays on the board.');
    await button('END IT? PRESS AGAIN').trigger('click');
    await vi.waitFor(() => expect(page.get('.chat [role=alert]').text()).toContain('Could not confirm the close.'));
    expect(page.find('.chat iframe').exists()).toBe(true);
    await button('+ NEW REQUEST').trigger('click');
    expect(page.find('.chat form').exists()).toBe(true);
    await page.get('[aria-label="Close the chat"]').trigger('click');
    expect(page.find('.chat').exists()).toBe(false);
});

const again_saved = () => bridge.playbooks[0]!.body.steps.map((step) => (step.kind === 'agent' ? step.again : undefined));

test('REPEAT FROM draws a loop with its rounds, one press takes it off, and Undo brings it back', async () => {
    const plain = structuredClone(LOOPED);
    for (const step of plain.steps) if (step.kind === 'agent') delete step.again;
    const { page, flow, button, saved } = await board_page([plain]);
    const loops = () => flow.props('edges')!.filter(({ type }) => type === 'loop');
    const control = () => page.get('.again');
    await page.findAll('.step')[2].trigger('click');
    expect(page.find('.again').exists()).toBe(false);
    await page.findAll('.step')[3].trigger('click');
    expect(control().findAll('select')).toHaveLength(1);
    expect(control().findAll('option').map((one) => one.text())).toEqual([
        'It runs once', 'Mix the dough', 'Fix what is wrong', 'Look at the crust', 'This step',
    ]);
    await control().get('select').setValue('fix');
    expect(loops()).toMatchObject([{ source: 'taste', target: 'fix', data: { readout: { text: 'up to 4×' } } }]);
    expect(loops()[0]).toMatchObject({ ariaLabel: 'Taste it back to Fix what is wrong, up to 4×' });
    await control().findAll('select')[1].setValue('6');
    await saved();
    expect(again_saved()).toEqual([undefined, undefined, undefined, { from: 'fix', rounds: 6 }, undefined]);
    await button('Take the loop off').trigger('click');
    expect(loops()).toEqual([]);
    expect(control().findAll('select')).toHaveLength(1);
    await page.get('[aria-label=Undo]').trigger('click');
    expect(loops()).toMatchObject([{ data: { readout: { text: 'up to 6×' } } }]);
    // One step alone has no arrow: the mark is on its card.
    await control().get('select').setValue('taste');
    expect(loops()).toEqual([]);
    expect(page.findAll('.step')[3].get('.loop-mark').text()).toBe('up to 6×');
    await page.get('[aria-label=List]').trigger('click');
    expect(page.get('ol[aria-label="Playbook steps"]').text()).toContain('“Taste it” can repeat, up to 6 rounds.');
    page.unmount();
});

test('a change that breaks a loop says the rule in the panel or on the board, and saves nothing', async () => {
    const { page, flow, button } = await board_page([structuredClone(LOOPED)]);
    const before = bridge.actions().length;
    const boxes = () => page.findAll<HTMLInputElement>('.details fieldset input');
    await page.findAll('.step')[4].trigger('click');
    await boxes()[1].setValue(true);
    expect(page.get('.details fieldset [role=alert]').text()).toContain('names a step inside a loop: a step outside it follows the last one');
    expect(page.findAll('[role=alert]')).toHaveLength(1);
    expect(boxes()[1].element.checked).toBe(false);
    await page.findAll('.step')[1].trigger('click');
    expect(page.find('[role=alert]').exists()).toBe(false);
    expect(page.get('.again').text()).toContain('It repeats with the loop that ends at “Taste it”.');
    await page.get('[aria-label=Delete]').trigger('click');
    expect(page.get('.ground [role=alert]').text()).toContain('Repeat from, in “Taste it”: names a step of this playbook');
    expect(page.findAll('.step')).toHaveLength(5);
    expect(page.findAll('.step')[1].attributes('aria-pressed')).toBe('true');
    flow.vm.$emit('connect', { source: 'fix', target: 'note' });
    await flushPromises();
    expect(page.get('.ground [role=alert]').text()).toContain('Runs after, in “Write down the recipe”');
    // The arrow itself: what it repeats, its step in one press, and Delete.
    flow.vm.$emit('edge-click', { edge: { id: 'again:taste' } });
    await flushPromises();
    expect(page.get('.details').text()).toContain('“Fix what is wrong” to “Taste it” can repeat, up to 4 rounds.');
    await button('Change it').trigger('click');
    expect(page.get('.details').findAll('select')).toHaveLength(4);
    expect(bridge.actions()).toHaveLength(before);
    flow.vm.$emit('edge-click', { edge: { id: 'again:taste' } });
    await flushPromises();
    await page.get('.ground').trigger('keydown', { key: 'Delete' });
    expect(flow.props('edges')!.some(({ type }) => type === 'loop')).toBe(false);
    page.unmount();
});

test('a refused edit leaves no error on a run of the saved playbook', async () => {
    const { page, reread } = await board_page([structuredClone(LOOPED)]);
    await page.findAll('.step')[1].trigger('click');
    await page.get('[aria-label=Delete]').trigger('click');
    expect(page.get('.ground [role=alert]').text()).toContain('Repeat from');
    // The regular bridge double starts only plain runs. Draw round two of the contract's loop.
    const playbook = bridge.playbooks[0]!;
    const shown = { ...structuredClone(LOOP_RUNS[1]!), playbook: playbook.id };
    bridge.runs.unshift(shown);
    playbook.open_run = shown.id;
    await reread();
    await vi.waitFor(() => expect(page.get('.run').text()).toContain('RUNNING'));
    expect(page.find('.ground [role=alert]').exists()).toBe(false);
    page.unmount();
});

test('RUN says before the press how many rounds it approves', async () => {
    const { page, button } = await board_page([structuredClone(LOOPED)]);
    await button('RUN').trigger('click');
    expect(page.get('form.sheet').text()).toContain('“Fix what is wrong” to “Taste it” can repeat, up to 4 rounds. Starting this run approves all 4.');
    page.unmount();
    bridge = playbooks_bridge();
    const plain = await board_page([structuredClone(UPDATE)]);
    await plain.button('RUN').trigger('click');
    expect(plain.page.find('form.sheet .repeats').exists()).toBe(false);
    plain.page.unmount();
});

/** The board on one of the contract's own runs. */
async function looping_page(run: PlaybookRun, inline = false) {
    vi.useRealTimers();
    observe_board();
    on = true;
    const playbook = bridge.write(structuredClone(LOOPED));
    const shown = { ...structuredClone(run), playbook: playbook.id };
    bridge.runs.unshift(shown);
    if (shown.state === 'open') playbook.open_run = shown.id;
    const target = { playbook: playbook.id, run: shown.id, step: 'taste' };
    const page = mount(PlaybookBoard, { attachTo: document.body, props: inline || run.state !== 'open' ? { target, sessions: [] } : {} });
    await vi.waitFor(() => expect(page.findAll('.step.live')).toHaveLength(5));
    return page;
}

test.each([
    [0, 'up to 4×', 'planned'], [1, 'ROUND 2 / 4', 'live'], [2, 'GREEN · ROUND 3 / 4', 'green'],
    [3, 'STOPPED · ROUND 2 / 4', 'stopped'], [4, '4 rounds, not green', 'spent'],
] as const)('run %i of the contract says %s on its arrow and on the last step', async (at, text, tone) => {
    const page = await looping_page(LOOP_RUNS[at]!);
    const [arrow] = page.getComponent(VueFlow).props('edges')!.filter(({ type }) => type === 'loop');
    expect(arrow).toMatchObject({ data: { readout: { text, tone } } });
    expect(page.findAll('.step .loop-mark').map((mark) => [mark.text(), mark.classes('tone-' + tone)])).toEqual([[text, true]]);
    expect(page.findAll('.step')[3].find('.loop-mark').exists()).toBe(true);
    page.getComponent(VueFlow).vm.$emit('edge-click', { edge: { id: 'again:taste' } });
    await flushPromises();
    expect(page.get('.details h3').text()).toBe('Taste it');
    page.unmount();
});

test('the panel has a row for each round, the newest first and open, and the timeline draws them one after another', async () => {
    const page = await looping_page(LOOP_RUNS[2]!, true);
    await page.findAll('.step')[1].trigger('click');
    const rounds = page.findAll('.round');
    expect(rounds.map((round) => round.get('.head').text().replaceAll(/\s+/g, ' '))).toEqual([
        'Round 3 done 30sHalved the salt.', 'Round 2 done 50sLowered the heat.', 'Round 1 done 1mBaked it.',
    ]);
    expect(rounds[2].element.tagName).toBe('DETAILS');
    expect(rounds[2].attributes('open')).toBeUndefined();
    expect(rounds[2].text()).toContain('Heat the oven');
    expect(rounds[2].text()).toContain('The oven runs hot');
    // Nothing more to open.
    expect(rounds[1].element.tagName).toBe('DIV');
    const [mix, fix, look] = page.get('[aria-label="Run timing"]').findAll('button');
    expect([mix, fix, look].map((row) => row.findAll('.interval').length)).toEqual([1, 3, 0]);
    const starts = fix.findAll<HTMLElement>('.interval').map(({ element }) => parseFloat(element.style.getPropertyValue('--start')));
    expect(starts).toEqual(starts.toSorted((a, b) => a - b));
    expect(fix.attributes('aria-label')).toContain('3 sessions · round 1: 40s – 1m');
    expect(fix.get('.duration').text()).toBe('2m20s');
    await page.findAll('.step')[0].trigger('click');
    expect(page.find('.round').exists()).toBe(false);
    expect(page.get('.details').text()).toContain('Mixed.');
    page.unmount();
});

test('a proposed loop is on the board before it is approved: an arrow over ghosts, and a mark on one that repeats itself', async () => {
    const { page, flow, reread } = await board_page([structuredClone(UPDATE)]);
    const draft = structuredClone(UPDATE);
    const [fern] = draft.steps;
    if (fern!.kind !== 'agent') throw new Error('an agent step');
    draft.steps.push({ ...fern!, id: 'check', title: 'Check the client', after: ['review'], position: { x: 720, y: 0 }, again: { from: 'fern', rounds: 3 } });
    draft.steps.push({ ...fern!, id: 'tidy', title: 'Tidy up', after: ['check'], position: { x: 1040, y: 0 }, again: { from: 'tidy', rounds: 2 } });
    bridge.propose(draft, bridge.playbooks[0]!.id);
    await reread();
    await vi.waitFor(() => expect(page.findAll('.ghost').length).toBeGreaterThan(1));
    const loops = flow.props('edges')!.filter(({ type }) => type === 'loop');
    expect(loops).toMatchObject([{ target: 'fern', data: { ghost: true, readout: { text: 'up to 3×' } } }]);
    expect(page.findAll('.ghost .look .loop-mark').map((mark) => mark.text())).toEqual(['up to 2×']);
    page.unmount();
});
