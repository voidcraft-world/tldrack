import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { playbook_changes, type Playbook, type PlaybookRun, type PlaybookVersion } from '@tldrack/schemas/playbooks';
import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import PlaybookBoard from '../../src/playbooks/PlaybookBoard.vue';
import { UPDATE, SYNC, playbooks_bridge } from '../playbooks-bridge.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn(), local_event_source: () => null }));
afterEach(() => vi.unstubAllGlobals());
let id = 0;

function fixture() {
    vi.stubGlobal(
        'ResizeObserver',
        class {
            observe() {}
            unobserve() {}
            disconnect() {}
        }
    );
    set_bridge_origin(`http://history-${++id}.test:7682`);
    const bridge = playbooks_bridge();
    vi.mocked(local_fetch).mockImplementation(bridge.fetch);
    const first = bridge.write(structuredClone(UPDATE));
    const finish = (run: PlaybookRun) => {
        for (const item of run.steps) bridge.move(run, item.step, { state: 'done' });
    };
    async function board() {
        const page = mount(PlaybookBoard, { attachTo: document.body });
        await vi.waitFor(() => expect(page.find('.step').exists()).toBe(true));
        const button = (text: string) => page.findAll('button').find((item) => item.text() === text)!;
        const click = async (text: string) => {
            await button(text).trigger('click');
            await flushPromises();
        };
        const read = async () => {
            document.dispatchEvent(new Event('visibilitychange'));
            await flushPromises();
        };
        return { page, button, click, read };
    }
    return { bridge, first, finish, board };
}

function version(book: Playbook, previous?: Playbook): PlaybookVersion {
    return {
        rev: book.rev,
        at: book.updated_at,
        by: 'operator',
        previous: previous?.rev ?? null,
        run: null,
        back_to: null,
        changes: playbook_changes(previous?.body ?? null, book.body),
    };
}

const caveat = { step: 'fern', kind: 'caveat', text: '<img src=x> Check the mirror' } as const;
const usual = { step: 'moss', kind: 'usual', text: 'Read the release notes' } as const;

test('I CHOOSE offers literal lines. NOT NOW stays local. A stale KEEP refreshes all offers before KEEP ALL', async () => {
    const { bridge, first, finish, board } = fixture();
    const run = bridge.start(first.id);
    const { page, click, read } = await board();
    finish(run);
    run.learned = [
        { ...caveat, again: true },
        { ...usual, again: false },
    ];
    await read();
    expect(page.get('.learned').text()).toContain(caveat.text);
    expect(page.find('img').exists()).toBe(false);
    await page.get('.learned').trigger('keydown', { key: 'Delete' });
    expect(page.findAll('.offer')).toHaveLength(2);
    await click('NOT NOW');
    expect(page.find('.offer').exists()).toBe(false);
    await click('Show suggestions');
    expect(bridge.actions()).toEqual([]);
    const other = bridge.write({ ...first.body, title: 'Updated elsewhere' }, first.id);
    bridge.state.refuse = { status: 409, body: { ok: false, code: 'stale_rev', error: 'changed', playbook: other } };
    run.learned.shift();
    await click('KEEP');
    expect(bridge.actions()).toEqual([{ action: 'keep', run: run.id, if_rev: 1, items: [caveat] }]);
    expect(page.get('[role=alert]').text()).toContain('changed elsewhere');
    expect(page.findAll('.offer')).toHaveLength(1);
    const next = structuredClone(other.body);
    const step = next.steps[1];
    if (step.kind === 'agent') step.usual.push(usual.text);
    const saved = bridge.write(next, first.id);
    bridge.state.refuse = { status: 200, body: { ok: true, playbook: saved } };
    run.learned = [];
    run.taught = [{ ...version(saved, other), run: run.id }];
    await click('KEEP ALL');
    expect(bridge.actions().at(-1)).toEqual({ action: 'keep', run: run.id, if_rev: 2, items: [usual] });
    expect(page.find('.offer').exists()).toBe(false);
    expect(page.text()).toContain('Saved to the playbook');
    expect(page.get('.bar strong').text()).toBe(first.body.title);
});

test('UPDATE ITSELF saves per playbook, lists what was added, leaves other lines on offer and undoes in one press', async () => {
    const { bridge, first, finish, board } = fixture();
    const { page, button, click, read } = await board();
    expect(button('I CHOOSE').attributes('aria-pressed')).toBe('true');
    await click('UPDATE ITSELF');
    await click('RUN');
    await click('START THE RUN');
    expect(bridge.playbooks[0].body.learn).toBe('auto');
    const run = bridge.runs[0];
    const base = bridge.playbooks[0];
    finish(run);
    const next = structuredClone(base.body);
    const step = next.steps[0];
    if (step.kind === 'agent') step.caveats.push('Use the local mirror');
    const saved = bridge.write(next, first.id);
    run.taught = [{ ...version(saved, base), by: 'run', run: run.id }];
    run.learned = [{ ...usual, again: false }];
    await read();
    expect(page.get('.learned').text()).toContain('Use the local mirror');
    expect(page.get('.offer').text()).toContain(usual.text);
    expect(page.text()).toContain('may add it again');
    const back = bridge.write(base.body, first.id);
    bridge.state.refuse = { status: 200, body: { ok: true, playbook: back } };
    await click('UNDO');
    expect(bridge.actions().at(-1)).toEqual({ action: 'undo', id: first.id, if_rev: saved.rev, to: base.rev });
    expect(page.get('.learned').text()).not.toContain('UNDO');
    await click('Back to editing');
    expect(button('UPDATE ITSELF').attributes('aria-pressed')).toBe('true');
});

test('history pages back to the old read-only board and an empty offer, then returns to the current playbook', async () => {
    const { bridge, first, finish, board } = fixture();
    bridge.state.page_size = 1;
    finish(bridge.start(first.id));
    bridge.write(SYNC, first.id);
    finish(bridge.start(first.id));
    const { page, click } = await board();
    expect(page.get('.book').text()).toContain('done');
    await click('History');
    expect(page.findAll('.past')).toHaveLength(1);
    await click('Show older');
    const earlier = page.findAll('.past')[1];
    await earlier.trigger('touchstart');
    await earlier.trigger('touchend');
    await earlier.trigger('click', { detail: 1 });
    await flushPromises();
    expect(page.get('.bar strong').text()).toBe(first.body.title);
    expect(page.find('.title').exists()).toBe(false);
    expect(page.text()).not.toContain('CLOSE SESSIONS');
    expect(page.get('.learned').text()).toContain('Nothing new');
    await click('Back to editing');
    expect(page.get<HTMLInputElement>('.title').element.value).toBe(SYNC.title);
});

test('BRING BACK takes two presses, pages by version, and leaves the running board untouched', async () => {
    const { bridge, first, board } = fixture();
    const latest = bridge.write(SYNC, first.id);
    bridge.state.versions = [version(latest, first), version(first)];
    bridge.state.page_size = 1;
    bridge.start(first.id);
    const { page, click } = await board();
    await click('History');
    await page.get('.history').trigger('keydown', { key: 'Escape' });
    expect(page.find('.history').exists()).toBe(false);
    await click('History');
    await click('Versions');
    expect(page.get('.history').text()).toContain('Review both changes · removed');
    await click('Show older');
    await click('BRING BACK');
    expect(bridge.actions()).toEqual([]);
    const back = bridge.write(first.body, first.id);
    bridge.state.refuse = { status: 200, body: { ok: true, playbook: back } };
    await click('BRING BACK? PRESS AGAIN');
    expect(bridge.actions()).toEqual([{ action: 'undo', to: 1, id: first.id, if_rev: 2 }]);
    expect(page.get('.bar strong').text()).toBe(SYNC.title);
    expect(page.get('.run').text()).toContain('RUNNING');
    expect(page.get('.book').text()).toContain(first.body.title);
});
