/**
 * FINDINGS on the findings page (`ProblemsTab.vue`, `ProblemPane.vue`) over a scripted bridge that keeps findings as the real
 * one does: a link groups, and a group decision is taken whole or refused with the problem as it stands. When the client asks
 * is in `unit/findings-client.test.ts`; order, search and what is sent are in `unit/problems-view.test.ts`. Every text is invented.
 */
import { readFileSync } from 'node:fs';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest';
import {
    finding_next_state,
    type FindingAction,
    type FindingEntry,
    type FindingPageReply,
    type FindingRecord,
} from '@tldrack/schemas/findings.ts';
import type { FixLandedRequest, FixLandedState } from '@tldrack/schemas/fixes.ts';
import type { LessonProblem, LessonReflectProblem } from '@tldrack/schemas/lessons.ts';
import { FINDINGS_OPEN_POLL_MS } from '../../src/agent-rack/findings-client.ts';
import { show_on_rack } from '../../src/agent-rack/rack-focus-ask.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import FindingsPage from '../../src/findings-page/FindingsPage.vue';
import ProblemsTab from '../../src/findings-page/ProblemsTab.vue';
import { problems_in } from '../../src/findings-page/problems-view.ts';
import { DRAFT_OF_A_PROBLEM, NEVER_READ, READING, TAUGHT, TWO_REPORTS } from '../lesson-problems.ts';
import { SHOP, TIDES, at_work, finish_of, fixes_bridge, lineage_of, make_job, over, type FixesBridge } from '../fixes-bridge.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn() }));
vi.mock('../../src/agent-rack/rack-focus-ask.ts', async (load) => ({ ...(await load<object>()), show_on_rack: vi.fn() }));

const { steps } = JSON.parse(readFileSync('../schemas/tests/fixtures/findings-exchange.json', 'utf8')) as {
    steps: { read?: string; reply: unknown }[];
};
const [BASE] = (steps.find(({ read }) => read === 'limit=2')!.reply as FindingPageReply).findings as [FindingRecord];
const PULL = 'https://github.com/example/shop/pull/12';
const id_of = (seq: number) => `f-${seq.toString(16).padStart(12, '0')}`;
const HEAD = id_of(1);

/** The exchange's problem, as the one on this page. */
const of_head = (problem: LessonProblem): LessonProblem => ({
    ...problem, problem: HEAD, reflection: problem.reflection && { ...problem.reflection, problem: HEAD },
});

// ── a small bridge ───────────────────────────────────────────────────────────

let store: FindingRecord[];
let history: Record<string, FindingEntry[]>;
let now: number;
let actions: FindingAction[];
/** What the next press gets in place of the store's answer. */
let instead: (() => Response | Promise<Response>) | null;
/** The page read before this seq fails. */
let broken_before: number | null;
let matches: { id: string; strength: string }[] | null;
/** What GitHub says of each fix, by its ref; null: a bridge from before that route. */
let landed: Record<string, FixLandedState> | null;
/** The fix jobs; null: a bridge from before them. */
let fixes: FixesBridge | null;
/** How the reading of the open problem stands, with lessons on; null: they are off. */
let lesson: LessonProblem | null;
/** What MAKE A LESSON sent. */
let made: LessonReflectProblem[];
/** Live rows of the rack beside the one that reports. */
let sessions: object[];
let page: VueWrapper;

function report(seq: number, more: Partial<FindingRecord> = {}): FindingRecord {
    const at = more.created_at ?? 1_797_000_000 + seq;
    return {
        ...BASE, id: id_of(seq), seq, rev: 1, state: 'open', repeats: 0, same_as: null, fix: null, decided_at: null,
        created_at: at, updated_at: at, seen_at: at, description: `Bug ${seq}`, impact: `Impact ${seq}`, next_check: `Check ${seq}`,
        evidence: [{ text: `Evidence ${seq}` }], ...more,
    };
}
/** 25 reports of one bug, a pull request claimed for one of them. */
const twenty_five = (): FindingRecord[] =>
    Array.from({ length: 25 }, (_, i) => report(i + 1, { ...(i ? { same_as: HEAD } : {}), ...(i === 4 ? { fix: { ref: PULL, at: 1_797_001_000, by: 'agent' } } : {}) }));
const held = (id: string) => store.find((one) => one.id === id)!;
const members_of = (id: string) => store.filter(({ same_as }) => same_as === id).sort((a, b) => b.seq - a.seq);
const change = (id: string, more: Partial<FindingRecord>) => {
    store = store.map((one) => (one.id === id ? { ...one, rev: one.rev + 1, updated_at: now, ...more } : one));
};

/** LATER and NOT A BUG end a job that is still queued. */
function end_queued(ids: string[]): void {
    for (const { subject, state } of fixes?.jobs ?? [])
        if (state === 'queued' && ids.includes(subject)) fixes!.move(subject, { state: 'stopped', held: null, settled_at: now });
}

function act(action: FindingAction): Response {
    actions.push(action);
    now += 10;
    if (action.action === 'promote') throw new Error('nothing here promotes');
    const refuse = (code: string, current: unknown) => Response.json({ ok: false, code, error: 'it has changed', current }, { status: 409 });
    if (action.action === 'link' || action.action === 'ungroup' || !action.group) {
        if (held(action.id).rev !== action.if_rev) return refuse('stale_rev', held(action.id));
        if (action.action === 'ungroup') change(action.id, { same_as: null });
        else if (action.action !== 'link') change(action.id, { state: finding_next_state(held(action.id).state, action.action)!, decided_at: now });
        else if (action.link.kind === 'fix') change(action.id, { fix: { ref: action.link.ref, at: now, by: 'operator' } });
        else change(action.id, { same_as: action.link.finding });
        return Response.json({ ok: true, finding: held(action.id) });
    }
    const named = [{ id: action.id, if_rev: action.if_rev }, ...action.members!];
    const stands = [held(action.id), ...members_of(action.id)];
    const as_read = named.length === stands.length && named.every(({ id, if_rev }) => stands.some((one) => one.id === id && one.rev === if_rev));
    if (!as_read) return refuse('stale_group', stands);
    for (const { id, state } of stands) {
        const to = finding_next_state(state, action.action);
        if (to === null) continue;
        history[id] = [{ kind: 'decided', rev: held(id).rev + 1, at: now, actor: { kind: 'operator' }, decision: action.action, from: state, to, reason: action.reason, group: action.id }];
        change(id, { state: to, decided_at: now });
    }
    if (action.action === 'defer' || action.action === 'dismiss') end_queued(stands.map(({ id }) => id));
    return Response.json({ ok: true, finding: held(action.id), members: members_of(action.id) });
}

const status = (code: number) => Response.json({}, { status: code });
const routes: Record<string, (query: URLSearchParams, init?: RequestInit) => unknown> = {
    '/features': () => ({ features: [{ key: 'shared_memory', on: true }, { key: 'lead_lessons', on: lesson !== null }] }),
    '/lessons': (query) => (query.has('problem') ? { problem: lesson } : query.has('id') ? DRAFT_OF_A_PROBLEM : query.has('runs') ? { runs: [], next_before_run: null } : { lessons: [], next_before: null, unassigned: 0 }),
    '/lessons/counts': () => ({ waiting: 0, oldest_waiting_at: null, drafts: 0, paused: 0, expired: 0 }),
    '/lessons/action': (_, init) => {
        made.push(JSON.parse(String(init!.body)));
        lesson = of_head(READING);
        return { ok: true, problem: lesson, replayed: false };
    },
    '/decision-secret': () => ({ secret: 'c'.repeat(64) }),
    '/snapshot': () => ({ sessions: [{ session: 's1', auto_name: 'Rename board', state: 'idle', lineage: { id: BASE.source.lineage, created_at: 1 } }, ...sessions] }),
    '/findings/counts': () => ({ open: store.filter(({ state }) => state === 'open').length, deferred: 0, resolved: 0, dismissed: 0 }),
    '/findings': (query) => {
        const id = query.get('id');
        if (id) {
            const finding = store.find((one) => one.id === id) ?? null;
            return { finding, history: finding ? (history[id] ?? []) : [], next_before: null, progress: null };
        }
        const before = Number(query.get('before') ?? Number.MAX_SAFE_INTEGER);
        if (before === broken_before) throw new TypeError('Failed to fetch');
        const rest = store.filter(({ seq }) => seq < before).sort((a, b) => b.seq - a.seq);
        const limit = Number(query.get('limit'));
        return { findings: rest.slice(0, limit), next_before: rest.length > limit ? rest[limit - 1]!.seq : null };
    },
    '/findings/match': () =>
        matches === null
            ? status(404)
            : { matches: matches.map(({ id, strength }) => ({ id, strength, description: held(id).description, state: held(id).state, fix: null })) },
    '/fixes/landed': (_, init) => {
        const says = landed;
        if (says === null) return status(404);
        const { fixes } = JSON.parse(String(init!.body)) as FixLandedRequest;
        return { fixes: fixes.map(({ ref }) => ({ ref, state: says[ref] ?? 'unknown', reason: says[ref] ? null : 'signed_out' })) };
    },
    '/fixes': (query) => (fixes ? fixes.get('/fixes', query) : status(404)),
    '/fixes/counts': (query) => (fixes ? fixes.get('/fixes/counts', query) : status(404)),
    '/fixes/action': (_, init) => (fixes ? fixes.act(JSON.parse(String(init!.body))) : status(404)),
    '/findings/action': (_, init) => {
        const answer = instead;
        instead = null;
        return answer ? answer() : act(JSON.parse(String(init!.body)));
    },
};

beforeAll(async () => {
    await import('../../src/findings-page/ProblemsTab.vue');
    await import('../../src/findings-page/ResolveFixed.vue');
    await import('../../src/findings-page/FixDesk.vue');
    await import('../../src/findings-page/FixState.vue');
    await import('../../src/findings-page/MakeLesson.vue');
    await import('../../src/findings-page/SectionTab.vue');
    await import('../../src/findings-page/LessonsTab.vue');
}, 60_000);
beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] });
    vi.mocked(show_on_rack).mockResolvedValue('shown');
    store = twenty_five();
    history = {};
    actions = [];
    now = 1_797_002_000;
    instead = null;
    broken_before = null;
    matches = null;
    landed = null;
    fixes = null;
    lesson = null;
    made = [];
    sessions = [];
    localStorage.clear();
    vi.mocked(local_fetch).mockImplementation(async (input, init) => {
        const url = new URL(String(input));
        const answer = (await routes[url.pathname]?.(url.searchParams, init)) ?? status(404);
        return answer instanceof Response ? answer : Response.json(answer);
    });
});
afterEach(() => {
    page.unmount();
    vi.useRealTimers();
    vi.clearAllMocks();
});

async function settle(): Promise<void> {
    for (let i = 0; i < 6; i++) await flushPromises();
}
async function open(selector = '.problems__views'): Promise<void> {
    window.history.replaceState(null, '', '/findings.html#findings');
    page = mount(FindingsPage, { attachTo: document.body });
    await vi.waitFor(() => page.get(selector), { timeout: 2_000, interval: 10 });
    await settle();
}
async function poll(): Promise<void> {
    await vi.advanceTimersByTimeAsync(FINDINGS_OPEN_POLL_MS);
    await settle();
}
const click = async (selector: string) => {
    await page.get(selector).trigger('click');
    await settle();
};
const rows = () => page.findAll('[data-problem]').map((row) => [row.attributes('data-problem'), row.get('.problems__count').text()]);
const view = (id: string) => page.get(`[data-view="${id}"]`);
/** What is wanted now and then is drawn while the menu is open. */
async function open_menu(): Promise<void> {
    if (page.get('[data-act="more"]').attributes('aria-expanded') === 'false') await click('[data-act="more"]');
}
async function in_menu(selector: string): Promise<void> {
    await open_menu();
    await click(`.more__items ${selector}`);
}
const pane = () => page.get('.pane');
const write = (text: string) => page.get('.pane__decide textarea').setValue(text);
const disabled = (act_name: string) => page.get(`.pane [data-act="${act_name}"]`).attributes('disabled') !== undefined;

// ── the done-when line ───────────────────────────────────────────────────────

test('25 reports are one row, and one press resolves them all, with the pull request in SOLVED', async () => {
    await open();
    expect(rows()).toEqual([[HEAD, '25']]);
    expect(view('waiting').text()).toBe('WAITING1');
    await click(`[data-problem="${HEAD}"]`);
    expect(pane().get('.pane__title').text()).toBe('Bug 1');
    expect(pane().get('.pane__state').text()).toBe('Fix waits · 25 reports');
    expect(pane().get('[data-act="resolve"]').text()).toBe('RESOLVE · by example/shop#12');
    await click('.pane [data-act="resolve"]');
    expect(actions).toHaveLength(1);
    expect(actions[0]).toMatchObject({ action: 'resolve', id: HEAD, group: true, reason: `Fixed by ${PULL}` });
    expect(store.every(({ state }) => state === 'resolved')).toBe(true);
    expect(pane().get('.pane__said').text()).toBe('Recorded: Resolved.');
    expect(rows()).toEqual([]);
    await view('solved').trigger('click');
    expect(view('solved').text()).toBe('SOLVED1');
    expect(rows()).toEqual([[HEAD, '25']]);
    expect(page.get('.problems__age').attributes('title')).toMatch(/^Resolved .*20\d\d.*\. Reported first /);
    expect(page.get('.problems__pull').attributes('href')).toBe(PULL);
    expect(page.find('.problems__meta').exists()).toBe(false);
});

// ── deciding ─────────────────────────────────────────────────────────────────

test('a stale decision shows the problem as it stands, keeps what was typed, and waits until that is read', async () => {
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await write('It was the cache');
    store.push(report(26, { same_as: HEAD })); // someone grouped another, and this page has not polled since
    await click('.pane [data-act="dismiss"]');
    expect(store.every(({ state }) => state === 'open')).toBe(true);
    expect(rows()).toEqual([[HEAD, '26']]);
    expect(pane().get('.pane__said').text()).toBe('Not recorded: it has changed');
    expect(pane().get('.pane__decide [role=status]').text()).toContain('1 report joined');
    expect(page.get<HTMLTextAreaElement>('.pane__decide textarea').element.value).toBe('It was the cache');
    expect([disabled('dismiss'), disabled('resolve')]).toEqual([true, true]);
    await click('.pane [data-act="accept"]');
    await click('.pane [data-act="dismiss"]');
    expect(store.every(({ state }) => state === 'dismissed')).toBe(true);
    expect(page.get<HTMLTextAreaElement>('.pane__decide textarea').element.value).toBe('');
});

test('a report that joins while the reason is written stops the press before it is sent', async () => {
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await write('It was the cache');
    change(id_of(3), { repeats: 1, seen_at: now });
    await poll();
    expect(disabled('defer')).toBe(true);
    expect(pane().text()).toContain('1 report changed');
    expect(actions).toEqual([]);
});

test('a press without an answer is unknown, never a success, and what was typed stays', async () => {
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await write('Seen it work');
    instead = () => Promise.reject(new TypeError('Failed to fetch'));
    await click('.pane [data-act="resolve"]');
    expect(pane().get('.pane__said').text()).toMatch(/^Not confirmed/);
    expect(page.get<HTMLTextAreaElement>('.pane__decide textarea').element.value).toBe('Seen it work');
    expect(view('solved').text()).toBe('SOLVED0');
});

test('without a reason and without a fix that waits, nothing is sent', async () => {
    store = [report(1)];
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await click('.pane [data-act="resolve"]');
    expect(pane().get('[role=alert]').text()).toBe('Write a reason first.');
    expect(actions).toEqual([]);
});

test('a repeat on a resolved report came back: it is first, and REOPEN is the only press', async () => {
    store = [report(1, { state: 'resolved', rev: 3, decided_at: 1_797_000_100, seen_at: 1_797_000_200, repeats: 1 }), ...[2, 3].map((seq) => report(seq, { repeats: 9 }))];
    await open();
    expect(rows()[0]).toEqual([HEAD, '2']);
    await click(`[data-problem="${HEAD}"]`);
    expect(pane().text()).toContain('It still counts as resolved: REOPEN it, then decide.');
    expect(page.findAll('.pane__decide [data-act]').map((button) => button.attributes('data-act'))).toEqual(['reopen']);
});

test('a fix is linked from the pane, and what is being written still stands after it', async () => {
    store = [report(1)];
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await write('The rename keeps it');
    await page.get('.pane__fix input').setValue('not a link');
    await page.get('.pane__fix form').trigger('submit');
    expect(pane().get('.pane__fix [role=alert]').text()).toContain('https://');
    await page.get('.pane__fix input').setValue(PULL);
    await page.get('.pane__fix form').trigger('submit');
    await settle();
    expect(actions).toEqual([{ action: 'link', id: HEAD, if_rev: 1, link: { kind: 'fix', ref: PULL } }]);
    expect(pane().get('.pane__said').text()).toContain('It resolves nothing until you do');
    expect(disabled('resolve')).toBe(false);
    await click('.pane [data-act="resolve"]');
    expect(actions[1]).toMatchObject({ action: 'resolve', reason: 'The rename keeps it', if_rev: 2 });
});

// ── one press in a row: which presses there are is in `unit/row-decisions.test.ts` ──

const notice = () => page.get('.problems__moved > span').text();

test('LATER is one press on all of a problem, its row leaves, and UNDO brings back what was there', async () => {
    store = Array.from({ length: 25 }, (_, i) => report(i + 1, i ? { same_as: HEAD } : {}));
    await open();
    expect(acts(1)).toEqual(['defer', 'dismiss']);
    page.get<HTMLElement>('.problems__row [data-act="defer"]').element.focus();
    await press_in(1, 'defer');
    expect(actions).toHaveLength(1);
    expect(actions[0]).toMatchObject({ action: 'defer', id: HEAD, if_rev: 1, group: true, reason: 'Later' });
    expect(store.every(({ state }) => state === 'deferred')).toBe(true);
    expect([rows(), notice()]).toEqual([[], 'Moved to Later.']);
    expect(page.find('.problems__said').exists()).toBe(false);
    // The button went away with its row, and the next thing to press is there.
    expect(document.activeElement?.className).toContain('problems__moved');
    await click('[data-act="undo"]');
    expect(actions[1]).toMatchObject({ action: 'reopen', id: HEAD, if_rev: 2, reason: 'Undone from the list' });
    expect([rows(), notice(), page.find('[data-act="undo"]').exists()]).toEqual([[[HEAD, '25']], 'Back in Waiting.', false]);
    await click('[data-act="put-away"]');
    expect([page.find('.problems__moved').exists(), document.activeElement?.className]).toEqual([false, expect.stringContaining('problems__search')]);
});

test('NOT A BUG on one whose fix waits takes two presses and has no UNDO, which would not bring the fix back', async () => {
    await open();
    expect(acts(1)).toEqual(['resolve', 'defer', 'dismiss']);
    await press_in(1, 'dismiss');
    expect([actions, line_row(1).get('[data-act="dismiss"]').text()]).toEqual([[], 'NOT A BUG? PRESS AGAIN']);
    await press_in(1, 'dismiss');
    expect(actions[0]).toMatchObject({ action: 'dismiss', reason: 'Not a bug' });
    expect([notice(), page.find('[data-act="undo"]').exists()]).toEqual(['Moved to Not a bug. REOPEN is there.', false]);
});

test('a press that was refused or got no answer leaves the row, and says so', async () => {
    store = [report(1), report(2)];
    await open();
    change(HEAD, { repeats: 1 }); // reported again, and this page has not polled since
    await press_in(1, 'defer');
    expect([rows().length, notice()]).toEqual([2, 'Not recorded: it has changed']);
    expect(page.get('.problems__moved').classes()).toContain('problems__moved--warn');
    instead = () => Promise.reject(new TypeError('Failed to fetch'));
    await press_in(2, 'dismiss');
    expect([rows().length, notice()]).toEqual([2, expect.stringMatching(/^Not confirmed/)]);
    await view('solved').trigger('click');
    expect(page.find('.problems__moved').exists()).toBe(false);
});

test('UNDO of one that moved since is not sent', async () => {
    store = [report(1)];
    await open();
    await press_in(1, 'defer');
    change(HEAD, { repeats: 1, seen_at: now });
    await poll();
    await click('[data-act="undo"]');
    expect([actions.length, notice()]).toEqual([1, 'It moved since, so it was not taken back: 1 report changed.']);
});

test('one press at a time: while it is out no row can be pressed', async () => {
    store = [report(1), report(2)];
    await open();
    let answer: (response: Response) => void = () => {};
    instead = () => new Promise((done) => (answer = done));
    await press_in(1, 'defer');
    expect(line_row(2).get('[data-act="defer"]').attributes('disabled')).toBeDefined();
    answer(act({ action: 'defer', id: HEAD, if_rev: 1, reason: 'Later', group: true, members: [] }));
    await settle();
    expect([notice(), line_row(2).get('[data-act="defer"]').attributes('disabled')]).toEqual(['Moved to Later.', undefined]);
});

/** A press of the mouse: `detail` is how many came in a row. */
async function mouse(button: Element, detail: number): Promise<void> {
    button.dispatchEvent(new MouseEvent('click', { bubbles: true, detail }));
    await settle();
}
test('a double-click decides about one problem, not about the next one that comes under the pointer', async () => {
    store = [report(1), report(2), report(3)];
    await open();
    const under_pointer = () => page.findAll('.problems__row')[0]!.get('[data-act="defer"]').element;
    await mouse(under_pointer(), 1);
    await mouse(under_pointer(), 2);
    expect([actions.length, rows().length]).toEqual([1, 2]);
    await mouse(under_pointer(), 1);
    expect([actions.length, rows().length]).toEqual([2, 1]);
});

test('a press that waits for its second one does not wait on the next problem that is opened', async () => {
    store = [fixed(1), fixed(2)];
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await click('.pane [data-act="dismiss"]');
    expect(pane().get('[data-act="dismiss"]').text()).toBe('NOT A BUG? PRESS AGAIN');
    await click(`[data-problem="${id_of(2)}"]`);
    expect([pane().get('.pane__title').text(), pane().get('[data-act="dismiss"]').text()]).toEqual(['Bug 2', 'NOT A BUG']);
    await click('.pane [data-act="dismiss"]');
    expect(actions).toEqual([]);
});

const written = () => page.get<HTMLTextAreaElement>('.pane__decide textarea').element.value;
const WHY = 'Only on the old schema';

test('what was written where a problem is open goes with a press in its row', async () => {
    store = [report(1), report(2)];
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await write(WHY);
    await click('.pane__head button');
    instead = () => Promise.reject(new TypeError('Failed to fetch'));
    await press_in(1, 'defer');
    await press_in(1, 'defer');
    expect(actions).toMatchObject([{ action: 'defer', id: HEAD, reason: WHY }]);
    await press_in(2, 'defer');
    expect(actions[1]).toMatchObject({ id: id_of(2), reason: 'Later' });
});

test('a reason that was recorded with a press in a row is not offered again', async () => {
    store = [report(1)];
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await write(WHY);
    await click('.pane__head button');
    await press_in(1, 'defer');
    await click('[data-act="undo"]');
    await press_in(1, 'dismiss');
    expect(actions).toMatchObject([{ action: 'defer', reason: WHY }, { action: 'reopen' }, { action: 'dismiss', reason: 'Not a bug' }]);
    expect(page.find('.pane').exists()).toBe(false);
});

test('what is written after a press in a row outlives UNDO, and still stands', async () => {
    store = [report(1)];
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await write('The first one');
    await press_in(1, 'defer');
    expect(written()).toBe('');
    await write(WHY);
    await click('[data-act="undo"]');
    expect([written(), has('accept')]).toEqual([WHY, false]);
    await press_in(1, 'dismiss');
    expect(actions.at(-1)).toMatchObject({ action: 'dismiss', reason: WHY });
});

test('what was written before another change still has to be read after UNDO', async () => {
    store = [report(1)];
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await press_in(1, 'defer');
    await write(WHY);
    change(HEAD, { repeats: 1, seen_at: now });
    await poll();
    await click('[data-act="undo"]');
    expect([actions.length, written(), has('accept')]).toEqual([1, WHY, true]);
});

test('UNDO is not offered while nobody knows whether the press ended a job', async () => {
    store = [report(1), report(2)];
    const bridge = with_fixes();
    bridge.jobs = [make_job(1, HEAD, { held: 'pull_open' })];
    const { get } = bridge;
    bridge.get = () => status(500);
    await open('.desk__note');
    await press_in(1, 'defer');
    expect(bridge.jobs[0]!.state).toBe('stopped');
    expect([notice(), page.find('[data-act="undo"]').exists()]).toEqual(['Moved to Later. REOPEN is there.', false]);
    bridge.get = get;
    await poll();
    await press_in(2, 'defer');
    expect([notice(), page.find('[data-act="undo"]').exists()]).toEqual(['Moved to Later.', true]);
});

test('a press in a row sends nothing when the problem moved since its reason was begun, and shows that instead', async () => {
    store = [report(1)];
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await write(WHY);
    change(HEAD, { repeats: 1, seen_at: now });
    await poll();
    // It is open already, as on a narrow page, where the row has its presses too.
    await press_in(1, 'dismiss');
    expect([actions, document.activeElement?.className]).toEqual([[], expect.stringContaining('pane__title')]);
    await click('.pane__head button');
    await press_in(1, 'dismiss');
    expect([actions, written(), has('accept')]).toEqual([[], WHY, true]);
    expect(document.activeElement?.className).toContain('pane__title');
});

// ── found by a review ────────────────────────────────────────────────────────

const AUDIT = 'audit-0123456789ab';
const of_review = (seq: number, more: Partial<FindingRecord> = {}) =>
    report(seq, { author: { kind: 'reviewer', name: 's1', audit_id: AUDIT }, submission_id: `${AUDIT}.concern-2`, pull: pull(40), ...more });

test('a problem that a review found says in which pull request, and shows its report', async () => {
    store = [of_review(1)];
    landed = { [pull(40)]: 'open' };
    page = mount(ProblemsTab, { props: { target: null, reviews_on: true }, attachTo: document.body });
    await settle();
    await vi.waitFor(() => expect(chips(1)).toEqual([['#40', 'Found in example/shop#40, pull request open']]), { timeout: 5_000, interval: 10 });
    expect(page.get('.found__icon').attributes('data-kind')).toBe('review');
    expect(page.find('[data-act="show-fixed"]').exists()).toBe(false);
    await click(`[data-problem="${HEAD}"]`);
    expect(pane().text()).toContain('Found in example/shop#40 · pull request open');
    await click('[data-act="show-review"]');
    expect(page.emitted('show_review')).toEqual([[{ id: AUDIT, concern: 'concern-2' }]]);
    await page.setProps({ reviews_on: false });
    expect(has('show-review')).toBe(false);
});

test('a job that waits for its pull request says so, and only a decision that was stored ends it', async () => {
    store = [of_review(1), of_review(2, { pull: pull(41) })];
    landed = { [pull(40)]: 'closed', [pull(41)]: 'open' };
    const bridge = with_fixes();
    bridge.jobs = [make_job(1, HEAD, { held: 'pull_closed' }), make_job(2, id_of(2), { held: 'pull_open' })];
    await open_fixes();
    await view('fixing').trigger('click');
    expect(line_row(1).get('.fix').text()).toContain('the pull request it was found in was closed');
    expect(line_row(2).get('.fix').text()).toContain('starts once the pull request it was found in is merged');
    expect([acts(1), acts(2)]).toEqual([['start-now', 'stop-fix', 'dismiss'], ['start-now', 'stop-fix']]);

    const states = () => bridge.jobs.map(({ state }) => state);
    instead = () => Promise.reject(new TypeError('Failed to fetch'));
    await press_in(1, 'dismiss');
    expect([states(), notice()]).toEqual([['queued', 'queued'], expect.stringMatching(/^Not confirmed/)]);
    change(HEAD, { repeats: 1 }); // reported again, and this page has not polled since
    await press_in(1, 'dismiss');
    expect([states(), notice()]).toEqual([['queued', 'queued'], 'Not recorded: it has changed']);

    // Stored: the row is gone without a poll, and REOPEN would not bring its job back.
    await press_in(1, 'dismiss');
    expect([states(), rows().map(([id]) => id)]).toEqual([['stopped', 'queued'], [id_of(2)]]);
    expect([notice(), has('undo')]).toEqual(['Moved to Not a bug. REOPEN is there.', false]);
    expect(bridge.actions).toEqual([]);
});

test('LATER where the problem is open ends its queued job, and the job is gone from the page at once', async () => {
    store = [of_review(1)];
    const bridge = with_fixes();
    bridge.jobs = [make_job(1, HEAD, { held: 'pull_open' })];
    await open_fixes();
    await view('fixing').trigger('click');
    await click(`[data-problem="${HEAD}"]`);
    change(HEAD, { repeats: 1 });
    await click('.pane [data-act="defer"]');
    expect([bridge.jobs[0]!.state, pane().get('.pane__said').text()]).toEqual(['queued', 'Not recorded: it has changed']);
    await click('.pane [data-act="accept"]');
    await click('.pane [data-act="defer"]');
    expect([bridge.jobs[0]!.state, pane().get('.pane__said').text()]).toEqual(['stopped', 'Recorded: Deferred.']);
    expect([rows(), pane().get('.pane__word').text(), pane().find('[data-act="stop-fix"]').exists()]).toEqual([[], 'Deferred', false]);
    expect(bridge.actions).toEqual([]);
});

test('START NOW is pressed in the row and where the problem is open', async () => {
    store = [of_review(1), of_review(2)];
    const bridge = with_fixes();
    bridge.jobs = [1, 2].map((seq) => make_job(seq, id_of(seq), { held: 'pull_open' }));
    await open_fixes();
    await view('fixing').trigger('click');
    await press_in(1, 'start-now');
    await click(`[data-problem="${id_of(2)}"]`);
    await click('.pane [data-act="start-now"]');
    expect(bridge.actions).toEqual(bridge.jobs.map(({ id }) => ({ action: 'start_now', job: id })));
});

test('the box that starts says which would wait for a pull request', async () => {
    store = [of_review(1), report(2)];
    landed = { [pull(40)]: 'open' };
    with_fixes();
    await open_fixes();
    await vi.waitFor(() => expect(chips(1)[0]![1]).toContain('open'), { timeout: 5_000, interval: 10 });
    await click('[data-act="fix-all"]');
    expect(start_row(1).text()).toContain('Starts once example/shop#40 is merged: it was found only there.');
    expect(start_row(2).text()).not.toContain('Starts once');
    expect(page.get('.start__what').text()).toContain('1 of them not yet: see below.');
});

// ── grouping ─────────────────────────────────────────────────────────────────

test('selected rows are joined under one of them, and one report is taken out again', async () => {
    store = [report(1), report(2, { repeats: 3 }), report(3)];
    await open();
    expect(rows()).toHaveLength(3);
    for (const seq of [1, 2]) await page.get(`input[aria-label="Select: Bug ${seq}"]`).setValue(true);
    expect(page.get<HTMLSelectElement>('.problems__under select').element.value).toBe(id_of(2));
    await page.get('.problems__under select').setValue(HEAD);
    await click('[data-act="group"]');
    expect(actions).toEqual([{ action: 'link', id: id_of(2), if_rev: 1, link: { kind: 'repeat', finding: HEAD } }]);
    expect(rows()).toEqual([[HEAD, '5'], [id_of(3), '1']]);
    expect(page.get('.problems__said').text()).toBe('Grouped: 1 joined it.');
    expect(page.find('.problems__group').exists()).toBe(false);

    await click(`[data-problem="${HEAD}"]`);
    await click(`[data-report="${id_of(2)}"]`);
    expect(pane().text()).toContain('Evidence 2');
    await click('.pane [data-act="ungroup"]');
    expect(actions[1]).toEqual({ action: 'ungroup', id: id_of(2), if_rev: 2 });
    expect(rows()).toHaveLength(3);
});

test('what looks alike is offered by the open problem, and joins nothing by itself', async () => {
    store = [report(1, { state: 'resolved', rev: 2, decided_at: 1_797_000_100 }), report(2), report(3)];
    matches = [{ id: id_of(2), strength: 'strong' }, { id: HEAD, strength: 'weak' }];
    await open();
    await click(`[data-problem="${id_of(2)}"]`);
    const alike = page.findAll('.pane__alike');
    expect(alike.map((one) => one.text())).toEqual([expect.stringContaining('maybe the same bug')]);
    await alike[0]!.get('button').trigger('click');
    await poll();
    expect(actions).toEqual([]);
    expect(page.get('.problems__group').text()).toContain('2 problems selected');
});

// ── a grouping file (`GroupingFile.vue`): what is refused, and what is sent, is in `unit/grouping-file.test.ts` ──

/** Pick a file as the operator does, and wait until it is drawn. */
async function pick(content: string, name = 'groups.json', drawn = '.grouping__groups, .grouping [role=alert]'): Promise<void> {
    const input = page.get<HTMLInputElement>('input[type=file]');
    let files = [new File([content], name)];
    Object.defineProperty(input.element, 'files', { configurable: true, get: () => files });
    // A browser empties the list when the page clears the value, so that the same file can be picked again.
    Object.defineProperty(input.element, 'value', { configurable: true, get: () => '', set: () => { files = []; } });
    await input.trigger('change');
    await vi.waitFor(() => page.get(drawn), { timeout: 5_000, interval: 10 });
    await settle();
}
const group_text = (number: number) => page.get(`[data-group="${number}"]`).text();
/** 40 reports of 12 bugs, the first 12 of them the heads. */
const twelve = (): string =>
    JSON.stringify({
        groups: Array.from({ length: 12 }, (_, i) => ({
            head: id_of(i + 1),
            members: Array.from({ length: 28 }, (_unused, at) => at).filter((at) => at % 12 === i).map((at) => id_of(13 + at)),
            ...(i === 0 ? { fix: PULL } : {}),
        })),
    });
async function until_applied(): Promise<void> {
    await vi.waitFor(() => page.get('.grouping__said'), { timeout: 5_000, interval: 5 });
    await settle();
}

test('a file of 12 groups turns 40 rows into 12 with one press, and picked again it has nothing to send', async () => {
    store = Array.from({ length: 40 }, (_, i) => report(i + 1));
    await open();
    expect(rows()).toHaveLength(40);
    await pick(twelve());
    expect(actions).toEqual([]);
    expect(page.get('.grouping__sum').text()).toBe('40 rows would become 12.');
    expect(group_text(1)).toMatch(/Not applied · 4 rows become one.*Bug 1.*is the main report.*Bug 13.*will join.*The fix example\/shop#12 will be linked/s);
    await click('.grouping [data-act="apply"]');
    await until_applied();
    expect(page.get('.grouping__said').text()).toBe('Applied 12 of 12 groups.');
    expect(page.findAll('.grouping details[open]')).toHaveLength(0);
    expect(rows()).toHaveLength(12);
    expect(actions).toHaveLength(29);
    expect(page.find('.problems__said').exists()).toBe(false);
    expect(page.find('.grouping [data-act="apply"]').exists()).toBe(false);

    await click('[data-act="close-file"]');
    expect(page.find('.grouping').exists()).toBe(false);
    const asked = vi.spyOn(page.get<HTMLInputElement>('input[type=file]').element, 'click');
    await in_menu('[data-act="group-file"]');
    expect([asked.mock.calls.length, page.find('.more__items').exists()]).toEqual([1, false]);
    expect(document.activeElement?.getAttribute('aria-label')).toBe('More');
    await pick(twelve());
    expect(page.get('.grouping__sum').text()).toBe('12 groups applied.');
    expect(actions).toHaveLength(29);
});

test('a stop halfway says which groups are applied, and APPLY goes on from there', async () => {
    store = [1, 2, 3, 4, 5].map((seq) => report(seq));
    await open();
    await pick(JSON.stringify({ groups: [{ head: HEAD, members: [id_of(2)] }, { head: id_of(3), members: [id_of(4), id_of(5)] }] }));
    change(id_of(5), { repeats: 1 }); // reported again, and this page has not polled since
    await click('.grouping [data-act="apply"]');
    await until_applied();
    expect(page.get('.grouping__said').text()).toBe(
        'Applied 1 of 2 groups (1), then stopped at group 2. 1 of 2 joined, then it stopped. Not recorded: it has changed. APPLY goes on from there.'
    );
    expect([group_text(1), group_text(2)]).toEqual([expect.stringContaining('GROUP 1 · Applied'), expect.stringContaining('GROUP 2 · Not applied · 2 rows become one')]);
    await click('.grouping [data-act="apply"]');
    await vi.waitFor(() => expect(page.get('.grouping__said').text()).toBe('Applied 1 of 1 group.'));
    expect(actions.map((action) => 'id' in action && action.id)).toEqual([2, 4, 5, 5].map(id_of));
    expect(rows()).toEqual([[id_of(3), '4'], [HEAD, '2']]);
});

test('what is refused is named beside what can be applied, and a file that is not JSON changes nothing', async () => {
    const bad = '<img src=x onerror="alert(1)">';
    store = [report(1), report(2, { description: bad }), report(3), report(4)];
    await open();
    await pick('groups: none', bad);
    expect(page.get('.grouping [role=alert]').text()).toBe('This file is not JSON.');
    await pick(JSON.stringify({ groups: [{ head: HEAD, members: [id_of(99)] }, { head: id_of(2), members: [id_of(3)] }, { head: 7, members: [bad] }] }));
    expect(page.get('.grouping__sum').text()).toMatch(/^2 rows would become 1\.\s+2 groups will not be applied:\s+1, 3\.$/);
    expect(group_text(1)).toContain(`${id_of(99)} is unknown`);
    expect(group_text(3)).toContain('could not be read');
    expect(page.find('main img').exists()).toBe(false);
    await click('.grouping [data-act="apply"]');
    await until_applied();
    expect(actions).toEqual([{ action: 'link', id: id_of(3), if_rev: 1, link: { kind: 'repeat', finding: id_of(2) } }]);
});

test('a file is checked only against every finding, and one that is too long is not read', async () => {
    store = Array.from({ length: 150 }, (_, i) => report(i + 1));
    broken_before = 51;
    await open();
    const file = JSON.stringify({ groups: [{ head: HEAD, members: [id_of(2)] }] });
    await pick(file, 'groups.json', '.grouping [role=status]');
    expect(page.get('.grouping [role=status]').text()).toContain('Every finding has to be read');
    broken_before = null;
    await poll();
    expect(page.get('.grouping__sum').text()).toBe('2 rows would become 1.');
    await pick(' '.repeat(1024 * 1024 + 1));
    expect(page.get('.grouping [role=alert]').text()).toContain('over 1 MB');
});

// ── RESOLVE ALL FIXED (`ResolveFixed.vue`): what is ticked, and where a press stops, is in `unit/resolve-fixed.test.ts` ──

const pull = (number: number) => `https://github.com/example/shop/pull/${number}`;
const fixed = (seq: number, more: Partial<FindingRecord> = {}) => report(seq, { fix: { ref: pull(seq), at: 1_797_001_000, by: 'agent' }, ...more });
/** The pull requests of a row: what each is called, and what is said of it. */
const chips = (seq: number) => line_row(seq).findAll('.problems__pull').map((chip) => [chip.text(), chip.attributes('title')]);
const show_fixed = () => page.find('[data-act="show-fixed"]');
const fixed_row = (seq: number) => page.get(`[data-fixed="${id_of(seq)}"]`);
const is_ticked = (seq: number) => fixed_row(seq).get<HTMLInputElement>('input').element.checked;
async function open_landed(): Promise<void> {
    await open();
    await vi.waitFor(() => expect(show_fixed().exists()).toBe(true), { timeout: 5_000, interval: 10 });
}
async function until_resolved(): Promise<void> {
    await click('[data-act="resolve-fixed"]');
    await vi.waitFor(() => page.get('.fixed__said'), { timeout: 5_000, interval: 5 });
    await settle();
}

test('16 problems whose fix has landed are gone after two presses', async () => {
    store = Array.from({ length: 16 }, (_, i) => fixed(i + 1));
    landed = Object.fromEntries(store.map(({ fix }) => [fix!.ref, 'landed']));
    await open_landed();
    expect(show_fixed().text()).toBe('RESOLVE ALL FIXED · 16');
    expect(page.get('.problems__bar').element.contains(show_fixed().element)).toBe(true);
    expect(chips(1)).toEqual([['#1', 'Its fix: example/shop#1, landed']]);
    await show_fixed().trigger('click');
    await settle();
    expect(actions).toEqual([]);
    expect(document.activeElement?.textContent).toBe('RESOLVE ALL FIXED');
    expect(page.get('[data-act="resolve-fixed"]').text()).toBe('RESOLVE 16');
    await until_resolved();
    expect(page.get('.fixed__said').text()).toBe('Resolved 16 of 16 problems.');
    expect(actions).toHaveLength(16);
    expect(rows()).toEqual([]);
    expect(page.find('.problems__said').exists()).toBe(false);
    await click('[data-act="close-fixed"]');
    expect([page.find('.fixed__panel').exists(), show_fixed().exists()]).toEqual([false, false]);
});

test('a stale one is left and named, and an open pull request or one nobody can tell about is only ticked by hand', async () => {
    store = [1, 2, 3, 4, 5].map((seq) => fixed(seq));
    landed = { [pull(1)]: 'landed', [pull(2)]: 'landed', [pull(3)]: 'landed', [pull(4)]: 'open' };
    await open_landed();
    expect(show_fixed().text()).toBe('RESOLVE ALL FIXED · 3');
    expect(chips(4)).toEqual([['#4', 'Its fix: example/shop#4, pull request open']]);
    expect(chips(5)).toEqual([['#5', 'Its fix: example/shop#5']]);
    await show_fixed().trigger('click');
    await settle();
    expect([1, 2, 3, 4, 5].map(is_ticked)).toEqual([true, true, true, false, false]);
    expect(fixed_row(4).text()).toContain('Has not landed: pull request open.');
    expect(fixed_row(5).text()).toContain('gh) is not logged in');
    await fixed_row(5).get('input').setValue(true);
    store.push(report(6, { same_as: id_of(2) })); // someone grouped another, and this page has not polled since
    await until_resolved();
    expect(page.get('.fixed__said').text()).toBe('Resolved 3 of 4 problems. Left 1 that changed meanwhile: “Bug 2”.');
    expect(store.filter(({ state }) => state === 'open').map(({ seq }) => seq)).toEqual([2, 4, 6]);
    expect(is_ticked(2)).toBe(false);
    expect(fixed_row(2).text()).toContain('Changed since you opened this list: 1 report joined.');
    await fixed_row(2).get('input').setValue(true);
    await click('[data-act="resolve-fixed"]');
    await vi.waitFor(() => expect(page.get('.fixed__said').text()).toBe('Resolved 1 of 1 problem.'));
    expect(rows()).toEqual([[id_of(4), '1']]);
});

test('RESOLVE ALL FIXED has reasons of its own, and leaves what was written', async () => {
    store = [fixed(1)];
    landed = { [pull(1)]: 'landed' };
    await open_landed();
    await click(`[data-problem="${HEAD}"]`);
    await write(WHY);
    await click('[data-act="show-fixed"]');
    await until_resolved();
    expect([actions.length, written()]).toEqual([1, WHY]);
});

test('RESOLVE ALL FIXED from the menu closes that, and gives the focus back to its button', async () => {
    store = [fixed(1)];
    landed = { [pull(1)]: 'open' };
    await open();
    await open_menu();
    await vi.waitFor(() => page.get('.more__items [data-act="show-fixed"]'), { timeout: 5_000, interval: 10 });
    page.get<HTMLElement>('[data-act="show-fixed"]').element.focus();
    await click('.more__items [data-act="show-fixed"]');
    expect([page.find('.more__items').exists(), document.activeElement?.className]).toEqual([false, expect.stringContaining('fixed__title')]);
    await click('[data-act="close-fixed"]');
    expect([page.find('.fixed__panel').exists(), document.activeElement?.getAttribute('data-act')]).toEqual([false, 'more']);
});

test('it stops at a press without an answer, and a second one goes on from there', async () => {
    store = [1, 2, 3].map((seq) => fixed(seq));
    landed = Object.fromEntries(store.map(({ fix }) => [fix!.ref, 'landed']));
    await open_landed();
    await show_fixed().trigger('click');
    await settle();
    instead = () => Promise.reject(new TypeError('Failed to fetch'));
    await until_resolved();
    expect(page.get('.fixed__said').text()).toMatch(/^Resolved 0 of 3 problems\. Stopped at “Bug 3”\. Not confirmed/);
    expect(actions).toEqual([]);
    await click('[data-act="resolve-fixed"]');
    await vi.waitFor(() => expect(page.get('.fixed__said').text()).toBe('Resolved 3 of 3 problems.'));
});

test('a bridge that cannot say what has landed shows the rows as they were, and no button', async () => {
    store = [fixed(1)];
    await open();
    const asked = () => vi.mocked(local_fetch).mock.calls.filter(([url]) => String(url).endsWith('/fixes/landed'));
    await vi.waitFor(() => expect(asked()).toHaveLength(1), { timeout: 5_000, interval: 10 });
    await settle();
    await poll();
    expect(asked()).toHaveLength(1);
    expect(page.get('.fixed').text()).toBe('');
    expect(chips(1)).toEqual([['#1', 'Its fix: example/shop#1']]);
    await open_menu();
    expect(show_fixed().exists()).toBe(false);
});

test('a failed read of what has landed is said, and is asked again by a press', async () => {
    store = [fixed(1)];
    landed = { [pull(1)]: 'landed' };
    const answer = routes['/fixes/landed']!;
    routes['/fixes/landed'] = () => status(500);
    await open('[data-act="ask-landed"]');
    routes['/fixes/landed'] = answer;
    expect(page.get('.fixed').text()).toContain('Could not ask which fixes have landed: the bridge answered 500.');
    expect(show_fixed().exists()).toBe(false);
    await click('[data-act="ask-landed"]');
    expect(show_fixed().text()).toBe('RESOLVE ALL FIXED · 1');
});

// ── FIX (`FixDesk.vue`): when a job is read and what a lost answer is worth is in `unit/fix-jobs.test.ts` ──

/** A bridge with fix jobs over the problems of `store`, as a press finds them. */
function with_fixes(): FixesBridge {
    fixes = fixes_bridge((subject) => {
        const problem = problems_in(store).find(({ id }) => id === subject);
        return problem && { rev: held(subject).rev, standing: problem.standing };
    });
    return fixes;
}
async function open_fixes(): Promise<void> {
    await open();
    await vi.waitFor(() => page.get('.desk'), { timeout: 5_000, interval: 10 });
    await settle();
}
const line_row = (seq: number) => page.findAll('.problems__row').find((one) => one.find(`[data-problem="${id_of(seq)}"]`).exists())!;
const word = (seq: number) => line_row(seq).get('.problems__standing').text();
const words = () => page.findAll('.problems__standing').reduce<Record<string, number>>((said, one) => ({ ...said, [one.text()]: (said[one.text()] ?? 0) + 1 }), {});
const acts = (seq: number) => line_row(seq).findAll('button[data-act]').map((button) => button.attributes('data-act'));
const start_row = (seq: number) => page.get(`[data-start="${id_of(seq)}"]`);
const has = (act_name: string) => page.find(`[data-act="${act_name}"]`).exists();
const press_in = async (seq: number, act_name: string) => {
    await line_row(seq).get(`[data-act="${act_name}"]`).trigger('click');
    await settle();
};

test('one fix is started with two presses, and its row works until its pull request is there', async () => {
    store = [report(1), report(2)];
    const bridge = with_fixes();
    await open_fixes();
    expect(words()).toEqual({ 'To do': 2 });
    await press_in(1, 'fix');
    expect(bridge.actions).toEqual([]);
    expect(document.activeElement?.textContent).toBe('FIX 1 problem');
    expect(page.get('.start__what').text()).toMatch(/^Starts 1 agent in shop\. Each agent is a session of its own and uses your plan\./);
    expect(page.get<HTMLSelectElement>('.start [data-act="fix-limit"]').element.value).toBe('3');
    await click('[data-act="start-fixes"]');
    expect(bridge.actions).toMatchObject([{ action: 'start', subjects: [{ id: HEAD, if_rev: 1, repository: SHOP }] }]);
    expect(page.find('.start').exists()).toBe(false);
    expect(page.get('.desk__said').text()).toBe('1 fix job queued.');
    expect(document.activeElement?.textContent).toBe('1 fix job queued.');
    // What an agent has is in FIXING, and no longer among what waits.
    expect([rows(), view('fixing').text()]).toEqual([[[id_of(2), '1']], 'FIXING1']);
    await view('fixing').trigger('click');
    expect([word(1), line_row(1).get('.fix').text()]).toEqual(['Working', expect.stringMatching(/^queued\s*STOP$/)]);

    bridge.work(HEAD);
    sessions = [{ session: 'fix-1', state: 'busy', lineage: { id: lineage_of(1), created_at: 1 } }];
    await poll();
    expect(page.get('.desk__line').text()).toBe('1 working · 0 queued · 0 ready');
    expect(line_row(1).get('[data-act="open-session"]').attributes('title')).toBe('Show fix-1 on the rack');
    await press_in(1, 'open-session');
    expect(vi.mocked(show_on_rack).mock.calls.map(([session]) => session)).toEqual(['fix-1']);

    bridge.move(HEAD, over(1, { state: 'ready', pr: PULL }));
    await poll();
    expect([rows(), view('waiting').text()]).toEqual([[], 'WAITING2']);
    await view('waiting').trigger('click');
    // First of what waits, before the one that was reported later.
    expect([rows().map(([id]) => id), word(1), acts(1)]).toEqual([[HEAD, id_of(2)], 'Ready for you', ['open-session', 'defer', 'dismiss']]);
    landed = { [PULL]: 'open' };
    change(HEAD, { fix: { ref: PULL, at: 1_797_003_200, by: 'agent' } });
    await poll();
    await vi.waitFor(() => expect(line_row(1).text()).toContain('#12'), { timeout: 5_000, interval: 10 });
    await vi.waitFor(() => expect(chips(1)).toEqual([['#12', 'Its fix: example/shop#12, pull request open']]), { timeout: 5_000, interval: 10 });
    // It is known not to have landed, so RESOLVE is only where the problem is open.
    expect(acts(1)).not.toContain('resolve');
});

test('60 problems are started from one box, three at once, and what another page took meanwhile is left out', async () => {
    store = Array.from({ length: 60 }, (_, i) => report(i + 1));
    const bridge = with_fixes();
    bridge.suggests = { [id_of(7)]: null, [id_of(8)]: null };
    await open_fixes();
    expect(page.get('[data-act="fix-all"]').text()).toBe('FIX ALL · 60');
    await click('[data-act="fix-all"]');
    expect(page.get('.start__what').text()).toContain('Starts 58 agents in shop, at most 3 at once.');
    await page.get('[data-act="where-all"]').setValue(TIDES);
    expect(page.get('.start__what').text()).toContain('Starts 60 agents in shop, tide-table, at most 3 at once.');

    bridge.jobs.push(make_job(1, id_of(9), at_work(1)));
    change(id_of(10), { repeats: 1 });
    await poll();
    expect(start_row(9).text()).toContain('A fix job has it already.');
    expect(start_row(10).text()).toContain('Changed since you opened this list: 1 report changed.');
    bridge.jobs.push(make_job(2, id_of(11), at_work(2))); // and this page has not polled since
    expect(page.get('[data-act="start-fixes"]').text()).toBe('START 58');
    await click('[data-act="start-fixes"]');
    expect(page.get('.start__said').text()).toBe('57 of 58 fix jobs queued. Left 1: “Bug 11” (a fix job has it already).');
    expect([words(), view('fixing').text()]).toEqual([{ 'To do': 1 }, 'FIXING59']);
    await view('fixing').trigger('click');
    expect(words()).toEqual({ Working: 59 });
    expect(page.get('.desk__line').text()).toBe('2 working · 57 queued · 0 ready');
    expect(bridge.jobs.filter(({ repository }) => repository === TIDES).map(({ subject }) => subject).sort()).toEqual([id_of(7), id_of(8)]);
    await page.get('.start [data-act="fix-limit"]').setValue('5');
    await settle();
    expect(bridge.limit).toBe(5);

    await click('[data-act="close-start"]');
    await in_menu('[data-act="stop-queued"]');
    expect(bridge.actions.some(({ action }) => action === 'stop_queued')).toBe(false);
    expect(page.get('[data-act="stop-queued"]').text()).toBe('STOP QUEUED? PRESS AGAIN');
    await click('[data-act="stop-queued"]');
    expect(page.get('.desk__said').text()).toBe('Stopped 57 queued jobs. What is at work goes on.');
    expect(words()).toEqual({ Working: 2 });
    await view('waiting').trigger('click');
    expect(words()).toEqual({ 'To do': 58 });
});

test('a start without an answer is sent again only by a press, and as the same press', async () => {
    store = [report(1), report(2)];
    const bridge = with_fixes();
    bridge.instead = ['dropped'];
    await open_fixes();
    for (const seq of [1, 2]) await page.get(`input[aria-label="Select: Bug ${seq}"]`).setValue(true);
    expect(page.get('[data-act="fix-ticked"]').text()).toBe('FIX 2');
    await click('[data-act="fix-ticked"]');
    await start_row(2).get('input').setValue(false);
    await click('[data-act="start-fixes"]');
    expect(page.get('.start__said').text()).toContain('The bridge did not answer');
    expect(start_row(2).get('input').attributes('disabled')).toBeDefined();
    await poll();
    await poll();
    expect([bridge.actions.length, bridge.jobs.length, has('start-fixes')]).toEqual([1, 0, false]);
    await click('[data-act="send-again"]');
    expect(bridge.actions[1]).toEqual(bridge.actions[0]);
    expect([bridge.jobs.length, page.find('.start').exists()]).toEqual([1, false]);
    // What was started is not selected any more.
    expect(page.get('.problems__group').text()).toContain('1 problem selected');
});

test('a problem without a repository is left out until the operator chooses one', async () => {
    store = [report(1)];
    const bridge = with_fixes();
    bridge.suggests = { [HEAD]: null };
    await open_fixes();
    await click(`[data-problem="${HEAD}"]`);
    await click('.pane [data-act="fix"]');
    const start = () => page.get('[data-act="start-fixes"]');
    expect([start().text(), start().attributes('disabled')]).toEqual(['START 0', '']);
    await start_row(1).get('select').setValue(TIDES);
    expect(start().text()).toBe('START 1');
    await click('[data-act="start-fixes"]');
    expect(bridge.jobs.map(({ repository }) => repository)).toEqual([TIDES]);
    expect(pane().get('.pane__state').text()).toBe('Working · 1 report');
});

test('where it would be fixed is asked again by a press, and a rack that serves nothing says so', async () => {
    store = [report(1)];
    const bridge = with_fixes();
    const get = bridge.get;
    bridge.get = (path, query) => (query.has('suggest') ? status(500) : get(path, query));
    await open_fixes();
    await press_in(1, 'fix');
    expect(page.get('.start').text()).toContain('Could not ask where these would be fixed: the bridge answered 500.');
    Object.assign(bridge, { get, repositories: [] });
    await click('[data-act="ask-where"]');
    expect(page.get('.start').text()).toContain('The rack serves no repository that a job can work in.');
    await click('[data-act="close-start"]');
    expect(document.activeElement?.textContent).toContain('FIX ALL');
});

test('a job that ended short says why as text, and can be started again', async () => {
    const bad = '<img src=x onerror="alert(1)">';
    store = [report(1), report(2)];
    const bridge = with_fixes();
    bridge.jobs = [make_job(1, HEAD, over(1, { state: 'cannot', reason: bad })), make_job(2, id_of(2), over(2, { state: 'ended' }, 'gone'))];
    await open_fixes();
    expect(line_row(1).get('.fix__short').text()).toBe(`The agent could not fix it: ${bad}`);
    expect(line_row(2).get('.fix__short').text()).toBe('Its session ended without a pull request.');
    expect(page.find('main img').exists()).toBe(false);
    expect(line_row(1).get('[data-act="fix"]').text()).toBe('FIX AGAIN');
    // How the queue is doing is said where its jobs are listed.
    expect(page.get('.desk__line').text()).toBe('');
    await view('fixing').trigger('click');
    expect(page.get('.desk__line').text()).toBe('0 working · 0 queued · 0 ready · 2 ended without a fix');
    expect(page.get('.problems__list').text()).toBe('No agent is fixing a problem now.');
});

test('a pull request that was closed is set aside with two presses, and FIX is back', async () => {
    store = [fixed(1), fixed(2)];
    landed = { [pull(1)]: 'closed', [pull(2)]: 'open' };
    const bridge = with_fixes();
    bridge.jobs = [1, 2].map((seq) => make_job(seq, id_of(seq), over(seq, { state: 'ready', pr: pull(seq), settled_at: 1_797_001_000 })));
    await open_fixes();
    await vi.waitFor(() => expect(chips(1)[0]![1]).toContain('pull request closed'), { timeout: 5_000, interval: 10 });
    expect(line_row(2).find('[data-act="stop-fix"]').exists()).toBe(false);
    await press_in(1, 'stop-fix');
    expect([bridge.actions.length, line_row(1).get('[data-act="stop-fix"]').text()]).toEqual([0, 'SET ASIDE? PRESS AGAIN']);
    await press_in(1, 'stop-fix');
    expect(bridge.actions).toEqual([{ action: 'stop', job: bridge.jobs[0]!.id }]);
    expect(page.get('.desk__said').text()).toContain('Set aside. Its pull request stays as it is on GitHub');
    expect([word(1), line_row(1).get('[data-act="fix"]').text()]).toEqual(['To do', 'FIX']);
    await click(`[data-problem="${id_of(2)}"]`);
    expect(pane().get('[data-act="stop-fix"]').text()).toBe('SET ASIDE');
    expect(pane().get('.fix').text()).toContain('example/shop#2 · pull request open');
});

test('sessions whose pull request has landed are closed together, also of what is resolved, and GitHub is asked once', async () => {
    store = [fixed(1), fixed(2, { state: 'resolved', rev: 2, decided_at: 1_797_002_000 }), fixed(3)];
    landed = { [pull(1)]: 'landed', [pull(2)]: 'landed', [pull(3)]: 'landed' };
    const bridge = with_fixes();
    bridge.jobs = [1, 2, 3].map((seq) => make_job(seq, id_of(seq), over(seq, { state: 'ready', pr: pull(seq), settled_at: 1_797_001_000 }, seq === 3 ? 'busy' : 'idle')));
    await open_fixes();
    await open_menu();
    await vi.waitFor(() => expect(page.get('[data-act="close-finished"]').text()).toBe('CLOSE 2 FINISHED'), { timeout: 5_000, interval: 10 });
    const asked = vi.mocked(local_fetch).mock.calls.filter(([url]) => String(url).endsWith('/fixes/landed')).flatMap(([, init]) => (JSON.parse(String(init!.body)) as FixLandedRequest).fixes.map(({ ref }) => ref));
    expect(asked.sort()).toEqual([pull(1), pull(2), pull(3)]);
    await click('[data-act="close-finished"]');
    expect(page.get('.desk').text()).toContain('Only idle sessions are closed');
    await click('[data-act="close-finished"]');
    expect(bridge.actions).toEqual([{ action: 'close_sessions', jobs: [bridge.jobs[1]!.id, bridge.jobs[0]!.id] }]);
    expect(page.get('.desk__said').text()).toBe('Closed 2 sessions.');
    expect(has('close-finished')).toBe(false);
});

test('a job at work is stopped with two presses, and a new session asks for the operator in its row', async () => {
    store = [report(1)];
    const bridge = with_fixes();
    bridge.jobs = [make_job(1, HEAD, at_work(1, 'asks'))];
    await open_fixes();
    expect(view('fixing').get('[role=img]').attributes('aria-label')).toBe('An agent asks you something');
    await view('fixing').trigger('click');
    expect(line_row(1).get('.fix').text()).toContain('waits for an answer from you');
    await press_in(1, 'stop-fix');
    await press_in(1, 'stop-fix');
    expect(page.get('.desk__said').text()).toContain('The session fix-1 stays open');
    expect(view('fixing').find('[role=img]').exists()).toBe(false);
    await view('waiting').trigger('click');
    expect(word(1)).toBe('To do');
});

test('what is pressed about a job is where the problem is open too, with its session by name', async () => {
    store = [fixed(1)];
    const bridge = with_fixes();
    ready_jobs(bridge, null);
    sessions = [{ session: 'fix-1', state: 'idle', lineage: { id: lineage_of(1), created_at: 1 } }];
    await open_fixes();
    await click(`[data-problem="${HEAD}"]`);
    await click('.pane .fix__session');
    expect(vi.mocked(show_on_rack).mock.calls.map(([session]) => session)).toEqual(['fix-1']);
    for (let press = 0; press < 2; press++) await click('.pane [data-act="merge-when-green"]');
    expect(bridge.actions).toEqual([{ action: 'finish', job: bridge.jobs[0]!.id, on: true }]);
    await click('.pane [data-act="dont-merge"]');
    for (let press = 0; press < 2; press++) await click('.pane [data-act="stop-fix"]');
    expect(bridge.actions.map(({ action }) => action)).toEqual(['finish', 'finish', 'stop']);
    expect(pane().get('.pane__state').text()).toBe('To do · 1 report');
});

test('a bridge without fix jobs shows no FIX, and one that cannot read them says so', async () => {
    store = [report(1), fixed(2)];
    await open();
    await poll();
    expect([has('fix'), has('fix-all'), page.find('.desk').exists(), page.find('[data-view="fixing"]').exists()]).toEqual([false, false, false, false]);
    expect(words()).toEqual({ Open: 1, 'Fix waits': 1 });
    page.unmount();
    const bridge = with_fixes();
    const get = bridge.get;
    bridge.get = () => status(500);
    await open('.desk__note');
    expect(page.get('.desk__note').text()).toBe('Could not read the fix jobs: the bridge answered 500. Trying again.');
    expect(has('fix')).toBe(false);
    bridge.get = get;
    await poll();
    expect(has('fix')).toBe(true);
    bridge.get = () => status(500);
    await poll();
    expect(page.get('.desk').text()).toContain('This is what was read before.');
    expect(has('fix')).toBe(true);
});

// ── a fix that finishes by itself: every word and wait is in `unit/fix-finish.test.ts` ──

const then_merge = () => page.find<HTMLInputElement>('[data-act="then-merge"]');
const start = () => page.get('[data-act="start-fixes"]');
/** A `ready` job on each of these problems, with this of its finish. */
function ready_jobs(bridge: FixesBridge, ...finishes: (Parameters<typeof finish_of>[0] | null)[]): void {
    bridge.finishes = true;
    bridge.jobs = finishes.map((finish, i) => make_job(i + 1, id_of(i + 1), over(i + 1, { state: 'ready', pr: pull(i + 1), settled_at: 1_797_001_000, finish: finish && finish_of(finish) })));
}

test('one switch makes START merge and resolve, says what that is in these repositories, and is remembered from START', async () => {
    store = [report(1), report(2), report(3)];
    const bridge = with_fixes();
    Object.assign(bridge, { finishes: true, checks: { [TIDES]: false }, suggests: { [id_of(2)]: TIDES } });
    await open_fixes();
    await press_in(1, 'fix');
    expect([then_merge().element.checked, start().text()]).toEqual([false, 'START 1']);
    expect(page.get('.start__what').text()).toContain('Nothing is merged or resolved by it.');
    await then_merge().setValue(true);
    await click('[data-act="close-start"]');
    await click('[data-act="fix-all"]');
    expect(then_merge().element.checked).toBe(false); // nothing was started with it

    const get = bridge.get;
    let answer = (): void => {};
    bridge.get = (path, query) => (query.has('checks') ? new Promise((done) => (answer = () => done(get(path, query)))) : get(path, query));
    await then_merge().setValue(true);
    await settle();
    expect(page.get('#start-merge').text()).toContain('Asking GitHub');
    expect(start().attributes('disabled')).toBeDefined();
    answer();
    await settle();
    expect(page.get('#start-merge').text()).toContain('manual merge even without checks. Pull requests in tide-table get no checks.');
    expect(page.get('.start__what').text()).not.toContain('Nothing is merged');
    expect(start().text()).toBe('START 3 · THEN MERGE');
    await click('[data-act="start-fixes"]');
    expect(bridge.actions).toMatchObject([{ action: 'start', finish: true }]);
    await view('fixing').trigger('click');
    expect(line_row(1).get('.fix').text()).toContain('auto-merge requested');

    bridge.get = get;
    bridge.jobs = [];
    await poll();
    await view('waiting').trigger('click');
    await press_in(1, 'fix');
    expect([then_merge().element.checked, start().text()]).toEqual([true, 'START 1 · THEN MERGE']);
});

test('a bridge that finishes nothing by itself gets no switch, also when this browser remembers one', async () => {
    localStorage.setItem('tldrack:fix-then-merge', 'on');
    store = [fixed(1), report(2)];
    const bridge = with_fixes();
    bridge.jobs = [make_job(1, HEAD, over(1, { state: 'ready', pr: pull(1), settled_at: 1_797_001_000 }))];
    await open_fixes();
    await open_menu();
    expect([has('merge-when-green'), has('dont-merge'), has('finish-off')]).toEqual([false, false, false]);
    await press_in(2, 'fix');
    expect([then_merge().exists(), start().text()]).toEqual([false, 'START 1']);
    await click('[data-act="start-fixes"]');
    expect(bridge.actions[0]).not.toHaveProperty('finish');
});

test('a row says how far its merge is, and one that waits says why and has SET ASIDE', async () => {
    store = [1, 2, 3, 4].map((seq) => fixed(seq));
    const bridge = with_fixes();
    ready_jobs(bridge, { waits: 'checks' }, { waits: 'repairing', repairs: 1 }, { waits: 'merging' }, { waits: 'flagged' });
    await open_fixes();
    await in_menu('[data-view="all"]');
    expect([1, 2, 3, 4].map(word)).toEqual(['Checks run', 'Repairs it (1 of 2)', 'Merging', 'Ready for you']);
    await view('fixing').trigger('click');
    expect(page.get('.desk__line').text()).toBe('0 working · 0 queued · 1 ready · 3 finishing by themselves');
    await in_menu('[data-view="all"]');
    expect(line_row(4).get('.fix').text()).toContain('Waits for you: its last turn has a ⚠️, so work may be left.');
    expect(line_row(4).get('a.problems__pull').attributes('href')).toBe(pull(4));
    expect([1, 4].map((seq) => line_row(seq).find('[data-act="stop-fix"]').exists())).toEqual([false, true]);
    expect([1, 2, 3, 4].map((seq) => line_row(seq).find('[data-act="dont-merge"]').exists())).toEqual([true, true, false, true]);
    bridge.jobs[3]!.finish = finish_of({ waits: 'own_checks' });
    await poll();
    expect(line_row(4).get('.fix').text()).toMatch(/Waits for you: .*protected.*Review and merge this PR manually\./);
    expect(line_row(4).get('a.problems__pull').attributes('href')).toBe(pull(4));
    landed = { [pull(4)]: 'landed' };
    page.unmount();
    await open_fixes();
    await vi.waitFor(() => expect(line_row(4).get('.fix').text()).toContain('it has landed, so RESOLVE it.'), { timeout: 5_000, interval: 10 });
});

test('MERGE WHEN GREEN takes two presses, DON’T MERGE one, and one more takes all of them back', async () => {
    store = [1, 2].map((seq) => fixed(seq));
    const bridge = with_fixes();
    ready_jobs(bridge, null, { waits: 'checks' });
    await open_fixes();
    const press = () => line_row(1).get('[data-act="merge-when-green"], [data-act="dont-merge"]');
    expect(acts(1)).toEqual(['merge-when-green', 'resolve']);
    expect(press().attributes('aria-label')).toBe('MERGE WHEN GREEN: Bug 1');
    await press_in(1, 'merge-when-green');
    expect([bridge.actions.length, press().text()]).toEqual([0, 'MERGE WHEN GREEN? PRESS AGAIN']);
    expect(line_row(1).get('[role=status]').text()).toContain('manual merge even without checks.');
    await press_in(1, 'merge-when-green');
    expect(bridge.actions).toEqual([{ action: 'finish', job: bridge.jobs[0]!.id, on: true }]);
    await view('fixing').trigger('click');
    expect(press().text()).toBe('DON’T MERGE');
    await press_in(1, 'dont-merge');
    await view('waiting').trigger('click');
    expect([bridge.actions[1], word(1)]).toEqual([{ action: 'finish', job: bridge.jobs[0]!.id, on: false }, 'Ready for you']);
    await open_menu();
    (page.get('[data-act="finish-off"]').element as HTMLElement).focus();
    await click('[data-act="finish-off"]');
    expect(bridge.jobs.map(({ finish }) => finish)).toEqual([null, null]);
    expect(has('finish-off')).toBe(false);
    expect(document.activeElement?.textContent?.trim()).toBe('Taken back from 1 fix job. What they open is yours to merge.');
});

test('what was done by itself is counted until the operator has looked, and SOLVED says which it was', async () => {
    const at = 1_797_002_000;
    store = [1, 2].map((seq) => fixed(seq, { state: 'resolved', rev: 2, decided_at: at }));
    history[HEAD] = [{ kind: 'decided', rev: 2, at, actor: { kind: 'operator' }, decision: 'resolve', from: 'open', to: 'resolved', reason: `Fixed by ${pull(1)}`, by_itself: { job: 'FIX-00000001', asked_at: 1 } }];
    const bridge = with_fixes();
    ready_jobs(bridge, { merged_at: at, resolved_at: at }, null);
    await open_fixes();
    expect(page.get('.desk__line').text()).toContain('1 merged and resolved since you last looked');
    await view('solved').trigger('click');
    expect([line_row(1).get('.problems__meta').text(), line_row(2).find('.problems__meta').exists()]).toEqual(['by itself', false]);
    expect([chips(1), chips(2)]).toEqual([[['#1', 'Its fix: example/shop#1']], [['#2', 'Its fix: example/shop#2']]]);
    await click(`[data-problem="${HEAD}"]`);
    expect(pane().text()).toContain('Open → Resolved by itself, as asked');
    await poll();
    expect(page.get('.desk__line').text()).toContain('1 merged and resolved'); // for as long as they look
    page.unmount();
    await open_fixes();
    expect(page.get('.desk__line').text()).not.toContain('merged and resolved');
});

// ── the list ─────────────────────────────────────────────────────────────────

test('a search finds a report under its problem, and says when nothing has the words', async () => {
    store.push(report(26, { description: 'The clock is late' }));
    await open();
    await page.get('.problems__search').setValue('evidence 17');
    expect(rows()).toEqual([[HEAD, '25']]);
    expect(view('waiting').text()).toBe('WAITING1');
    await page.get('.problems__search').setValue('no such words');
    expect(page.get('.problems__list').text()).toBe('Nothing here has all of these words.');
});

test('most recent works across views and keeps the open problem and checked row', async () => {
    store = [...twenty_five(), report(26)];
    await open();
    expect(rows()).toEqual([[HEAD, '25'], [id_of(26), '1']]);
    await page.get('.problems__check').setValue(true);
    await click('[data-problem]');
    await in_menu('[data-act="newest"]');
    expect(document.activeElement?.getAttribute('aria-label')).toBe('More');
    expect(rows()).toEqual([[id_of(26), '1'], [HEAD, '25']]);
    expect(pane().get('.pane__title').text()).toBe('Bug 1');
    expect(line_row(1).get<HTMLInputElement>('input').element.checked).toBe(true);
    await in_menu('[data-view="all"]');
    expect(rows()[0]![0]).toBe(id_of(26));
    await in_menu('[data-act="newest"]');
    expect(rows()[0]![0]).toBe(HEAD);
});

test('the list, detail and history use rack titles by lineage, with saved session names available on request', async () => {
    const name = 'wt-lead-r0101-abcd-s9';
    const other = 'wt-fix-abcd1234';
    const author = { kind: 'agent' as const, lineage: BASE.source.lineage, name };
    const lineage = lineage_of(2);
    store = [
        report(1, { source: { lineage: author.lineage, label: name }, author }),
        report(2, { same_as: HEAD, source: { lineage, label: other }, author: { kind: 'agent', lineage, name: other } }),
    ];
    history[HEAD] = [{ kind: 'captured', rev: 1, at: store[0]!.created_at, actor: author }];
    sessions = [{ session: other, auto_name: 'Unrelated namesake', state: 'idle', lineage: { id: lineage_of(3), created_at: 1 } }];
    await open();
    const found = () => page.get('.problems__source').attributes('title');
    expect(found()).toBe('Found by a session: Rename board, Fix worker');
    await page.get('.problems__search').setValue('rename board');
    await click('[data-problem]');
    expect(pane().get('.pane__places').text()).toContain('Fix worker (closed)');
    expect(pane().get('[aria-label="History"]').text()).toContain('agent Rename board');
    expect(page.text()).not.toMatch(/wt-|Unrelated namesake/);
    expect(page.html()).not.toMatch(/wt-|Unrelated namesake/);
    await in_menu('[data-act="session-ids"]');
    expect(found()).toContain(name + ', ' + other);
    expect(pane().get('[aria-label="History"]').text()).toContain(name);
    await in_menu('[data-act="session-ids"]');
    expect(page.text()).not.toContain('wt-');
});

test('a list from the menu is beside the others while it is open, and what a search finds elsewhere is one press away', async () => {
    store = [report(1), report(2, { state: 'deferred', rev: 2, decided_at: now }), report(3, { state: 'dismissed', rev: 2, decided_at: now }), report(4, { description: 'The clock is late', state: 'resolved', rev: 2, decided_at: now })];
    await open();
    await open_menu();
    expect(page.findAll('.more__items [data-view]').map((one) => one.text())).toEqual(['Later1', 'Not a bug1', 'All4']);
    await click('.more__items [data-view="deferred"]');
    expect(page.find('.more__items').exists()).toBe(false);
    expect(rows().map(([id]) => id)).toEqual([id_of(2)]);
    expect(page.get('[data-view-now="deferred"]').text()).toBe('LATER1');
    expect(acts(2)).toEqual(['reopen']);
    await click('[data-view-now]');
    expect([rows().map(([id]) => id), page.find('[data-view-now]').exists()]).toEqual([[HEAD], false]);

    await page.get('.problems__search').setValue('clock');
    expect(page.get('.problems__elsewhere').text()).toMatch(/^1 problem in the other lists has these words\./);
    await click('[data-act="show-all"]');
    expect([rows().map(([id]) => id), word(4), page.find('.problems__elsewhere').exists()]).toEqual([[id_of(4)], 'Resolved', false]);
});

test('the menu closes on Escape, on a press outside it and when the keyboard leaves it', async () => {
    await open();
    const is_open = () => page.find('.more__items').exists();
    await open_menu();
    await page.get('.more__items button').trigger('keydown', { key: 'Escape' });
    expect([is_open(), document.activeElement?.getAttribute('aria-label')]).toEqual([false, 'More']);
    await open_menu();
    await page.get('.more__items').trigger('pointerdown');
    expect(is_open()).toBe(true);
    await page.get('.problems__list').trigger('pointerdown');
    expect(is_open()).toBe(false);
    await open_menu();
    page.get<HTMLElement>('.more__items button').element.focus();
    await page.get('.more').trigger('focusout', { relatedTarget: null }); // the button under it was disabled
    expect(is_open()).toBe(true);
    page.get<HTMLElement>('.problems__search').element.focus();
    await settle();
    expect(is_open()).toBe(false);
});

test('Select shows every box until it is put away', async () => {
    store = [report(1), report(2)];
    await open();
    expect(page.find('.problems__group').exists()).toBe(false);
    await in_menu('[data-act="select"]');
    expect(page.findAll('.problems__row--picking')).toHaveLength(2);
    expect(page.get('.problems__group').text()).toMatch(/^0 problems selected.*Select the problems that are one bug\..*DONE$/s);
    await page.get('.problems__check').setValue(true);
    await click('[data-act="end-picking"]');
    expect([page.find('.problems__group').exists(), page.findAll('.problems__row--picking').length]).toEqual([false, 0]);
    expect(page.findAll<HTMLInputElement>('.problems__check').some(({ element }) => element.checked)).toBe(false);
    await in_menu('[data-act="select"]');
    await page.get('.problems__check').setValue(true);
    await in_menu('[data-act="select"]');
    expect(page.find('.problems__group').exists()).toBe(false);
});

test('a list that could not be read to its end never looks whole', async () => {
    store = Array.from({ length: 150 }, (_, i) => report(i + 1));
    broken_before = 51;
    await open();
    expect(page.get('[role=alert]').text()).toContain('Some findings could not be read');
    expect(view('waiting').text()).toBe('WAITING100+');
    broken_before = null;
    await poll();
    expect(page.find('[role=alert]').exists()).toBe(false);
    expect(view('waiting').text()).toBe('WAITING150');
    // And one too long to draw at once says how much is left.
    expect(rows()).toHaveLength(100);
    expect(page.get('.problems__more').text()).toBe('50 MORE');
    await click('.problems__more');
    expect(rows()).toHaveLength(150);
});

test('an older bridge has no finding in a group, so nothing can be grouped and one is decided alone', async () => {
    const { same_as: _, fix: _fix, decided_at: _at, seen_at: _seen, ...old } = report(1);
    store = [old];
    await open();
    expect(page.get('.problems__check').attributes('disabled')).toBeDefined();
    await click(`[data-problem="${HEAD}"]`);
    await write('Not a bug');
    instead = () => Response.json({ ok: true, finding: { ...old, rev: 2, state: 'dismissed' } });
    const sent = vi.mocked(local_fetch).mock.calls;
    await click('.pane [data-act="dismiss"]');
    const body = sent.find(([url]) => String(url).endsWith('/findings/action'))![1]!.body;
    expect(JSON.parse(String(body))).toEqual({ action: 'dismiss', id: HEAD, if_rev: 1, reason: 'Not a bug' });
});

test('markup in any text is drawn as text', async () => {
    const bad = '<img src=x onerror="alert(1)"><b>bold</b>';
    landed = { [PULL]: 'landed' };
    store = [report(1, {
        description: bad, impact: bad, next_check: bad, evidence: [{ text: bad }], fix: { ref: PULL, at: 1_797_001_000, by: 'agent' },
        source: { ...BASE.source, label: bad }, author: { ...BASE.author, name: bad },
    }), report(2, { same_as: HEAD, description: bad })];
    history[HEAD] = [{ kind: 'decided', rev: 1, at: 1, actor: { kind: 'operator' }, decision: 'reopen', from: 'deferred', to: 'open', reason: bad }];
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await page.get('.problems__check').setValue(true);
    await vi.waitFor(() => page.get('[data-act="show-fixed"]'), { timeout: 5_000, interval: 10 });
    await click('[data-act="show-fixed"]');
    expect(page.get('.fixed__line').text()).toBe(bad);
    expect(page.find('main img, main b:not(.problems__group > b)').exists()).toBe(false);
    expect(page.text().split(bad).length - 1).toBeGreaterThan(8);
});

test('the open problem closes back to its row, and its session is shown on the rack', async () => {
    await open();
    await click(`[data-problem="${HEAD}"]`);
    expect(document.activeElement?.className).toContain('pane__title');
    await click('.pane__link');
    expect(vi.mocked(show_on_rack).mock.calls.map(([session]) => session)).toEqual(['s1']);
    expect(page.get('.problems').text()).toContain('Rename board is open on the rack.');
    await click('.pane__head button');
    expect(page.find('.pane').exists()).toBe(false);
    expect((document.activeElement as HTMLElement).dataset.problem).toBe(HEAD);
});

test('a finding that another section asked for opens in its problem, and one that is gone says so', async () => {
    page = mount(ProblemsTab, { props: { target: id_of(7) }, attachTo: document.body });
    await settle();
    expect(pane().get('.pane__state').text()).toContain('25 reports');
    expect(page.get(`[data-report="${id_of(7)}"]`).attributes('aria-current')).toBe('true');
    await page.setProps({ target: 'f-ffffffffffff' });
    await settle();
    expect(page.get('.problems__absent').text()).toContain('That finding is not in the store.');
    await click('.problems__absent button');
    expect(page.find('.problems__absent').exists()).toBe(false);
});

test('what the page is asked for is opened with the focus in it, also twice and before the list is there', async () => {
    store = [report(1), report(2, { state: 'dismissed', rev: 2, decided_at: now })];
    page = mount(ProblemsTab, { props: { target: null, ask: { finding: id_of(2), at: 1 } }, attachTo: document.body });
    await settle();
    const title = () => [pane().get('.pane__title').text(), document.activeElement === pane().get('.pane__title').element];
    expect(title()).toEqual(['Bug 2', true]);
    await click('.pane__head button');
    await page.setProps({ ask: null });
    expect(page.find('.pane').exists()).toBe(false);
    await page.setProps({ ask: { finding: HEAD, at: 2 } });
    await settle();
    expect(title()).toEqual(['Bug 1', true]);
    page.get<HTMLElement>('.problems__search').element.focus();
    await page.setProps({ ask: { finding: HEAD, at: 3 } });
    await settle();
    expect(title()).toEqual(['Bug 1', true]);
});

// ── a lesson from a problem ──────────────────────────────────────────────────

const teach = () => page.find('.pane .teach');
async function open_to_teach(problem: LessonProblem): Promise<void> {
    lesson = of_head(problem);
    fixes = fixes_bridge(() => ({ rev: 1, standing: 'open' }));
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await settle();
}

test('MAKE A LESSON is one press, in the repository that is shown, and then says where it is read', async () => {
    sessions = [{ session: 'vc-7', auto_name: 'Read the reports', state: 'busy', lineage: { id: lineage_of(7), created_at: 1 } }];
    await open_to_teach({ ...NEVER_READ, reports: 25 });
    expect(teach().text()).toContain('25 reports of one problem.');
    expect(teach().findAll('option').map((one) => one.text())).toEqual(['choose a repository', 'shop', 'tide-table']);
    expect(made).toEqual([]);
    await teach().get('select').setValue(TIDES);
    await click('[data-act="make-lesson"]');
    expect(made).toEqual([{ action: 'reflect_problem', problem: HEAD, repository: TIDES, if_rev: 0 }]);
    expect(teach().text()).toContain('LESSON · Being read in vc-7');
    expect(teach().find('[data-act="make-lesson"]').exists()).toBe(false);
    await click('[data-act="lesson-session"]');
    expect(vi.mocked(show_on_rack).mock.calls.map(([session]) => session)).toEqual(['vc-7']);
});

test('a problem that nobody can place waits for the operator to say where', async () => {
    lesson = of_head(NEVER_READ);
    fixes = fixes_bridge(() => ({ rev: 1, standing: 'open' }));
    fixes.suggests[HEAD] = null;
    await open();
    await click(`[data-problem="${HEAD}"]`);
    expect(disabled('make-lesson')).toBe(true);
    await teach().get('select').setValue(SHOP);
    expect(disabled('make-lesson')).toBe(false);
});

test('a resolved problem can teach too, and its lesson opens in LESSONS, from where it leads back', async () => {
    store = store.map((one) => ({ ...one, state: 'resolved', decided_at: 1_797_001_500 }));
    lesson = of_head(TAUGHT);
    await open();
    await view('solved').trigger('click');
    await click(`[data-problem="${HEAD}"]`);
    expect(teach().text()).toContain(`Gave the lesson ${TAUGHT.reflection!.lesson}`);
    await click('[data-act="show-lesson"]');
    await vi.waitFor(() => page.get('.card .origin'), { timeout: 2_000, interval: 10 });
    expect(page.get('[role=tab][aria-selected=true]').text()).toBe('LESSONS');
    expect(page.get('#lesson-card-title').text()).toBe(DRAFT_OF_A_PROBLEM.lesson!.lesson);
    // The exchange's lesson names the exchange's problem, which has this page's first id.
    expect(DRAFT_OF_A_PROBLEM.lesson!.problem).toBe(HEAD);
    await click('[data-act="show-problem"]');
    await vi.waitFor(() => page.get('.pane'), { timeout: 2_000, interval: 10 });
    expect(page.get('[role=tab][aria-selected=true]').text()).toBe('FINDINGS');
});

test('two reports, lessons that are off and an older bridge each draw no button', async () => {
    await open_to_teach(TWO_REPORTS);
    expect(teach().exists()).toBe(false);
    page.unmount();
    lesson = null;
    await open();
    await click(`[data-problem="${HEAD}"]`);
    expect(teach().exists()).toBe(false);
    expect(vi.mocked(local_fetch).mock.calls.filter(([url]) => String(url).includes('/lessons?problem='))).toHaveLength(1);
});
