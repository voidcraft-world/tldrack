import { mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import RepoVerbBar from '../../src/agent-office/RepoVerbBar.vue';
import type { RepoPayload } from '../../src/engine/terminal/repo-payload.ts';

const view: RepoPayload = {
    repo: null,
    repos: [],
    status: 'ready',
    error: null,
    base: 'main',
    base_behind_remote: 0,
    counts: { clean: 1, absorbed: 0, needs_you: 0, in_use: 0, prunable: 0, archived: 0 },
    islands: [],
    overflow: 0,
    verbs: [
        { id: 'fetch', count: 0, ok: true, why: null, running: false },
        { id: 'cleanup', count: 1, ok: true, why: null, running: false },
    ],
    plan: null,
    progress: null,
    archived: [],
    fetch: { running: false, step: null, at: null, error: null },
    notice: null,
};
const planned: RepoPayload = {
    ...view,
    plan: {
        verb: 'cleanup',
        total: 1,
        remove_worktrees: ['feat/demo'],
        remove_outside: [],
        delete_branches: [],
        prune: [],
        refused: [],
        truncated: false,
    },
};

async function preview() {
    const bar = mount(RepoVerbBar, { props: { view, usable: true } });
    const cleanup = bar.findAll('.repo-bar__verb').find((button) => button.text().includes('CLEANUP'));
    if (!cleanup) throw new Error('Missing CLEANUP');
    const sent = () => bar.emitted<[string]>('repo')?.map(([payload]) => JSON.parse(payload));
    await cleanup.trigger('click');
    await cleanup.trigger('click');
    expect(sent()).toEqual([{ verb: 'plan', plan: 'cleanup' }]);
    await bar.setProps({ view: planned });
    expect(bar.text()).toContain('feat/demo');
    return { bar, cleanup, sent };
}

test('cleanup waits for a visible preview and a separate confirmation', async () => {
    const { cleanup, sent } = await preview();
    await cleanup.trigger('click');
    expect(sent()).toEqual([{ verb: 'plan', plan: 'cleanup' }, { verb: 'cleanup' }]);
});

test('Escape closes the key before cancelling cleanup and clears the previous confirmation', async () => {
    const { bar, cleanup, sent } = await preview();
    await bar.get('button[title=KEY]').trigger('click');
    const root = bar.get('.repo-bar');
    await root.trigger('keydown', { key: 'Escape' });
    expect(sent()).toHaveLength(1);
    await root.trigger('keydown', { key: 'Escape' });
    expect(sent()?.at(-1)).toEqual({ verb: 'plan', plan: null });
    await bar.setProps({ view });
    await cleanup.trigger('click');
    expect(sent()?.at(-1)).toEqual({ verb: 'plan', plan: 'cleanup' });
});

test('the automatic cleanup says what went, what stayed and why, and nothing at all while it is off', async () => {
    const bar = mount(RepoVerbBar, { props: { view, usable: true } });
    expect(bar.text()).not.toContain('AUTO-CLEANED');
    const auto_cleanup = {
        headline: 'AUTO-CLEANED 12 TODAY · KEPT 1 · STOPPED',
        stopped: 'feat/x: fatal: no',
        removed: [{ branch: 'feat/door', how: 'PR #7' }],
        kept: [{ branch: 'feat/lamp', reason: 'would lose .env' }],
    };
    await bar.setProps({ view: { ...view, auto_cleanup } });
    const panel = bar.findAll('details').find((fold) => fold.text().includes('AUTO-CLEANED'));
    expect(panel?.get('summary').text()).toBe(auto_cleanup.headline);
    expect(panel?.attributes('open')).toBeUndefined();
    expect(panel?.text()).toContain('LAST PASS STOPPED · feat/x: fatal: no');
    expect(panel?.findAll('tbody tr').map((row) => row.findAll('td').map((cell) => cell.text()))).toEqual([
        ['feat/door', 'REMOVED · PR #7'],
        ['feat/lamp', 'KEPT · would lose .env'],
    ]);
});

// ── the room ── (RepoVerbBar.vue § The room)
// Every box here is attached and says its own overflow inline, the page's two included, so which box
// clips the bar is this file's choice and never the DOM library's default for a box it was not told about.

const FOOT_PX = 600;
const boxes: HTMLElement[] = [];

function box_with(overflow: 'hidden' | 'visible'): HTMLElement {
    const box = document.createElement('div');
    box.style.overflowY = overflow;
    document.body.append(box);
    boxes.push(box);
    return box;
}

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    for (const box of boxes.splice(0)) box.remove();
    document.documentElement.style.overflowY = '';
    document.body.style.overflowY = '';
});

function rect_of(top: number, bottom: number): DOMRect {
    return { x: 0, y: top, width: 0, height: bottom - top, top, bottom, left: 0, right: 0, toJSON: () => ({}) };
}

/** Every `ResizeObserver` the bar made: what it watches, its callback, and whether it was let go. */
function watched() {
    const made: { on: Element[]; resized: () => void; released: boolean }[] = [];
    vi.stubGlobal(
        'ResizeObserver',
        class {
            entry: (typeof made)[number];
            constructor(resized: () => void) {
                this.entry = { on: [], resized, released: false };
                made.push(this.entry);
            }
            observe(element: Element) {
                this.entry.on.push(element);
            }
            disconnect() {
                this.entry.released = true;
            }
        }
    );
    return made;
}

test('the bar stops below the top row of the box that clips it, follows that box and lets go of it on unmount', async () => {
    const made = watched();
    const clip = box_with('hidden');
    const inner = box_with('visible');
    clip.append(inner);
    let clip_top = 100;
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
        return this === clip ? rect_of(clip_top, FOOT_PX) : rect_of(FOOT_PX - 80, FOOT_PX);
    });
    const bar = mount(RepoVerbBar, { props: { view, usable: true }, attachTo: inner });
    const cap = () => bar.get<HTMLElement>('.repo-bar').element.style.maxHeight;
    await bar.vm.$nextTick(); // measured on mount, drawn on the next tick
    // Its foot, less the clip's top, less the office's own top row of 52px.
    expect(cap()).toBe('448px');
    expect(made).toHaveLength(1);
    expect(made[0].on).toEqual([clip]);

    clip_top = 300.5;
    made[0].resized();
    await bar.vm.$nextTick();
    expect(cap()).toBe('247px');

    // A clip shorter than the top row leaves no room, never a negative one.
    clip_top = FOOT_PX - 10;
    made[0].resized();
    await bar.vm.$nextTick();
    expect(cap()).toBe('0px');

    bar.unmount();
    expect(made[0].released).toBe(true);
});

test('a bar that nothing clips takes no cap and watches nothing', async () => {
    const made = watched();
    document.documentElement.style.overflowY = 'visible';
    document.body.style.overflowY = 'visible';
    const measured = vi.spyOn(Element.prototype, 'getBoundingClientRect');
    const bar = mount(RepoVerbBar, { props: { view, usable: true }, attachTo: box_with('visible') });
    await bar.vm.$nextTick();
    expect(bar.get<HTMLElement>('.repo-bar').element.style.maxHeight).toBe('');
    expect(measured).not.toHaveBeenCalled();
    expect(made).toHaveLength(0);
});
