/**
 * The rack's LESSONS client (`lessons-client.ts`): what a folded section may ask, what each tab reads, the answers it
 * must drop, and how a press is sent. What it shares with FINDINGS (`section-reads.ts`, `switched-section.ts`) is tested
 * in `findings-client.test.ts` too; here it is held for this section's own routes and shapes.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import {
    LESSONS_PAGE_DEFAULT,
    LESSONS_PAGE_MAX,
    type LessonAction,
    type LessonCounts,
    type LessonDetailReply,
    type LessonPageReply,
    type LessonRecord,
    type LessonRun,
    type LessonRunsReply,
} from '@tldrack/schemas/lessons.ts';

import {
    LESSONS_EVERY_POLLS,
    LESSONS_FOLDED_POLL_MS,
    LESSONS_OPEN_POLL_MS,
    create_lessons_owner,
    parse_lessons_command,
    type LessonsCommand,
    type LessonsDetail,
    type LessonsList,
    type LessonsOutcome,
    type LessonsTab,
} from '../../src/agent-rack/lessons-client.ts';
import { DRAFT, KEPT, WAITING_RUN, reply, step, steps } from '../lessons-exchange.ts';
import { section_rack, settle } from '../section-rack.ts';

const COUNTS = reply<LessonCounts>('Four runs wait');
const EMPTY_COUNTS = reply<LessonCounts>('Nothing is there');
const WAITING = reply<LessonRunsReply>('The runs that wait');
const NEWEST_RUNS = reply<LessonRunsReply>('The newest two runs');
const NEXT_RUNS = reply<LessonRunsReply>('The runs after those');
const LAST_RUN = reply<LessonRunsReply>('The last run');
const DETAIL = reply<LessonDetailReply>('The draft, what its run tried');
const WHOLE = reply<LessonDetailReply>('The lesson with its whole history');
const KEEP = step('KEEP with an edited lesson');
const STALE_DROP = step('DROP from a page that still shows the draft');
const REFLECT = step('The operator presses REFLECT: the first');
const STALE_REFLECT = step('A page from before the failure presses again');
const OFF = reply('So are the counts');
const SECRET = { secret: 'a'.repeat(64) };

const page = (lessons: LessonRecord[], next_before: number | null = null): LessonPageReply => ({ lessons, next_before, unassigned: 0 });
const draft = (seq: number): LessonRecord => ({ ...DRAFT, id: `L-${seq.toString(16).padStart(8, '0')}`, seq });
const run_of = (n: number, more: Partial<LessonRun> = {}): LessonRun => ({
    ...WAITING_RUN,
    run: `R0500-${n.toString(16).padStart(4, '0')}`,
    ended_at: 1_760_000_000 + n,
    ...more,
});
const runs_page = (runs: LessonRun[], next_before_run: string | null = null): LessonRunsReply => ({ runs, next_before_run });

function rack() {
    const r = section_rack('lead_lessons', create_lessons_owner);
    return {
        ...r,
        act: (command: LessonsCommand) => r.act(command),
        list: (): LessonsList => {
            const list = r.owner.view()?.list;
            assert.ok(list, 'the section is open');
            return list;
        },
        detail: (): LessonsDetail => {
            const detail = r.owner.view()?.list?.detail;
            assert.ok(detail, 'a lesson is being read');
            return detail;
        },
        outcomes: (): readonly LessonsOutcome[] => r.owner.view()?.press?.outcomes ?? [],
        posts: () => r.log.filter((one) => one.path === '/lessons/action'),
    };
}
type Rack = ReturnType<typeof rack>;

/** On, folded and counted. */
async function folded(): Promise<Rack> {
    const r = rack();
    await r.turn(true);
    await r.answer('/lessons/counts', COUNTS);
    return r;
}

/** Open on a tab, every read answered. */
async function opened(tab: LessonsTab = 'draft', first: LessonPageReply | LessonRunsReply = page([DRAFT])): Promise<Rack> {
    const r = await folded();
    await r.act({ do: 'open', tab });
    await r.answer('/lessons/counts', COUNTS);
    await r.answer('/lessons', first);
    return r;
}

/** Reading the draft, every read answered. */
async function reading(): Promise<Rack> {
    const r = await opened();
    await r.act({ do: 'read', id: DRAFT.id });
    await r.answer('/lessons/counts', COUNTS);
    await r.answer('/lessons', page([DRAFT]), 200, { state: 'draft' });
    await r.answer('/lessons', DETAIL, 200, { id: DRAFT.id });
    return r;
}

const send = (action: LessonAction): LessonsCommand => ({ do: 'send', action });

describe('a folded section', () => {
    test('asks for the counts and nothing else, at the folded pace', async () => {
        const r = await folded();
        assert.deepEqual(r.view(), { count: { status: 'ready', counts: COUNTS }, list: null, press: null, busy: false });
        assert.deepEqual(r.paces(), [LESSONS_FOLDED_POLL_MS]);
        for (let i = 0; i < 3; i++) {
            await r.poll();
            await r.answer('/lessons/counts', COUNTS);
        }
        assert.deepEqual(new Set(r.paths()), new Set(['/features', '/lessons/counts']));
        assert.ok(r.log.every((one) => Object.keys(one.query).length === 0));
    });

    test('does nothing about a press that needs an open section', async () => {
        const r = await folded();
        const before = r.log.length;
        await r.act(send(REFLECT.act!));
        await r.act({ do: 'read', id: DRAFT.id });
        await r.act({ do: 'preview' });
        await r.act({ do: 'more' });
        assert.equal(r.log.length, before);
        assert.equal(r.view().press, null);
    });

    test('a count is a number the bridge gave: loading, failed, leaking and missing hold none', async () => {
        const r = rack();
        await r.turn(true);
        assert.deepEqual(r.view().count, { status: 'loading' });
        await r.answer('/lessons/counts', EMPTY_COUNTS);
        assert.deepEqual(r.view().count, { status: 'ready', counts: EMPTY_COUNTS });
        await r.poll();
        await r.fail('/lessons/counts');
        assert.deepEqual(r.view().count, { status: 'failed', error: 'the bridge did not answer' });
        // No oldest run while some wait, and a text beside the numbers.
        for (const body of [{ ...COUNTS, oldest_waiting_at: null }, { ...COUNTS, title: 'a private title' }, {}, null]) {
            await r.poll();
            await r.answer('/lessons/counts', body);
            const { count } = r.view();
            assert.equal(count.status, 'failed', JSON.stringify(body));
            assert.doesNotMatch(JSON.stringify(count), /private/);
        }
        await r.poll();
        await r.answer('/lessons/counts', {}, 404);
        assert.deepEqual(r.view().count, { status: 'missing' });
        assert.deepEqual(r.paces(), [], 'an older bridge is not asked again by itself');
    });
});

describe('the switch', () => {
    test('off: no section, no request, and a press does nothing', async () => {
        const r = rack();
        await r.turn(false);
        await r.act({ do: 'open', tab: 'draft' });
        await r.act(send(KEEP.act!));
        await r.poll();
        assert.equal(r.owner.view(), undefined);
        assert.deepEqual(r.paths(), ['/features']);
    });

    test('the bridge says off first: everything held goes at once, and the switch is reread', async () => {
        const r = await reading();
        await r.poll();
        await r.answer('/lessons/counts', OFF, 503);
        await r.answer('/lessons', OFF, 503, { state: 'draft' });
        await r.answer('/lessons', OFF, 503, { id: DRAFT.id });
        assert.equal(r.list().status, 'failed');
        assert.deepEqual(r.list().lessons, []);
        assert.equal(r.list().detail, null);
        await r.turn(false);
        assert.equal(r.owner.view(), undefined);
        await r.turn(true);
        assert.deepEqual(r.view(), { count: { status: 'loading' }, list: null, press: null, busy: false });
    });
});

describe('an open section', () => {
    test('reads the counts and one page of its tab, asked as the exchange asks it', async () => {
        const asks: [LessonsTab, Record<string, string>, unknown][] = [
            ['waiting', { runs: 'waiting' }, WAITING],
            ['runs', { runs: 'all' }, NEWEST_RUNS],
            ['lessons', {}, { ...reply<LessonPageReply>('The newest lesson of two'), next_before: null }],
            ['paused', { state: 'paused' }, reply('The paused lessons')],
            ['kept', { state: 'kept' }, reply('One second before its date')],
            ['expired', { state: 'expired' }, reply('The expired lessons')],
        ];
        for (const [tab, query, body] of asks) {
            const r = await folded();
            const from = r.log.length;
            await r.act({ do: 'open', tab });
            assert.equal(r.list().status, 'loading');
            assert.deepEqual(r.paths(from).sort(), ['/lessons', '/lessons/counts']);
            await r.answer('/lessons/counts', COUNTS);
            const asked = await r.answer('/lessons', body);
            assert.deepEqual(asked.query, { ...query, limit: String('runs' in query ? LESSONS_PAGE_DEFAULT : LESSONS_PAGE_MAX) }, tab);
            const { runs = [], lessons = [] } = body as { runs?: LessonRun[]; lessons?: LessonRecord[] };
            assert.equal(r.list().status, 'ready', tab);
            assert.deepEqual([r.list().runs, r.list().lessons], [runs, lessons], tab);
            assert.ok(runs.length + lessons.length > 0);
            assert.deepEqual(r.paces(), [LESSONS_OPEN_POLL_MS]);
        }
    });

    test('a page of another tab is refused whole', async () => {
        const r = await folded();
        await r.act({ do: 'open', tab: 'waiting' });
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', LAST_RUN); // it was read already
        assert.equal(r.list().status, 'failed');
        assert.deepEqual(r.list().runs, []);
        await r.act({ do: 'open', tab: 'draft' });
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', page([KEPT]));
        assert.equal(r.list().status, 'failed');
        assert.deepEqual(r.list().lessons, []);
    });

    test('another tab, and a fold, drop the answer still out', async () => {
        const r = await folded();
        await r.act({ do: 'open', tab: 'waiting' });
        await r.act({ do: 'open', tab: 'draft' });
        await r.answer('/lessons/counts', EMPTY_COUNTS);
        await r.answer('/lessons', WAITING, 200, { runs: 'waiting' });
        assert.equal(r.list().status, 'loading');
        assert.deepEqual(r.view().count, { status: 'ready', counts: COUNTS });
        await r.act({ do: 'fold' });
        await r.answer('/lessons', page([DRAFT]), 200, { state: 'draft' });
        assert.equal(r.view().list, null);
        assert.doesNotMatch(JSON.stringify(r.view()), new RegExp(DRAFT.cue));
        assert.deepEqual(r.paces(), [LESSONS_FOLDED_POLL_MS]);
    });

    test('offline keeps what was read, says why and drops the count', async () => {
        const r = await opened();
        await r.poll();
        await r.fail('/lessons/counts');
        await r.fail('/lessons');
        assert.equal(r.view().count.status, 'failed');
        assert.deepEqual([r.list().status, r.list().error], ['failed', 'the bridge did not answer']);
        assert.deepEqual(r.list().lessons, [DRAFT]);
    });

    test('an attempt that ended, and a lesson seen again, repaint at the same rev; nothing new does not', async () => {
        const [run] = LAST_RUN.runs;
        const started = reply<{ run: LessonRun }>('The third attempt').run;
        assert.equal(run!.rev, started.rev);
        const r = await opened('runs', runs_page([started]));
        const reread = async (body: unknown): Promise<number> => {
            const before = r.state.changes;
            await r.poll();
            await r.answer('/lessons/counts', COUNTS);
            await r.answer('/lessons', body);
            return r.state.changes - before;
        };
        assert.equal(await reread(runs_page([started])), 0);
        assert.equal(await reread(runs_page([run!])), 1);
        await r.act({ do: 'open', tab: 'lessons' });
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', page([KEPT]));
        assert.equal(await reread(page([{ ...KEPT, again: KEPT.again + 1 }])), 1);
    });
});

describe('older rows', () => {
    test('MORE goes on from the last run, by its id, to the end', async () => {
        const r = await opened('runs', NEWEST_RUNS);
        assert.equal(r.list().more, true);
        await r.act({ do: 'more' });
        await r.act({ do: 'more' });
        assert.equal(r.waiting.length, 1, 'a second press while one is out sends nothing');
        assert.equal(r.list().more_loading, true);
        const asked = await r.answer('/lessons', NEXT_RUNS);
        assert.equal(asked.query.before_run, NEWEST_RUNS.next_before_run);
        await r.act({ do: 'more' });
        assert.equal((await r.answer('/lessons', LAST_RUN)).query.before_run, NEXT_RUNS.next_before_run);
        assert.deepEqual(r.list().runs, [...NEWEST_RUNS.runs, ...NEXT_RUNS.runs, ...LAST_RUN.runs]);
        assert.equal(r.list().more, false);
    });

    test('runs that ended in one second are neither repeated nor lost when MORE and a reread cross', async () => {
        const at = (n: number): LessonRun => run_of(n, { ended_at: 1_760_000_000 });
        const down = (from: number, to: number): LessonRun[] => Array.from({ length: from - to + 1 }, (_, i) => at(from - i));
        const r = await opened('runs', runs_page(down(50, 26), at(26).run));
        await r.act({ do: 'more' });
        await r.poll();
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', runs_page(down(25, 6), at(6).run), 200, { before_run: at(26).run });
        // Two more ended since, so the reread stops higher.
        await r.answer('/lessons', runs_page(down(52, 28), at(28).run));
        assert.deepEqual(r.list().runs, down(52, 6));
        assert.equal(r.list().more, true);
    });

    const down = (from: number, to: number): LessonRecord[] => Array.from({ length: from - to + 1 }, (_, i) => draft(from - i));
    /** 140 drafts, read to the oldest. */
    async function all_read(): Promise<Rack> {
        const r = await opened('draft', page(down(140, 41), 41));
        assert.deepEqual([r.list().status, r.list().whole], ['loading', false], 'half a list is not drawn as the list');
        assert.equal((await r.answer('/lessons', page(down(40, 1)))).query.before, '41');
        return r;
    }

    test('lessons are read to the oldest without a press, and a poll then asks for the newest page alone', async () => {
        const r = await all_read();
        assert.deepEqual([r.list().lessons, r.list().whole, r.list().more], [down(140, 1), true, false]);
        await r.poll();
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', page(down(140, 41), 41));
        assert.equal(r.waiting.length, 0);
        assert.deepEqual([r.list().lessons, r.list().whole], [down(140, 1), true]);
    });

    test('an older one that moved is found after a minute, or as soon as a count moves', async () => {
        const moved = { ...draft(7), again: 3 };
        const older = [...down(40, 8), moved, ...down(6, 1)];
        const again = (r: Rack) => r.list().lessons.find(({ seq }) => seq === 7)?.again;
        const reread = async (r: Rack, counts: LessonCounts): Promise<boolean> => {
            await r.poll();
            await r.answer('/lessons/counts', counts);
            await r.answer('/lessons', page(down(140, 41), 41));
            const all = r.waiting.length > 0;
            if (all) await r.answer('/lessons', page(older));
            return all;
        };
        const r = await all_read();
        let polls = 1;
        while (!(await reread(r, COUNTS))) polls += 1;
        assert.equal(polls, LESSONS_EVERY_POLLS);
        assert.equal(again(r), 3);
        await reread(r, { ...COUNTS, drafts: COUNTS.drafts + 1 });
        assert.equal(await reread(r, { ...COUNTS, drafts: COUNTS.drafts + 1 }), true);
    });

    test('a list that was not read to its end says so, and goes on from there', async () => {
        const r = await opened('draft', page(down(140, 41), 41));
        await r.fail('/lessons');
        assert.deepEqual([r.list().status, r.list().whole, r.list().lessons.length], ['failed', false, 100]);
        await r.poll();
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', page(down(140, 41), 41));
        assert.equal((await r.answer('/lessons', page(down(40, 1)))).query.before, '41');
        assert.deepEqual([r.list().status, r.list().whole, r.list().lessons.length], ['ready', true, 140]);
    });
});

describe('what became code', () => {
    const LINK = 'https://github.com/example/shop/pull/7';
    const claimed: LessonRecord = { ...KEPT, rev: KEPT.rev + 1, runs: 4, claim: { link: LINK, at: KEPT.updated_at }, applied: null, came_back: null };
    const applied: LessonRecord = { ...claimed, state: 'retired', rev: claimed.rev + 1, applied: { link: LINK, at: KEPT.updated_at + 9 } };
    const MARK: LessonAction = { action: 'applied', id: KEPT.id, if_rev: claimed.rev, link: LINK };

    test('MARK APPLIED goes out at the rev that was read, and the lesson leaves the kept ones', async () => {
        const r = await opened('kept', page([claimed]));
        await r.act(send(MARK));
        await r.answer('/decision-secret', SECRET);
        assert.deepEqual(JSON.parse(String(r.posts()[0]!.init?.body)), MARK);
        await r.answer('/lessons/action', { ok: true, lesson: applied });
        assert.equal(r.outcomes()[0]?.status, 'done');
        assert.deepEqual(r.list().lessons, []);
    });

    test('they are a page of their own, and one that is retired for no code is refused there', async () => {
        const r = await opened('applied', page([applied]));
        assert.deepEqual([r.list().status, r.list().lessons], ['ready', [applied]]);
        assert.equal(r.log.at(-1)?.query.state, 'applied');
        const other = await opened('applied', page([{ ...applied, applied: null }]));
        assert.deepEqual([other.list().status, other.list().lessons], ['failed', []]);
    });

    test('a bridge that knows no applied lesson lacks that tab alone', async () => {
        const r = await folded();
        await r.act({ do: 'open', tab: 'applied' });
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', { ok: false, code: 'invalid', error: 'state is not one' }, 400);
        assert.equal(r.list().status, 'missing');
        assert.equal(r.view().count.status, 'ready');
        await r.act({ do: 'open', tab: 'kept' });
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', page([KEPT]));
        assert.deepEqual([r.list().status, r.list().lessons], ['ready', [KEPT]]);
    });
});

describe('reading one lesson', () => {
    test('it opens with the row, then its source, its steps and its history', async () => {
        const r = await opened();
        await r.act({ do: 'read', id: DRAFT.id });
        assert.deepEqual([r.detail().status, r.detail().lesson, r.detail().source, r.detail().steps], ['loading', DRAFT, null, null]);
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', page([DRAFT]), 200, { state: 'draft' });
        await r.answer('/lessons', DETAIL, 200, { id: DRAFT.id });
        assert.equal(r.detail().status, 'ready');
        assert.deepEqual([r.detail().source, r.detail().history], [DETAIL.source, DETAIL.history]);
        assert.deepEqual(r.detail().steps, { assignments: [], given: 0, held_out: 0 });
    });

    test('a run\'s lesson can be read from a tab of runs, with older history on demand', async () => {
        const r = await opened('runs', LAST_RUN);
        await r.act({ do: 'read', id: WHOLE.lesson!.id });
        const cut = WHOLE.history.findIndex(({ rev }) => rev === 3) + 1;
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', LAST_RUN, 200, { runs: 'all' });
        await r.answer('/lessons', { ...WHOLE, history: WHOLE.history.slice(0, cut), next_before: 3 }, 200, { id: WHOLE.lesson!.id });
        assert.equal(r.detail().more, true);
        assert.equal(r.detail().steps?.given, WHOLE.given);
        await r.act({ do: 'more_history' });
        const asked = await r.answer('/lessons', reply('Its history before rev 3'));
        assert.deepEqual(asked.query, { id: WHOLE.lesson!.id, before: '3' });
        assert.deepEqual(r.detail().history, WHOLE.history);
        assert.equal(r.detail().more, false);
    });

    test('an unknown id is gone, another lesson\'s answer is refused, and put away it stays away', async () => {
        const r = await opened();
        const read_as = async (id: string, body: unknown): Promise<void> => {
            await r.act({ do: 'read', id });
            await r.answer('/lessons/counts', COUNTS);
            await r.answer('/lessons', page([DRAFT]), 200, { state: 'draft' });
            await r.answer('/lessons', body, 200, { id });
        };
        await read_as('L-0000ffff', reply('A lesson that is not there'));
        assert.equal(r.detail().status, 'gone');
        await read_as('L-0000eeee', DETAIL);
        assert.deepEqual([r.detail().status, r.detail().lesson], ['failed', null]);
        await r.act({ do: 'read', id: DRAFT.id });
        await r.act({ do: 'unread' });
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', page([DRAFT]), 200, { state: 'draft' });
        await r.answer('/lessons', DETAIL, 200, { id: DRAFT.id });
        assert.equal(r.list().detail, null);
    });
});

describe('a scope preview', () => {
    const OWN = step('Which past steps its own scope fits');
    const WIDER = step('A wider scope, before it is kept');
    const scope = JSON.parse(new URLSearchParams(WIDER.read).get('scope')!) as { paths: string[]; terms: string[] };

    test('asks once per press, for the lesson\'s own scope or the one typed, and outlives a poll', async () => {
        const r = await reading();
        await r.act({ do: 'preview' });
        assert.deepEqual(r.detail().preview, { status: 'loading' });
        const own = await r.answer('/lessons', OWN.reply);
        assert.equal(new URLSearchParams(own.query).toString(), OWN.read);
        assert.deepEqual(r.detail().preview, { status: 'ready', reply: OWN.reply });

        await r.act({ do: 'preview', scope });
        await r.poll();
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', page([DRAFT]), 200, { state: 'draft' });
        await r.answer('/lessons', DETAIL, 200, { id: DRAFT.id });
        const wider = await r.answer('/lessons', WIDER.reply, 200, { preview: DRAFT.id });
        assert.deepEqual(JSON.parse(wider.query.scope!), scope);
        assert.deepEqual(r.detail().preview, { scope, status: 'ready', reply: WIDER.reply });
        assert.equal(r.log.filter((one) => one.query.preview !== undefined).length, 2);
    });

    test('an answer to the scope typed before is dropped; a refusal is said', async () => {
        const r = await reading();
        await r.act({ do: 'preview' });
        await r.act({ do: 'preview', scope });
        await r.answer('/lessons', OWN.reply, 200, { preview: DRAFT.id });
        assert.deepEqual(r.detail().preview, { scope, status: 'loading' });
        await r.answer('/lessons', reply('A preview of no lesson'), 422, { preview: DRAFT.id });
        assert.deepEqual(r.detail().preview, { scope, status: 'failed', error: 'no such lesson' });
        await r.act({ do: 'preview' });
        await r.act({ do: 'fold' });
        await r.answer('/lessons', OWN.reply, 200, { preview: DRAFT.id });
        assert.equal(r.view().list, null);
    });
});

describe('a press', () => {
    test('KEEP goes out once with the secret, moves the row, and rereads', async () => {
        const r = await reading();
        await r.act(send(KEEP.act!));
        await r.act(send(KEEP.act!));
        assert.equal(r.view().busy, true);
        await r.answer('/decision-secret', SECRET);
        assert.equal(r.posts().length, 1);
        assert.deepEqual(JSON.parse(String(r.posts()[0]!.init?.body)), KEEP.act);
        assert.equal(new Headers(r.posts()[0]!.init?.headers).get('X-VC-Decision-Secret'), SECRET.secret);
        await r.act({ do: 'clear' });
        assert.equal(r.outcomes()[0]?.status, 'sending', 'one that is out is not put away');
        await r.answer('/lessons/action', KEEP.reply);
        assert.deepEqual(r.outcomes(), [{ sent: KEEP.act, status: 'done', current: { kind: 'lesson', lesson: KEPT }, replayed: false }]);
        assert.deepEqual(r.list().lessons, [], 'kept, it is no draft any more');
        assert.deepEqual(r.detail().lesson, KEPT);
        assert.equal(r.view().busy, false);
        assert.deepEqual(r.waiting.map((one) => one.path).sort(), ['/lessons', '/lessons', '/lessons/counts']);
        await r.act({ do: 'clear' });
        assert.equal(r.view().press, null);
    });

    test('every action of the operator in the exchange comes out as the bridge answered it', async () => {
        const acts = steps.filter((one) => one.act !== undefined && one.status !== 403 && one.off !== true);
        const seen = new Set<string>();
        for (const { act, status, reply: body, note } of acts) {
            const r = await opened('lessons', page([]));
            await r.act(send(act!));
            await r.answer('/decision-secret', SECRET);
            await r.answer('/lessons/action', body, status);
            const [outcome] = r.outcomes();
            const expected = status === 200 ? 'done' : status === 409 ? 'conflict' : 'refused';
            assert.equal(outcome?.status, expected, note);
            seen.add(expected);
            if (outcome?.status === 'refused') assert.equal(outcome.code, (body as { code: string }).code, note);
        }
        assert.deepEqual([...seen].sort(), ['conflict', 'done', 'refused']);
    });

    test('a stale rev shows the lesson as it stands, keeps what was typed, and is not sent again', async () => {
        const r = await reading();
        const typed: LessonAction = { action: 'keep', id: DRAFT.id, if_rev: 1, cue: 'a step moves a column', scope: { paths: ['store/**'], terms: [] } };
        await r.act(send(typed));
        await r.answer('/decision-secret', SECRET);
        await r.answer('/lessons/action', STALE_DROP.reply, 409);
        const [outcome] = r.outcomes();
        assert.equal(outcome?.status, 'conflict');
        assert.deepEqual(outcome?.sent, typed);
        assert.deepEqual(outcome?.status === 'conflict' && outcome.current, { kind: 'lesson', lesson: KEPT });
        assert.deepEqual(r.detail().lesson, KEPT);
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', page([]), 200, { state: 'draft' });
        await r.answer('/lessons', { ...DETAIL, lesson: KEPT }, 200, { id: DRAFT.id });
        assert.deepEqual(r.outcomes()[0]?.sent, typed, 'the reread leaves it');
        assert.equal(r.posts().length, 1);
    });

    test('a stale REFLECT brings back the run, and one that was running already says so', async () => {
        const r = await opened('waiting', WAITING);
        await r.act(send(STALE_REFLECT.act!));
        await r.answer('/decision-secret', SECRET);
        await r.answer('/lessons/action', STALE_REFLECT.reply, 409);
        const { run } = STALE_REFLECT.reply as { run: LessonRun };
        assert.deepEqual(r.list().runs, [run], 'its attempt failed, so it still waits');
        await r.act(send(REFLECT.act!));
        await r.answer('/lessons/action', reply('A second press at the same rev'));
        const [outcome] = r.outcomes();
        assert.equal(outcome?.status === 'done' && outcome.replayed, true);
        assert.deepEqual(r.list().runs.map(({ reflection }) => reflection?.state), ['running'], 'it stays, and says so');
    });

    test('no answer, a broken one and one about something else are unknown, never a success', async () => {
        const other = { ok: true, lesson: { ...KEPT, id: 'L-0000eeee' } };
        for (const answer of [null, [{}, 200], [other, 200], [REFLECT.reply, 200], [{ error: 'crashed' }, 500]] as const) {
            const r = await opened();
            await r.act(send(KEEP.act!));
            await r.answer('/decision-secret', SECRET);
            if (answer === null) await r.fail('/lessons/action');
            else await r.answer('/lessons/action', answer[0], answer[1]);
            const [outcome] = r.outcomes();
            assert.equal(outcome?.status, 'unknown', JSON.stringify(answer));
            assert.deepEqual(outcome?.sent, KEEP.act);
            assert.deepEqual(r.list().lessons, [DRAFT]);
            assert.equal(r.posts().length, 1);
        }
    });

    test('a renewed lesson leaves the expired ones at once', async () => {
        const expired = reply<LessonPageReply>('The expired lessons');
        const renew = step('RENEW gives it 60 days');
        const r = await opened('expired', expired);
        await r.act(send(renew.act!));
        await r.answer('/decision-secret', SECRET);
        await r.answer('/lessons/action', renew.reply);
        assert.deepEqual(r.list().lessons, []);
    });

    test('folded while it is out: still one at a time, and no text of its outcome is kept', async () => {
        const r = await opened();
        await r.act(send(KEEP.act!));
        await r.answer('/decision-secret', SECRET);
        await r.act({ do: 'fold' });
        assert.deepEqual([r.view().press, r.view().busy], [null, true]);
        await r.act({ do: 'open', tab: 'draft' });
        await r.act(send(KEEP.act!));
        await r.answer('/lessons/action', KEEP.reply);
        assert.equal(r.posts().length, 1);
        assert.deepEqual([r.view().press, r.view().busy], [null, false]);
    });

    test('without a secret, or switched off meanwhile, it is never sent', async () => {
        const r = await opened();
        await r.act(send(KEEP.act!));
        await r.fail('/decision-secret');
        assert.equal(r.outcomes()[0]?.status, 'refused');
        await r.act(send(KEEP.act!));
        await r.turn(false);
        await r.answer('/decision-secret', SECRET);
        assert.equal(r.posts().length, 0);
    });
});

describe('REFLECT ALL', () => {
    const three = [run_of(3), run_of(2), run_of(1)];
    const all: LessonsCommand = { do: 'reflect_all', runs: three.map(({ run, rev }) => ({ run, if_rev: rev })) };
    const { reflection } = (REFLECT.reply as { run: LessonRun }).run;
    const started = (run: LessonRun) => ({ ok: true, replayed: false, run: { ...run, rev: 1, reflection: { ...reflection!, run: run.run } } });
    const sent = (r: Rack): string[] => r.posts().map((one) => (JSON.parse(String(one.init?.body)) as { run: string }).run);

    async function pressed(): Promise<Rack> {
        const r = await opened('waiting', runs_page(three));
        await r.act(all);
        await r.answer('/decision-secret', SECRET);
        return r;
    }

    test('sends one after another, and an answer about one run does not stop the rest', async () => {
        const r = await pressed();
        assert.deepEqual(sent(r), [three[0]!.run]);
        await r.answer('/lessons/action', started(three[0]!));
        assert.deepEqual(r.outcomes().map(({ status }) => status), ['done', 'sending']);
        assert.equal(r.view().press?.total, 3);
        await r.answer('/lessons/action', reply('A press on the run from before the switch'), 422);
        await r.answer('/lessons/action', started(three[2]!));
        assert.deepEqual(sent(r), three.map(({ run }) => run));
        assert.deepEqual(r.outcomes().map(({ status }) => status), ['done', 'refused', 'done']);
        assert.deepEqual(r.list().runs, [started(three[0]!).run, three[1], started(three[2]!).run]);
        assert.equal(r.view().busy, false);
    });

    test('stops at an answer that says the next fares no better, and the rest still wait', async () => {
        for (const [body, status] of [[null, 0], [{ ok: false, code: 'full', error: 'full' }, 507], [OFF, 503]] as const) {
            const r = await pressed();
            if (body === null) await r.fail('/lessons/action');
            else await r.answer('/lessons/action', body, status);
            await settle();
            assert.equal(r.posts().length, 1);
            assert.deepEqual([r.outcomes().length, r.view().press?.total, r.view().busy], [1, 3, false]);
            assert.deepEqual(r.list().runs, three);
        }
    });

    test('a page asked before the last answer cannot make a started run wait again', async () => {
        const r = await pressed();
        await r.poll();
        await r.answer('/lessons/action', started(three[0]!));
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', runs_page(three));
        assert.deepEqual(r.list().runs, [started(three[0]!).run, ...three.slice(1)]);
    });
});

test('a press is one of the commands, as JSON, and nothing else', () => {
    const commands: LessonsCommand[] = [
        { do: 'open', tab: 'waiting' },
        { do: 'fold' },
        { do: 'more' },
        { do: 'read', id: DRAFT.id },
        { do: 'preview', scope: { paths: ['store/**'], terms: [] } },
        send(KEEP.act!),
        { do: 'reflect_all', runs: [{ run: WAITING_RUN.run, if_rev: 0 }] },
    ];
    for (const command of commands) assert.deepEqual(parse_lessons_command(JSON.stringify(command)), command);
    const refused = [
        { do: 'open' },
        { do: 'open', tab: 'everything' },
        { do: 'read', id: '../memory' },
        { do: 'preview', scope: { paths: ['/etc/**'], terms: [] } },
        { do: 'send', action: { ...KEEP.act, author: 'operator' } },
        { do: 'reflect_all', runs: [] },
    ];
    for (const value of [undefined, '{', { do: 'fold' }, ...refused.map((one) => JSON.stringify(one))]) assert.equal(parse_lessons_command(value), null, JSON.stringify(value));
});
