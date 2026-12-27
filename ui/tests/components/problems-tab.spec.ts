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
import { FINDINGS_OPEN_POLL_MS } from '../../src/agent-rack/findings-client.ts';
import { show_on_rack } from '../../src/agent-rack/rack-focus-ask.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import FindingsPage from '../../src/findings-page/FindingsPage.vue';
import ProblemsTab from '../../src/findings-page/ProblemsTab.vue';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn() }));
vi.mock('../../src/agent-rack/rack-focus-ask.ts', async (load) => ({ ...(await load<object>()), show_on_rack: vi.fn() }));

const { steps } = JSON.parse(readFileSync('../schemas/tests/fixtures/findings-exchange.json', 'utf8')) as {
    steps: { read?: string; reply: unknown }[];
};
const [BASE] = (steps.find(({ read }) => read === 'limit=2')!.reply as FindingPageReply).findings as [FindingRecord];
const PULL = 'https://github.com/example/shop/pull/12';
const id_of = (seq: number) => `f-${seq.toString(16).padStart(12, '0')}`;
const HEAD = id_of(1);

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
    return Response.json({ ok: true, finding: held(action.id), members: members_of(action.id) });
}

const status = (code: number) => Response.json({}, { status: code });
const routes: Record<string, (query: URLSearchParams, init?: RequestInit) => unknown> = {
    '/features': () => ({ features: [{ key: 'shared_memory', on: true }] }),
    '/decision-secret': () => ({ secret: 'c'.repeat(64) }),
    '/snapshot': () => ({ sessions: [{ session: 's1', auto_name: 'Rename board', state: 'idle', lineage: { id: BASE.source.lineage, created_at: 1 } }] }),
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
    '/findings/action': (_, init) => {
        const answer = instead;
        instead = null;
        return answer ? answer() : act(JSON.parse(String(init!.body)));
    },
};

beforeAll(async () => {
    await import('../../src/findings-page/ProblemsTab.vue');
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
const pane = () => page.get('.pane');
const write = (text: string) => page.get('.pane__decide textarea').setValue(text);
const disabled = (act_name: string) => page.get(`.pane [data-act="${act_name}"]`).attributes('disabled') !== undefined;

// ── the done-when line ───────────────────────────────────────────────────────

test('25 reports are one row, and one press resolves them all, with the pull request in SOLVED', async () => {
    await open();
    expect(rows()).toEqual([[HEAD, '25']]);
    expect(view('waiting').text()).toBe('WAITING · 1');
    await click(`[data-problem="${HEAD}"]`);
    expect(pane().get('.pane__title').text()).toBe('Fix waits · 25 reports');
    expect(pane().get('[data-act="resolve"]').text()).toBe('resolve all · by example/shop#12');
    await click('.pane [data-act="resolve"]');
    expect(actions).toHaveLength(1);
    expect(actions[0]).toMatchObject({ action: 'resolve', id: HEAD, group: true, reason: `Fixed by ${PULL}` });
    expect(store.every(({ state }) => state === 'resolved')).toBe(true);
    expect(pane().get('.pane__said').text()).toBe('Recorded: Resolved.');
    expect(rows()).toEqual([]);
    await view('solved').trigger('click');
    expect(view('solved').text()).toBe('SOLVED · 1');
    expect(rows()).toEqual([[HEAD, '25']]);
    expect(page.get('.problems__meta').text()).toMatch(/resolved .*20\d\d.* by example\/shop#12/);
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
    expect(view('solved').text()).toBe('SOLVED · 0');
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
    expect(document.activeElement?.textContent).toContain('GROUP FROM A FILE');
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

// ── the list ─────────────────────────────────────────────────────────────────

test('a search finds a report under its problem, and says when nothing has the words', async () => {
    store.push(report(26, { description: 'The clock is late' }));
    await open();
    await page.get('.problems__search').setValue('evidence 17');
    expect(rows()).toEqual([[HEAD, '25']]);
    expect(view('all').text()).toBe('ALL · 1');
    await page.get('.problems__search').setValue('no such words');
    expect(page.get('.problems__list').text()).toBe('Nothing here has all of these words.');
});

test('a list that could not be read to its end never looks whole', async () => {
    store = Array.from({ length: 150 }, (_, i) => report(i + 1));
    broken_before = 51;
    await open();
    expect(page.get('[role=alert]').text()).toContain('Some findings could not be read');
    expect(view('waiting').text()).toBe('WAITING · 100+');
    broken_before = null;
    await poll();
    expect(page.find('[role=alert]').exists()).toBe(false);
    expect(view('waiting').text()).toBe('WAITING · 150');
    // And one too long to draw at once says how much is left.
    expect(rows()).toHaveLength(100);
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
    store = [report(1, {
        description: bad, impact: bad, next_check: bad, evidence: [{ text: bad }],
        source: { ...BASE.source, label: bad }, author: { ...BASE.author, name: bad },
    }), report(2, { same_as: HEAD, description: bad })];
    history[HEAD] = [{ kind: 'decided', rev: 1, at: 1, actor: { kind: 'operator' }, decision: 'reopen', from: 'deferred', to: 'open', reason: bad }];
    await open();
    await click(`[data-problem="${HEAD}"]`);
    await page.get('.problems__check').setValue(true);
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
    expect(pane().get('.pane__title').text()).toContain('25 reports');
    expect(page.get(`[data-report="${id_of(7)}"]`).attributes('aria-current')).toBe('true');
    await page.setProps({ target: 'f-ffffffffffff' });
    await settle();
    expect(page.get('.problems__absent').text()).toContain('That finding is not in the store.');
    await click('.problems__absent button');
    expect(page.find('.problems__absent').exists()).toBe(false);
});
