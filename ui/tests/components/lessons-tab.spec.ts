/**
 * What turns a lesson into code, on the findings page (`LessonsTab.vue`, `LessonFix.vue`), over a scripted bridge that keeps lessons and fix
 * jobs as the real one does. What the section itself says is in `lessons.spec.ts`; the states and what is sent are in
 * `unit/lesson-fixes.test.ts`; the parts that the problems share are in `problems-tab.spec.ts` too. Every text is invented.
 */
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest';
import type { FixLandedRequest, FixLandedState } from '@tldrack/schemas/fixes.ts';
import { lesson_record_schema, type LessonAction, type LessonDetailReply, type LessonRecord } from '@tldrack/schemas/lessons.ts';
import { LESSONS_OPEN_POLL_MS } from '../../src/agent-rack/lessons-client.ts';
import { show_on_rack } from '../../src/agent-rack/rack-focus-ask.ts';
import { local_fetch } from '../../src/engine/terminal/local-network-gate.ts';
import FindingsPage from '../../src/findings-page/FindingsPage.vue';
import { PAGE_TABS } from '../../src/findings-page/page-tabs.ts';
import SectionTab from '../../src/findings-page/SectionTab.vue';
import { at_work, fixes_bridge, lineage_of, make_job, over, type FixesBridge } from '../fixes-bridge.ts';
import { KEPT, reply } from '../lessons-exchange.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn() }));
vi.mock('../../src/agent-rack/rack-focus-ask.ts', async (load) => ({ ...(await load<object>()), show_on_rack: vi.fn() }));

const WHOLE = reply<LessonDetailReply>('The lesson with its whole history');
const T = 1_797_003_000;
const id_of = (seq: number) => `L-${seq.toString(16).padStart(8, '0')}`;
const pull = (number: number) => `https://github.com/example/shop/pull/${number}`;
const KNOWN = { again: 0, runs: 0, claim: null, applied: null, came_back: null };
const kept = (seq: number, more: Partial<LessonRecord> = {}): LessonRecord =>
    lesson_record_schema.parse({ ...KEPT, id: id_of(seq), seq, expires_at: 4_000_000_000, cue: `cue ${seq}`, lesson: `Lesson ${seq}`, ...KNOWN, ...more });
const claim = (number: number, at = T + 200) => ({ link: pull(number), at });
const applied = (number: number, at: number) => ({ state: 'retired', claim: claim(number, at - 1), applied: claim(number, at) }) as const;

// ── a small bridge ───────────────────────────────────────────────────────────

let store: LessonRecord[];
let actions: LessonAction[];
/** What the next press on a lesson gets in place of the store's answer. */
let instead: (() => Response) | null;
let landed: Record<string, FixLandedState>;
/** The fix jobs; null: a bridge from before them. */
let fixes: FixesBridge | null;
/** The bridge knows no applied lesson. */
let older: boolean;
/** Which job's session is a live row of the rack. */
let rack_job: number;
let page: VueWrapper;

const held = (id: string) => store.find((one) => one.id === id)!;
const status = (code: number, body: unknown = {}) => Response.json(body, { status: code });
const drawn = (lesson: LessonRecord) => {
    if (!older) return lesson;
    const { runs: _runs, claim: _claim, applied: _applied, came_back: _back, ...known } = lesson;
    return known;
};
function change(id: string, more: Partial<LessonRecord>): LessonRecord {
    store = store.map((one) => (one.id === id ? lesson_record_schema.parse({ ...one, rev: one.rev + 1, ...more }) : one));
    return held(id);
}
/** The job's session opens its pull request, which claims the lesson. */
function claims(id: string, number: number): void {
    const { seq } = fixes!.jobs.find(({ subject }) => subject === id)!;
    fixes!.move(id, over(seq, { state: 'ready', pr: pull(number) }));
    change(id, { claim: claim(number) });
}

const routes: Record<string, (query: URLSearchParams, init?: RequestInit) => unknown> = {
    '/features': () => ({ features: ['shared_memory', 'lead_lessons'].map((key) => ({ key, on: true })) }),
    '/decision-secret': () => ({ secret: 'c'.repeat(64) }),
    '/snapshot': () => ({ sessions: [{ session: 's1', auto_name: 'Make a hook', state: 'idle', lineage: { id: lineage_of(rack_job), created_at: 1 } }] }),
    '/lessons/counts': () => ({ waiting: 0, oldest_waiting_at: null, drafts: 0, paused: 0, expired: 0 }),
    '/lessons': (query) => {
        const id = query.get('id');
        if (id) return { ...WHOLE, lesson: drawn(held(id)), history: [], next_before: null, assignments: [], given: 0, held_out: 0 };
        if (query.has('runs')) return { runs: [], next_before_run: null };
        const state = query.get('state');
        if (state === 'applied' && older) return status(400, { ok: false, code: 'invalid', error: 'no such state' });
        const among = store.filter((one) => state === null || (state === 'applied' ? one.applied : one.state === state));
        return { lessons: among.sort((a, b) => b.seq - a.seq).map(drawn), next_before: null, unassigned: 0 };
    },
    '/lessons/action': (_, init) => {
        const action = JSON.parse(String(init!.body)) as LessonAction;
        const answer = instead;
        instead = null;
        if (answer) return answer();
        actions.push(action);
        if (action.action !== 'applied') throw new Error('nothing here decides otherwise');
        const lesson = held(action.id);
        if (lesson.rev !== action.if_rev) return status(409, { ok: false, code: 'stale_rev', error: 'it has changed', lesson });
        return { ok: true, lesson: change(action.id, { state: 'retired', applied: { link: action.link, at: T + 900 } }) };
    },
    '/fixes/landed': (_, init) => ({
        fixes: (JSON.parse(String(init!.body)) as FixLandedRequest).fixes.map(({ ref }) => ({ ref, state: landed[ref] ?? 'unknown', reason: landed[ref] ? null : 'signed_out' })),
    }),
    '/fixes': (query) => (fixes ? fixes.get('/fixes', query) : status(404)),
    '/fixes/counts': (query) => (fixes ? fixes.get('/fixes/counts', query) : status(404)),
    '/fixes/action': (_, init) => (fixes ? fixes.act(JSON.parse(String(init!.body))) : status(404)),
};
const real = { ...routes };

beforeAll(async () => {
    await import('../../src/findings-page/SectionTab.vue');
    await import('../../src/findings-page/LessonsTab.vue');
}, 60_000);
beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] });
    vi.mocked(show_on_rack).mockResolvedValue('shown');
    Object.assign(routes, real);
    store = [];
    actions = [];
    instead = null;
    landed = {};
    older = false;
    rack_job = 1;
    fixes = fixes_bridge((id) => {
        const lesson = store.find((one) => one.id === id);
        return lesson && { rev: lesson.rev, standing: lesson.state };
    });
    vi.mocked(local_fetch).mockImplementation(async (input, init) => {
        const url = new URL(String(input));
        const answer = routes[url.pathname]?.(url.searchParams, init) ?? status(404);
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
async function poll(): Promise<void> {
    await vi.advanceTimersByTimeAsync(LESSONS_OPEN_POLL_MS);
    await settle();
}
const tab = async (label: string) => {
    await page.findAll('.lessons__tab').find((one) => one.text().startsWith(label))!.trigger('click');
    await settle();
};
async function open(label = 'Kept'): Promise<void> {
    window.history.replaceState(null, '', '/findings.html#lessons');
    page = mount(FindingsPage, { attachTo: document.body });
    await vi.waitFor(() => page.get('.lessons__tab'), { timeout: 2_000, interval: 10 });
    await settle();
    await tab(label);
}
const acts = (name: string) => page.findAll(`[data-act="${name}"]`);
const press = async (name: string) => {
    await page.get(`[data-act="${name}"]`).trigger('click');
    await settle();
};
const twice = async (name: string) => {
    await press(name);
    await press(name);
};
const press_text = async (text: string) => {
    await page.findAll('button').find((button) => button.text() === text)!.trigger('click');
    await settle();
};
const rows = () => page.findAll('.lessons__list > li').map((row) => row.get('.lessons__line').text());
const row = (seq: number) => page.findAll('.lessons__list > li').find((one) => one.find(`[data-lesson="${id_of(seq)}"]`).exists())!;
const text = () => page.get('[role=tabpanel]').text();

// ── applying ─────────────────────────────────────────────────────────────────

test('no lesson: the tabs say so, and there is nothing to apply or to mark', async () => {
    await open();
    expect(text()).toContain('No kept lessons.');
    await tab('Applied');
    expect(text()).toContain('No lesson has become code yet.');
    expect([...acts('fix-all'), ...acts('fix'), ...acts('mark-applied'), ...acts('resolve-all')]).toHaveLength(0);
});

test('one lesson goes from APPLY to its pull request to APPLIED, two presses each', async () => {
    store = [kept(1), kept(2, { runs: 4 })];
    await open();
    expect(rows()).toEqual(['When cue 2: Lesson 2', 'When cue 1: Lesson 1']); // what keeps recurring is first
    expect(row(2).text()).toContain('Keeps recurring: in 4 runs');
    expect(row(1).text()).toContain('To do');
    await row(1).get('[data-act="fix"]').trigger('click');
    await settle();
    expect(fixes!.actions).toEqual([]);
    expect(text()).toContain('APPLY 1 lesson');
    expect(text()).toContain('a script, a test, a hook or a skill');
    await press('start-fixes');
    expect(fixes!.actions).toMatchObject([{ action: 'start', subjects: [{ id: id_of(1), if_rev: KEPT.rev }] }]);
    fixes!.work(id_of(1));
    await poll();
    expect(row(1).text()).toContain('Working');
    expect(row(1).text()).toContain('Make a hook');
    expect(text()).toContain('1 working · 0 queued · 0 ready');
    await row(1).get('.fix__session').trigger('click');
    await settle();
    expect(show_on_rack).toHaveBeenCalledWith('s1', expect.anything());
    expect(text()).toContain('Make a hook');

    claims(id_of(1), 7);
    landed[pull(7)] = 'open';
    await poll();
    expect(row(1).text()).toContain('Ready for you');
    expect(row(1).get('a').attributes('href')).toBe(pull(7));
    expect(row(1).text()).toContain('pull request open');
    expect(row(1).find('[data-act="mark-applied"]').exists()).toBe(false); // it has not landed

    landed[pull(7)] = 'landed';
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    document.dispatchEvent(new Event('visibilitychange'));
    await settle();
    await press('mark-applied');
    expect(actions).toEqual([]);
    await press('mark-applied');
    expect(actions).toEqual([{ action: 'applied', id: id_of(1), if_rev: KEPT.rev + 1, link: pull(7) }]);
    expect(rows()).toEqual(['When cue 2: Lesson 2']);
    expect(page.get('.lessons-tab__said').text()).toBe('When cue 1: Lesson 1: Recorded: Applied.');
    await tab('Applied');
    expect(row(1).text()).toContain('became code in');
    expect(row(1).get('a').attributes('href')).toBe(pull(7));
});

test('APPLY ALL is about the tab that is shown, and says which numbers are of problems too', async () => {
    store = [kept(1), kept(2), kept(3, applied(3, T))];
    fixes!.jobs = [make_job(1, 'f-000000000009', at_work(9))];
    await open();
    expect(page.get('.desk__line').text()).toBe('1 working · 0 queued · 0 ready · problems and lessons together');
    expect(page.get('[data-act="fix-all"]').text()).toBe('APPLY ALL · 2');
    await press('fix-all');
    await press('start-fixes');
    expect(fixes!.jobs.map(({ subject }) => subject)).toEqual(['f-000000000009', id_of(2), id_of(1)]);
    expect(text()).toContain('2 jobs queued.');
    await twice('stop-queued');
    expect(fixes!.actions.at(-1)).toEqual({ action: 'stop_queued' });
    await tab('Applied');
    expect(acts('fix-all')).toHaveLength(0);
});

test('a start without an answer is sent again only by a press, and as the same one', async () => {
    store = [kept(1)];
    fixes!.instead = ['lost'];
    await open();
    await press('fix-all');
    await press('start-fixes');
    await poll();
    expect([fixes!.actions.length, acts('start-fixes').length]).toEqual([1, 0]);
    await press('send-again');
    const [first, second] = fixes!.actions as { press: string }[];
    expect(second!.press).toBe(first!.press);
    expect(fixes!.jobs).toHaveLength(1);
});

test('a job that ended short says why, and an open lesson has its state and can stop its job', async () => {
    store = [kept(1), kept(2)];
    fixes!.jobs = [make_job(1, id_of(1), over(1, { state: 'cannot', reason: '<b>It is a matter of taste</b>' })), make_job(2, id_of(2), at_work(2))];
    rack_job = 2;
    await open();
    expect(row(1).text()).toContain('The agent could not apply it: <b>It is a matter of taste</b>');
    expect(row(1).get('[data-act="fix"]').text()).toBe('APPLY AGAIN');
    await page.get(`[data-lesson="${id_of(2)}"]`).trigger('click');
    await settle();
    expect(page.get('.lessons__detail').text()).toContain('Working');
    await page.get('.lessons__detail .fix__session').trigger('click');
    await settle();
    expect(show_on_rack).toHaveBeenCalledWith('s1', expect.anything());
    await twice('stop-fix');
    expect(fixes!.jobs[1]!.state).toBe('stopped');
    expect(page.get('.lessons__detail').text()).toContain('To do');
    await press('fix');
    expect(text()).toContain('APPLY 1 lesson');
    await press_text('← LIST');
    await tab('Paused');
    expect(text()).not.toContain('APPLY 1 lesson');
});

// ── marking ──────────────────────────────────────────────────────────────────

test('MARK ALL APPLIED marks what has landed with two presses, and leaves one that moved', async () => {
    store = [1, 2, 3, 4].map((seq) => kept(seq, { claim: claim(seq) }));
    landed = { [pull(1)]: 'landed', [pull(2)]: 'landed', [pull(3)]: 'landed', [pull(4)]: 'open' };
    await open();
    await press_text('MARK ALL APPLIED · 3');
    expect(actions).toEqual([]);
    const box = page.get('[aria-label="MARK ALL APPLIED"]');
    expect(box.text()).toContain('3 of 4 lessons ticked.');
    instead = () => status(409, { ok: false, code: 'stale_rev', error: 'it has changed', lesson: change(id_of(3), {}) });
    await press_text('MARK 3 APPLIED');
    await settle();
    expect(actions.map((action) => 'id' in action && action.id)).toEqual([id_of(2), id_of(1)]);
    expect(text()).toContain('Marked 2 of 3 lessons applied. Left 1 that changed meanwhile: “When cue 3: Lesson 3”.');
    expect(rows()).toEqual(['When cue 4: Lesson 4', 'When cue 3: Lesson 3']);
});

test('an open lesson can be marked before GitHub says that it landed, and a refusal is said', async () => {
    store = [kept(1, { claim: claim(1) })];
    await open();
    expect(acts('mark-applied')).toHaveLength(0);
    await page.get(`[data-lesson="${id_of(1)}"]`).trigger('click');
    await settle();
    instead = () => status(422, { ok: false, code: 'bad_transition', error: 'it is retired' });
    await twice('mark-applied');
    expect(page.get('.lessons__said').text()).toBe('Not recorded: it is retired');
    expect(page.find('.lessons-tab__said').exists()).toBe(false);
    await twice('mark-applied');
    expect(actions).toHaveLength(1);
    expect(page.get('.lessons__title').text()).toContain('Applied');
    expect(acts('mark-applied')).toHaveLength(0);
});

test('a lesson that is open while another tab is shown has its state too', async () => {
    store = [kept(1, applied(1, T))];
    await open('Applied');
    await page.get(`[data-lesson="${id_of(1)}"]`).trigger('click');
    await settle();
    change(id_of(1), {}); // reread by itself, before the list is
    const list = real['/lessons']!;
    routes['/lessons'] = (query) => (query.has('id') ? list(query) : status(500));
    await poll();
    expect(page.get('.lessons__detail').text()).toContain('Done');
    expect(page.get('.lessons__detail').text()).toContain('became code in');
});

test('a mark in a row that is refused says so, and the row stays', async () => {
    store = [kept(1, { claim: claim(1) })];
    landed = { [pull(1)]: 'landed' };
    await open();
    instead = () => status(503, { ok: false, code: 'off', error: 'lessons are off' });
    await twice('mark-applied');
    expect(actions).toEqual([]);
    expect(page.find('.lessons-tab__said').exists() ? page.get('.lessons-tab__said').text() : '').toContain('Not recorded: lessons are off');
});

// ── what became code ─────────────────────────────────────────────────────────

test('APPLIED lists each with its link, and one that came back is on top and says who taught it again', async () => {
    store = [kept(1, { ...applied(1, T), again: 2, came_back: { runs: 2, run: KEPT.run!, at: T + 5 } }), kept(2, applied(2, T + 1)), kept(3, applied(3, T + 2)), kept(4)];
    await open('Applied');
    expect(rows()).toEqual(['When cue 1: Lesson 1', 'When cue 3: Lesson 3', 'When cue 2: Lesson 2']);
    expect(row(1).text()).toContain(`Came back after it was applied: 2 later runs taught it again, the newest ${KEPT.run}`);
    expect(row(1).text()).toContain('Done · came back');
    expect(row(2).text()).not.toContain('Came back');
    expect([1, 3, 2].map((seq) => row(seq).get('a').attributes('href'))).toEqual([pull(1), pull(3), pull(2)]);
    await page.get(`[data-lesson="${id_of(1)}"]`).trigger('click');
    await settle();
    expect(page.get('.lessons__detail').text()).toContain('Came back after it was applied');
});

test('what a session wrote as a link is an address only when it is a plain one', async () => {
    store = [kept(1, { state: 'retired', applied: { link: pull(1), at: T } })];
    const history = [{ kind: 'claimed', rev: KEPT.rev, at: T, by: { lineage: lineage_of(1), name: 'fix-1' }, link: pull(1) }];
    routes['/lessons'] = (query) => {
        const answer = real['/lessons']!(query);
        return query.has('id') ? { ...(answer as object), history } : answer;
    };
    await open('Applied');
    await page.get(`[data-lesson="${id_of(1)}"]`).trigger('click');
    await settle();
    expect(page.findAll('.lessons__detail ol a').map((link) => [link.attributes('href'), link.attributes('rel')])).toEqual([[pull(1), 'noopener noreferrer']]);
});

// ── a bridge that cannot ─────────────────────────────────────────────────────

test('an older bridge shows its lessons with no APPLY, no state and no error', async () => {
    store = [kept(1), kept(2, applied(2, T))];
    older = true;
    fixes = null;
    await open();
    expect(rows()).toEqual(['When cue 1: Lesson 1']);
    expect(row(1).text()).not.toMatch(/To do|APPLY/);
    expect(page.find('.desk').exists()).toBe(false);
    expect(text()).not.toMatch(/could not/i);
    await tab('Applied');
    expect(text()).toContain('This bridge cannot say which lessons became code.');
    expect(text()).not.toContain('No lesson has become code yet');
});

test('a bridge with fix jobs that cannot apply a lesson offers none', async () => {
    store = [kept(1)];
    older = true;
    await open();
    expect(row(1).text()).not.toMatch(/To do|APPLY/);
    expect(acts('fix-all')).toHaveLength(0);
});

test('with Shared memory off nothing asks for a job, why there is no APPLY is said, and an open lesson can be marked', async () => {
    store = [kept(1), kept(2, { claim: claim(2) })];
    let shared = false;
    routes['/features'] = () => ({ features: [{ key: 'shared_memory', on: shared }, { key: 'lead_lessons', on: true }] });
    await open();
    await poll();
    expect(vi.mocked(local_fetch).mock.calls.filter(([input]) => String(input).includes('/fixes'))).toEqual([]);
    expect(text()).toContain('APPLY is off with Shared memory.');
    expect([...acts('fix'), ...acts('mark-applied')]).toHaveLength(0);
    shared = true;
    await vi.advanceTimersByTimeAsync(60_000);
    await settle();
    expect(acts('fix')).toHaveLength(1);
    expect(text()).not.toContain('APPLY is off');
    shared = false;
    await vi.advanceTimersByTimeAsync(60_000);
    await settle();
    expect(acts('fix')).toHaveLength(0);
    await page.get(`[data-lesson="${id_of(2)}"]`).trigger('click');
    await settle();
    await twice('mark-applied');
    expect(held(id_of(2)).applied?.link).toBe(pull(2));
});

// ── a lesson that a problem taught ───────────────────────────────────────────

test('it opens once on the lesson that was asked for, and leads to its problem', async () => {
    const problem = 'f-0123456789ab';
    store = [kept(1, { run: null, problem }), kept(2)];
    const props = { tab: PAGE_TABS.find(({ id }) => id === 'lessons')!, target: id_of(1), has_memory: true };
    page = mount(SectionTab, { attachTo: document.body, props });
    await vi.waitFor(() => page.get('[data-act="show-problem"]'), { timeout: 2_000, interval: 10 });
    expect(page.text()).toContain('Lesson 1');
    await press('show-problem');
    expect(page.emitted('go')).toEqual([['findings', problem]]);
    await press_text('← LIST');
    await tab('Kept');
    expect(rows()).toHaveLength(2);
    await page.setProps({ has_memory: false });
    expect(acts('show-problem')).toHaveLength(0);
});
