import { mount } from '@vue/test-utils';
import { nextTick, ref } from 'vue';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { RACK_SWITCHES } from '../../src/agent-rack/use-feature-switch.ts';
import { take_map_run } from '../../src/project-map/address.ts';
import AgentRackComponent from '../../src/agent-rack/AgentRackComponent.vue';
import { session_status_emoji } from '../../src/engine/terminal/session-status-emoji.ts';
import type { RackSession } from '../../src/engine/terminal/multi-terminal-layout.ts';
import type { WorktreeRow } from '../../src/engine/terminal/rack-view.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';

// What `RackRowScope.vue` promises: a row whose data did not move is not drawn, and no row is ever stale.
// A row's mark is drawn once for each time the row is, so the calls for it are the rows that were drawn.
vi.mock('../../src/engine/terminal/session-status-emoji.ts', async (original) => {
    const real = await original<typeof import('../../src/engine/terminal/session-status-emoji.ts')>();
    return { ...real, session_status_emoji: vi.fn(real.session_status_emoji) };
});
const mark = vi.mocked(session_status_emoji);
const drawn = (): string[] => mark.mock.calls.map(([row]) => row.session!).sort();

const NOW = new Date('2026-12-01T12:00:00Z');
const NOW_S = NOW.getTime() / 1000;

beforeEach(() => {
    localStorage.clear();
    // Every band open: a row in a folded one is not drawn at all.
    for (const band of ['tldrack:rack-paused-open', 'tldrack:rack-complete-open']) localStorage.setItem(band, '1');
    vi.useFakeTimers({ now: NOW, toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] });
    vi.stubGlobal('ResizeObserver', class {
        observe() {}
        disconnect() {}
    });
});
afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
});

function rack(attach = false) {
    let push!: (payload: RackPayload) => void;
    const send = vi.fn();
    const transport = { send, dispose: vi.fn(), subscribe: (listener: typeof push) => ((push = listener), () => {}) };
    const project_map_on = ref(false);
    const global = { provide: { [RACK_SWITCHES]: { project_map_on } } };
    const view = mount(AgentRackComponent, { props: { transport }, global, ...(attach ? { attachTo: document.body } : {}) });
    const show = async (payload: RackPayload): Promise<void> => {
        mark.mockClear();
        push(payload);
        await nextTick();
    };
    return { view, show, send, project_map_on };
}

/** As it comes off the wire: no object of one payload is in the next. Not `structuredClone`, whose objects are of another realm here. */
const fresh = (payload: RackPayload): RackPayload => JSON.parse(JSON.stringify(payload)) as RackPayload;

/** What an element shows, its attributes in one order: one that was set later stands last, and a style that went leaves an empty one. */
function reads(node: Element): unknown {
    const attributes = [...node.attributes].filter(({ name, value }) => name !== 'style' || value).map(({ name, value }) => `${name}=${value}`).sort();
    const inside = [...node.childNodes].flatMap((child) =>
        child instanceof Element ? [reads(child)] : child.nodeType === Node.TEXT_NODE && child.textContent ? [child.textContent] : []
    );
    return [node.tagName, attributes, inside];
}

const usage = (age: number) => ({ age_seconds: age });
const worktree = (n: number, more: Partial<WorktreeRow> = {}): WorktreeRow => ({
    branch: `feat/${n}`, path: `~/worktrees/app/tree-${n}`, session: `wt-${n}`,
    dirty: false, ahead: 0, behind: 0, pr_status: null, pr_url: null, pr_error: null, ...more,
});
const session = (n: number, more: Partial<RackSession> = {}): RackSession => ({
    session: `s${String(n).padStart(2, '0')}`, live: true, state: 'busy', repo: 'app', profile: 'a', model_label: 'Fable 5.2',
    cwd: `/home/u/worktrees/app/tree-${n}/src`, starred: false, ...more,
});
function busy_rack(rows = 50, trees = 250): RackPayload {
    return {
        focused: 's00', max_sessions: 8, reachable: true, summary: '', missions: [], task_groups: [],
        sessions: Array.from({ length: rows }, (_, n) => session(n)),
        worktrees: Array.from({ length: trees }, (_, n) => worktree(n)),
        profiles: ['a', 'b'].map((id) => ({
            id, label: id.toUpperCase(), kind: 'claude', default: id === 'a', hooks_ok: true, cli_found: true, model_label: null, usage: usage(1), standing: null,
        })) as RackPayload['profiles'],
    };
}

test('of 50 rows only the one that moved is drawn, and none for what no row shows', async () => {
    const { view, show } = rack();
    const payload = busy_rack();
    await show(fresh(payload));
    expect(drawn()).toHaveLength(50);
    const nodes = view.findAll('li.row--session').map((row) => row.element);

    await show(fresh(payload));
    expect(drawn(), 'the same again').toEqual([]);

    payload.profiles = payload.profiles!.map((profile) => ({ ...profile, usage: usage(300) })) as RackPayload['profiles'];
    vi.setSystemTime(NOW.getTime() + 60_000);
    await show(fresh(payload));
    expect(drawn(), 'an account was read again, a minute later').toEqual([]);

    payload.sessions[7].context_left = 9;
    await show(fresh(payload));
    expect(drawn()).toEqual(['s07']);
    expect(view.findAll('.row__ctx--danger, .row__ctx-col').some((cell) => cell.text() === '9%')).toBe(true);

    payload.worktrees![12] = worktree(12, { ahead: 2, dirty: true });
    await show(fresh(payload));
    expect(drawn(), 'its tree became dirty').toEqual(['s12']);

    payload.sessions[1].lineage = lineage(1) as RackSession['lineage'];
    payload.task_groups = [GROUP] as RackPayload['task_groups'];
    await show(fresh(payload));
    expect(drawn(), 'the coordinator that a lane belongs to').toEqual(['s01']);
    payload.task_groups = [{ ...GROUP, percent: 60 }] as RackPayload['task_groups'];
    await show(fresh(payload));
    expect(drawn(), 'a worker of it wrote a note').toEqual(['s01']);

    payload.focused = 's03';
    await show(fresh(payload));
    expect(drawn(), 'the row that was opened, and the one that was').toEqual(['s00', 's03']);
    expect(view.findAll('li.row--session').map((row) => row.element)).toEqual(nodes);
    view.unmount();
});

test('a finished worker opens its own run without touching the list, selection, seen state or terminal', async () => {
    const { view, show, send, project_map_on } = rack(true);
    const payload = busy_rack(5, 0);
    const done = { state: 'free' as const, work_done: { p: 0.99 } as RackSession['work_done'] };
    payload.sessions[1] = session(1, { ...done, worker: { run: 'R0101-abcd', step: 'S1' } });
    payload.sessions[2] = session(2, done);
    payload.sessions[4] = session(4, { ...done, lead: { run: null, last_run: 'R0102-abcd', open_decisions: 0 } });
    await show(fresh(payload));
    const action = '[aria-label="Open PROJECT MAP for s01"]';
    expect(view.find(action).exists()).toBe(false);
    const open = vi.fn().mockReturnValue({ location, sessionStorage, focus: vi.fn() });
    vi.stubGlobal('open', open);
    project_map_on.value = true;
    await nextTick();
    const rows = () => view.findAll('li.row').map((item) => item.element);
    const before = rows();
    const button = view.get(action);
    expect(view.findAll('button[aria-label^="Open PROJECT MAP"]')).toHaveLength(3);
    send.mockClear();
    for (let n = 0; n < 4; n++) {
        payload.sessions[3].context_left = 50 - n;
        await show(fresh(payload));
        expect(drawn()).toEqual(['s03']);
    }
    expect(open).not.toHaveBeenCalled();
    await button.trigger('click');
    expect(take_map_run()).toBe('R0101-abcd');
    await view.get('[aria-label="Open PROJECT MAP for s04"]').trigger('click');
    expect(take_map_run(), 'a run that ended, from the row of its lead').toBe('R0102-abcd');
    expect(rows()).toEqual(before);
    expect(view.get('.row--focused .row__name').text()).toContain('s00');
    open.mockReturnValue(null);
    await button.trigger('click');
    expect(view.get('[role=alert]').text()).toContain('Allow popups');
    expect(document.activeElement).toBe(button.element);
    expect(send).not.toHaveBeenCalled();
    view.unmount();
});

test('a mark that waits for the clock turns by itself, and no other row is drawn for it', async () => {
    const { view, show } = rack();
    const payload = busy_rack(5, 5);
    payload.sessions[2] = session(2, { state: 'free', stop_failure: { limit: 'five_hour', error: 'rate_limit', message: null, resets_at: NOW_S + 30 } as unknown as RackSession['stop_failure'] });
    await show(fresh(payload));
    const cut = () => view.findAll('li.row--session').find((row) => row.text().includes('s02'))!.get('.mark .glyph').text();
    const before = cut();
    mark.mockClear();
    vi.advanceTimersByTime(31_000);
    await nextTick();
    expect(drawn()).toEqual(['s02']);
    expect(cut()).not.toBe(before);
    view.unmount();
});

test('a paused row says a weekday once its date is near, on a rack where nothing else moves', async () => {
    const { view, show } = rack();
    const payload = busy_rack(5, 5);
    payload.sessions[2] = session(2, { state: 'free', paused: true, paused_until: NOW_S + 7 * 86_400 });
    await show(fresh(payload));
    const title = () => view.get('.row__pause-mark').attributes('title');
    const before = title();
    vi.setSystemTime(NOW.getTime() + 2 * 86_400_000);
    await show(fresh(payload));
    expect(title()).not.toBe(before);
    expect(drawn()).toEqual(['s02']);
    view.unmount();
});

test('a rename keeps its box, its caret and its text while other rows change and climb', async () => {
    const { view, show } = rack(true);
    const payload = busy_rack(12, 12);
    await show(fresh(payload));
    await view.get('li.row--focused .row__name').trigger('click');
    await nextTick();
    const box = view.get<HTMLInputElement>('.row__rename');
    box.element.focus();
    await box.setValue('half-typ');
    box.element.setSelectionRange(3, 5);
    for (let n = 1; n < 12; n += 1) {
        payload.sessions[n].state = n % 2 ? 'attention' : 'free';
        await show(fresh(payload));
        expect(drawn(), 'the row being renamed is not drawn').not.toContain('s00');
    }
    expect(document.activeElement).toBe(box.element);
    expect(view.get('.row__rename').element).toBe(box.element);
    expect([box.element.value, box.element.selectionStart, box.element.selectionEnd]).toEqual(['half-typ', 3, 5]);
    view.unmount();
});

// ── never stale ──────────────────────────────────────────────────────────────

/** Small and seeded, so that a failure names its step and comes again. */
function dice(seed: number) {
    let state = seed;
    const next = (): number => {
        state = (Math.imul(state ^ (state >>> 15), 0x2c1b3c6d) + 0x9e3779b9) >>> 0;
        return (state ^ (state >>> 13)) >>> 0;
    };
    return { below: (n: number) => next() % n, pick: <T,>(from: readonly T[]): T => from[next() % from.length] };
}

const GROUP = {
    id: '7b1d4f0a-31c5-4d0e-9f3a-0c5a4f6e2b11', label: 'Lane', parent_id: 'n-1', parent_session: 's01', auto_pr: false, sealed: true,
    percent: 10, total: 2, ready: 0, opened: 0, blockers: 0, phase: 'working', workers: [],
};
const lineage = (n: number, parent?: number) => ({ id: `n-${n}`, parent_id: parent === undefined ? null : `n-${parent}` });

/** One thing that a bridge may say differently next time. Each writes to a payload that nobody was given. */
const CHANGES: Record<string, (payload: RackPayload, roll: ReturnType<typeof dice>) => unknown> = {
    state: (p, r) => (r.pick(p.sessions).state = r.pick(['busy', 'free', 'done', 'attention', 'background', 'unknown'] as const)),
    title: (p, r) => (r.pick(p.sessions).auto_name = r.pick(['Amber ledger', 'Birch inlet', undefined])),
    message: (p, r) => (r.pick(p.sessions).message = r.pick(['May I?', 'Which one?', null])),
    context: (p, r) => (r.pick(p.sessions).context_left = r.pick([5, 20, 60, null])),
    account: (p, r) => (r.pick(p.sessions).profile = r.pick(['a', 'b', null])),
    account_name: (p, r) => (r.pick(p.profiles!).label = r.pick(['A', 'Alpha', 'B'])),
    account_kind: (p, r) => (r.pick(p.profiles!).kind = r.pick(['claude', 'shell'] as const)),
    account_model: (p, r) => (r.pick(p.profiles!).model_label = r.pick(['Fable 5.2', null])),
    model: (p, r) => (r.pick(p.sessions).model_label = r.pick(['Fable 5.2', 'Opus 5.6', null])),
    star: (p, r) => (r.pick(p.sessions).starred = r.pick([true, false])),
    pause: (p, r) => Object.assign(r.pick(p.sessions), r.pick([{ paused: true, paused_until: NOW_S + 6 * 86_400 + 20_000 }, { paused: true, paused_until: undefined }, { paused: false }])),
    cut_off: (p, r) => (r.pick(p.sessions).stop_failure = r.pick([{ limit: 'five_hour', error: 'rate_limit', message: null, resets_at: NOW_S + 90 }, undefined]) as RackSession['stop_failure']),
    open_work: (p, r) => (r.pick(p.sessions).open_work = r.pick([{ p: 0.9 }, { p: 0.9, graded: true }, { p: 0.4, children: 2 }, undefined]) as RackSession['open_work']),
    work_done: (p, r) => (r.pick(p.sessions).work_done = r.pick([{ p: 0.9 }, { p: 0.9, answer: true }, undefined]) as RackSession['work_done']),
    ended: (p, r) => (r.pick(p.sessions).live = r.pick([true, true, false])),
    gone: (p) => p.sessions.length > 6 && p.sessions.pop(),
    came: (p) => p.sessions.push(session(p.sessions.length)),
    renamed: (p, r) => (r.pick(p.sessions).session = `renamed-${r.below(1000)}`),
    island: (p, r) => (r.pick(p.sessions).island = r.pick([{ path: '~/w', label: 'feat/x', title: 'Worktree: x', pr: 'needed' }, { path: '~/w', label: 'feat/x', title: 'Worktree: x', pr: 'handled', pr_state: 'open' }, undefined])),
    tree: (p, r) => {
        const n = r.below(p.worktrees!.length);
        p.worktrees![n] = worktree(n, r.pick([{ ahead: 1 }, { dirty: true }, { pr_status: 'open', pr_url: 'https://github.com/o/r/pull/1' }, { create_status: 'error', create_error: 'no space' }, {}]) as Partial<WorktreeRow>);
    },
    tree_removed: (p, r) => p.worktrees!.length > 4 && p.worktrees!.splice(r.below(p.worktrees!.length), 1),
    focus: (p, r) => (p.focused = r.pick(p.sessions).session),
    spawning: (p, r) => (p.spawning = r.pick([r.pick(p.sessions).session, undefined])),
    pane: (p, r) => (p.pane_loading = r.pick([r.pick(p.sessions).session, undefined])),
    detached: (p, r) => (p.attached = r.pick([true, false])),
    family: (p, r) => (p.sessions[1 + r.below(4)].lineage = r.pick([lineage(1 + r.below(4)), lineage(2 + r.below(3), 1)]) as RackSession['lineage']),
    group: (p, r) => (p.task_groups = r.pick([[], [GROUP], [{ ...GROUP, blockers: 1, phase: 'blocked' }]]) as RackPayload['task_groups']),
    mission: (p, r) => (p.missions = r.pick([[], [{ id: 'm', title: r.pick(['Ship', 'Land']), brief: '', created_by: '', created_at: 1, closed_at: null, members: [{ session: r.pick(p.sessions).session, role: '', hears: true, touching: [] }], notes: [], note_count: 0 }]]) as RackPayload['missions']),
    lead: (p, r) => (p.sessions[1].lead = r.pick([undefined, { run: 'R1', open_decisions: 0 }, { run: 'R1', open_decisions: 0, stalled: { since: NOW_S - 900 } }, { run: 'R1', open_decisions: 0, hold: { at: NOW_S - 300, by: null, reason: 'lunch', waiting: { events: 1, questions: 0, blocking: 0, decisions: 0 } } }]) as RackSession['lead']),
};

// 80 mounts a seed: a second alone, and over four on a machine that is busy with the other checks.
test.each([1, 2, 3])('after any change the rack reads as one that was opened just now (seed %i)', { timeout: 30_000 }, async (seed) => {
    const roll = dice(seed);
    const { view, show } = rack();
    let payload = busy_rack(10, 12);
    await show(fresh(payload));
    const names = Object.keys(CHANGES);
    const met = new Set<string>();
    let kept = 0;
    for (let step = 0; step < 80; step += 1) {
        payload = fresh(payload);
        const name = step < names.length ? names[step] : roll.pick(names);
        CHANGES[name](payload, roll);
        met.add(name);
        // The clock moves too: an age that a kept row shows must not stand still.
        vi.setSystemTime(Date.now() + roll.pick([0, 1_000, 60_000, 3_600_000]));
        await show(fresh(payload));
        kept += Number(drawn().length < payload.sessions.length);
        const opened = rack();
        await opened.show(fresh(payload));
        const list = (from: typeof view) => reads(from.get('.rack__list').element);
        expect(list(view), `step ${step}: ${name}`).toEqual(list(opened.view));
        opened.view.unmount();
    }
    expect(met.size).toBe(names.length);
    expect(kept, 'most changes leave rows alone').toBeGreaterThan(50);
    view.unmount();
});

test('project map access leaves questions, completed instructions and requests in their own marks', async () => {
    const { view, show, project_map_on } = rack();
    const payload = busy_rack(5, 0);
    const done = { state: 'done' as const, work_done: { p: 0.05 } };
    payload.sessions[1] = session(1, { ...done, work_done: { p: 0.05, answer: true } });
    payload.sessions[2] = session(2, done);
    payload.sessions[3] = session(3, { ...done, worker: { run: 'R0101-abcd', step: 'S1' } });
    payload.sessions[4] = session(4, { state: 'attention' });
    for (const enabled of [false, true, false]) {
        project_map_on.value = enabled;
        await show(fresh(payload));
        const marks = Object.fromEntries(view.findAll('li.row--session').map((row) => [row.get('.row__name').text(), row.get('.mark .glyph').text()]));
        expect(marks).toMatchObject({ s01: '📖', s02: '✅', s03: '✅', s04: '🙋' });
    }
});
