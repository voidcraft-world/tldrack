/**
 * The rack's LESSONS client (`lessons-client.ts`): what a folded section may ask, what an open one reads, the answers it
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
    type LessonsRuns,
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
const NO_RUNS = runs_page([]);
/** What tells the two lists apart: a page of a hundred lessons, and the runs that wait. */
const OF_LESSONS = { limit: String(LESSONS_PAGE_MAX) };
const OF_WAITING = { runs: 'waiting' };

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
        runs: (): LessonsRuns => {
            const runs = r.owner.view()?.list?.runs;
            assert.ok(runs, 'all runs were asked for');
            return runs;
        },
        /** One poll of the open section, every read of it answered. */
        reread: async (lessons: LessonPageReply, waits: LessonRunsReply = NO_RUNS, counts: LessonCounts = COUNTS): Promise<void> => {
            await r.answer('/lessons/counts', counts);
            await r.answer('/lessons', lessons, 200, OF_LESSONS);
            await r.answer('/lessons', waits, 200, OF_WAITING);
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

/** Open, every read answered. */
async function opened(lessons: LessonPageReply = page([DRAFT]), waits: LessonRunsReply = NO_RUNS): Promise<Rack> {
    const r = await folded();
    await r.act({ do: 'open' });
    await r.reread(lessons, waits);
    return r;
}

/** Open, with a page of all runs answered too. */
async function all_runs(first: LessonRunsReply): Promise<Rack> {
    const r = await opened();
    await r.act({ do: 'runs' });
    await r.answer('/lessons', first, 200, { runs: 'all' });
    return r;
}

/** Reading the draft, every read answered. */
async function reading(): Promise<Rack> {
    const r = await opened();
    await r.act({ do: 'read', id: DRAFT.id });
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
        await r.act({ do: 'runs' });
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
        await r.act({ do: 'open' });
        await r.act(send(KEEP.act!));
        await r.poll();
        assert.equal(r.owner.view(), undefined);
        assert.deepEqual(r.paths(), ['/features']);
    });

    test('the bridge says off first: everything held goes at once, and the switch is reread', async () => {
        const r = await reading();
        await r.poll();
        await r.answer('/lessons/counts', OFF, 503);
        await r.answer('/lessons', OFF, 503, OF_LESSONS);
        await r.answer('/lessons', OFF, 503, OF_WAITING);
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
    test('reads the counts, every lesson whatever became of it, and the runs that wait', async () => {
        const r = await folded();
        const from = r.log.length;
        await r.act({ do: 'open' });
        assert.deepEqual(r.log.slice(from).map(({ path, query }) => [path, query]), [
            ['/lessons/counts', {}],
            ['/lessons', OF_LESSONS],
            ['/lessons', { ...OF_WAITING, ...OF_LESSONS }],
        ]);
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', page([KEPT]), 200, OF_LESSONS);
        assert.deepEqual([r.list().status, r.list().whole], ['loading', false], 'one of the two is not all that waits');
        await r.answer('/lessons', WAITING, 200, OF_WAITING);
        assert.deepEqual([r.list().status, r.list().whole], ['ready', true]);
        assert.deepEqual([r.list().lessons, r.list().waiting, r.list().runs], [[KEPT], WAITING.runs, null]);
        assert.deepEqual(r.paces(), [LESSONS_OPEN_POLL_MS]);
        await r.act({ do: 'open' });
        assert.equal(r.waiting.length, 0, 'it is open already');
    });

    test('a page of runs that wait with one that was read is refused whole, and what was read before stays', async () => {
        const r = await opened(page([DRAFT]), WAITING);
        await r.poll();
        await r.reread(page([DRAFT]), LAST_RUN);
        assert.deepEqual([r.list().status, r.list().error], ['failed', 'the bridge answered another question']);
        assert.deepEqual([r.list().waiting, r.list().lessons], [WAITING.runs, [DRAFT]]);
    });

    test('a fold drops the answers still out', async () => {
        const r = await folded();
        await r.act({ do: 'open' });
        await r.act({ do: 'fold' });
        await r.answer('/lessons/counts', EMPTY_COUNTS);
        await r.answer('/lessons', page([DRAFT]), 200, OF_LESSONS);
        await r.answer('/lessons', WAITING, 200, OF_WAITING);
        assert.deepEqual([r.view().list, r.view().count], [null, { status: 'ready', counts: COUNTS }]);
        assert.doesNotMatch(JSON.stringify(r.view()), new RegExp(DRAFT.cue));
        assert.deepEqual(r.paces(), [LESSONS_FOLDED_POLL_MS]);
    });

    test('offline keeps what was read, says why and drops the count', async () => {
        const r = await opened();
        await r.poll();
        await r.fail('/lessons/counts');
        await r.fail('/lessons');
        await r.fail('/lessons');
        assert.equal(r.view().count.status, 'failed');
        assert.deepEqual([r.list().status, r.list().error], ['failed', 'the bridge did not answer']);
        assert.deepEqual([r.list().lessons, r.list().whole], [[DRAFT], true]);
    });

    test('an older bridge without the routes is missing, and opening it again asks again', async () => {
        const r = await folded();
        await r.act({ do: 'open' });
        await r.answer('/lessons/counts', {}, 404);
        await r.answer('/lessons', {}, 404, OF_LESSONS);
        await r.answer('/lessons', {}, 404, OF_WAITING);
        assert.deepEqual([r.list().status, r.view().count], ['missing', { status: 'missing' }]);
        await r.act({ do: 'open' });
        await r.reread(page([DRAFT]));
        assert.equal(r.list().status, 'ready');
    });

    test('an attempt that ended, and a lesson seen again, repaint at the same rev; nothing new does not', async () => {
        const [run] = LAST_RUN.runs;
        const started = reply<{ run: LessonRun }>('The third attempt').run;
        assert.equal(run!.rev, started.rev);
        const r = await opened(page([KEPT]), runs_page([started]));
        const changed = async (lessons: LessonPageReply, runs: LessonRunsReply): Promise<number> => {
            const before = r.state.changes;
            await r.poll();
            await r.reread(lessons, runs);
            return r.state.changes - before;
        };
        assert.equal(await changed(page([KEPT]), runs_page([started])), 0);
        assert.equal(await changed(page([KEPT]), NO_RUNS), 1);
        assert.equal(await changed(page([{ ...KEPT, again: KEPT.again + 1 }]), NO_RUNS), 1);
    });
});

describe('older rows', () => {
    test('all runs are asked for once, then by a poll, and MORE goes on from the last one to the end', async () => {
        const r = await opened();
        await r.act({ do: 'runs' });
        await r.act({ do: 'runs' });
        assert.deepEqual([r.waiting.length, r.runs().status], [1, 'loading']);
        const first = await r.answer('/lessons', NEWEST_RUNS);
        assert.deepEqual(first.query, { runs: 'all', limit: String(LESSONS_PAGE_DEFAULT) });
        assert.deepEqual([r.runs().status, r.runs().more], ['ready', true]);
        await r.act({ do: 'more' });
        await r.act({ do: 'more' });
        assert.equal(r.waiting.length, 1, 'a second press while one is out sends nothing');
        assert.equal(r.runs().more_loading, true);
        const asked = await r.answer('/lessons', NEXT_RUNS);
        assert.equal(asked.query.before_run, NEWEST_RUNS.next_before_run);
        await r.act({ do: 'more' });
        assert.equal((await r.answer('/lessons', LAST_RUN)).query.before_run, NEXT_RUNS.next_before_run);
        assert.deepEqual(r.runs().runs, [...NEWEST_RUNS.runs, ...NEXT_RUNS.runs, ...LAST_RUN.runs]);
        assert.equal(r.runs().more, false);
    });

    test('all runs that could not be read say so, and nothing else does', async () => {
        const r = await opened();
        await r.act({ do: 'runs' });
        await r.fail('/lessons');
        assert.deepEqual([r.runs().status, r.runs().error, r.list().status], ['failed', 'the bridge did not answer', 'ready']);
    });

    test('runs that ended in one second are neither repeated nor lost when MORE and a reread cross', async () => {
        const at = (n: number): LessonRun => run_of(n, { ended_at: 1_760_000_000 });
        const down = (from: number, to: number): LessonRun[] => Array.from({ length: from - to + 1 }, (_, i) => at(from - i));
        const r = await all_runs(runs_page(down(50, 26), at(26).run));
        await r.act({ do: 'more' });
        await r.poll();
        await r.reread(page([DRAFT]));
        await r.answer('/lessons', runs_page(down(25, 6), at(6).run), 200, { before_run: at(26).run });
        // Two more ended since, so the reread stops higher.
        await r.answer('/lessons', runs_page(down(52, 28), at(28).run), 200, { runs: 'all' });
        assert.deepEqual(r.runs().runs, down(52, 6));
        assert.equal(r.runs().more, true);
    });

    test('runs that wait are read to the oldest too', async () => {
        const down = (from: number, to: number): LessonRun[] => Array.from({ length: from - to + 1 }, (_, i) => run_of(from - i));
        const r = await opened(page([]), runs_page(down(120, 21), run_of(21).run));
        assert.deepEqual([r.list().status, r.list().whole], ['loading', false]);
        const asked = await r.answer('/lessons', runs_page(down(20, 1)));
        assert.equal(asked.query.before_run, run_of(21).run);
        assert.deepEqual([r.list().waiting, r.list().whole], [down(120, 1), true]);
    });

    const down = (from: number, to: number): LessonRecord[] => Array.from({ length: from - to + 1 }, (_, i) => draft(from - i));
    /** 140 drafts, read to the oldest. */
    async function all_read(): Promise<Rack> {
        const r = await opened(page(down(140, 41), 41));
        assert.deepEqual([r.list().status, r.list().whole], ['loading', false], 'half a list is not drawn as the list');
        assert.equal((await r.answer('/lessons', page(down(40, 1)))).query.before, '41');
        return r;
    }

    test('lessons are read to the oldest without a press, and a poll then asks for the newest page alone', async () => {
        const r = await all_read();
        assert.deepEqual([r.list().lessons, r.list().whole], [down(140, 1), true]);
        await r.poll();
        await r.reread(page(down(140, 41), 41));
        assert.equal(r.waiting.length, 0);
        assert.deepEqual([r.list().lessons, r.list().whole], [down(140, 1), true]);
    });

    test('an older one that moved is found after a minute, or as soon as a count moves', async () => {
        const moved = { ...draft(7), again: 3 };
        const older = [...down(40, 8), moved, ...down(6, 1)];
        const again = (r: Rack) => r.list().lessons.find(({ seq }) => seq === 7)?.again;
        const reread = async (r: Rack, counts: LessonCounts): Promise<boolean> => {
            await r.poll();
            await r.reread(page(down(140, 41), 41), NO_RUNS, counts);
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
        const r = await opened(page(down(140, 41), 41));
        await r.fail('/lessons');
        assert.deepEqual([r.list().status, r.list().whole, r.list().lessons.length], ['failed', false, 100]);
        await r.poll();
        await r.reread(page(down(140, 41), 41));
        assert.equal((await r.answer('/lessons', page(down(40, 1)))).query.before, '41');
        assert.deepEqual([r.list().status, r.list().whole, r.list().lessons.length], ['ready', true, 140]);
    });
});

test('MARK FIXED goes out at the rev that was read, as the wire has it, and the lesson stays with its link', async () => {
    const link = 'https://github.com/example/shop/pull/7';
    const claimed: LessonRecord = { ...KEPT, rev: KEPT.rev + 1, runs: 4, claim: { link, at: KEPT.updated_at }, applied: null, came_back: null };
    const fixed: LessonRecord = { ...claimed, state: 'retired', rev: claimed.rev + 1, applied: { link, at: KEPT.updated_at + 9 } };
    const mark: LessonAction = { action: 'applied', id: KEPT.id, if_rev: claimed.rev, link };
    const r = await opened(page([claimed]));
    await r.act(send(mark));
    await r.answer('/decision-secret', SECRET);
    assert.deepEqual(JSON.parse(String(r.posts()[0]!.init?.body)), mark);
    await r.answer('/lessons/action', { ok: true, lesson: fixed });
    assert.equal(r.outcomes()[0]?.status, 'done');
    assert.deepEqual(r.list().lessons, [fixed]);
});

describe('reading one lesson', () => {
    test('it opens with the row, then its source, its steps and its history', async () => {
        const r = await opened();
        await r.act({ do: 'read', id: DRAFT.id });
        assert.deepEqual([r.detail().status, r.detail().lesson, r.detail().source, r.detail().steps], ['loading', DRAFT, null, null]);
        assert.equal(r.waiting.length, 1, 'the lists are not read again for it');
        await r.answer('/lessons', DETAIL, 200, { id: DRAFT.id });
        assert.equal(r.detail().status, 'ready');
        assert.deepEqual([r.detail().source, r.detail().history], [DETAIL.source, DETAIL.history]);
        assert.deepEqual(r.detail().steps, { assignments: [], given: 0, held_out: 0 });
    });

    test('one that is not in the list can be read, with older history on demand', async () => {
        const r = await opened(page([]));
        await r.act({ do: 'read', id: WHOLE.lesson!.id });
        assert.equal(r.detail().lesson, null);
        const cut = WHOLE.history.findIndex(({ rev }) => rev === 3) + 1;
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
            await r.answer('/lessons', body, 200, { id });
        };
        await read_as('L-0000ffff', reply('A lesson that is not there'));
        assert.equal(r.detail().status, 'gone');
        await read_as('L-0000eeee', DETAIL);
        assert.deepEqual([r.detail().status, r.detail().lesson], ['failed', null]);
        await r.act({ do: 'read', id: DRAFT.id });
        await r.act({ do: 'unread' });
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
        await r.reread(page([DRAFT]));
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
        assert.deepEqual(r.list().lessons, [KEPT]);
        assert.deepEqual(r.detail().lesson, KEPT);
        assert.equal(r.view().busy, false);
        assert.deepEqual(r.waiting.map((one) => one.path).sort(), ['/lessons', '/lessons', '/lessons', '/lessons/counts']);
        await r.act({ do: 'clear' });
        assert.equal(r.view().press, null);
    });

    test('every action of the operator in the exchange comes out as the bridge answered it', async () => {
        const acts = steps.filter((one) => one.act !== undefined && one.status !== 403 && one.off !== true);
        const seen = new Set<string>();
        for (const { act, status, reply: body, note } of acts) {
            const r = await opened(page([]));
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
        await r.reread(page([KEPT]));
        await r.answer('/lessons', { ...DETAIL, lesson: KEPT }, 200, { id: DRAFT.id });
        assert.deepEqual(r.outcomes()[0]?.sent, typed, 'the reread leaves it');
        assert.equal(r.posts().length, 1);
    });

    test('a stale REFLECT brings back the run, and one that was running already says so', async () => {
        const r = await opened(page([]), WAITING);
        await r.act(send(STALE_REFLECT.act!));
        await r.answer('/decision-secret', SECRET);
        await r.answer('/lessons/action', STALE_REFLECT.reply, 409);
        const { run } = STALE_REFLECT.reply as { run: LessonRun };
        assert.deepEqual(r.list().waiting, [run], 'its attempt failed, so it still waits');
        await r.act(send(REFLECT.act!));
        await r.answer('/lessons/action', reply('A second press at the same rev'));
        const [outcome] = r.outcomes();
        assert.equal(outcome?.status === 'done' && outcome.replayed, true);
        assert.deepEqual(r.list().waiting.map(({ reflection }) => reflection?.state), ['running'], 'it stays, and says so');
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

    test('a renewed lesson is kept again at once', async () => {
        const expired = reply<LessonPageReply>('The expired lessons');
        const renew = step('RENEW gives it 60 days');
        const r = await opened(expired);
        await r.act(send(renew.act!));
        await r.answer('/decision-secret', SECRET);
        await r.answer('/lessons/action', renew.reply);
        assert.deepEqual(r.list().lessons.map(({ state }) => state), ['kept']);
    });

    test('folded while it is out: still one at a time, and no text of its outcome is kept', async () => {
        const r = await opened();
        await r.act(send(KEEP.act!));
        await r.answer('/decision-secret', SECRET);
        await r.act({ do: 'fold' });
        assert.deepEqual([r.view().press, r.view().busy], [null, true]);
        await r.act({ do: 'open' });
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
        const r = await opened(page([]), runs_page(three));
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
        assert.deepEqual(r.list().waiting, [started(three[0]!).run, three[1], started(three[2]!).run]);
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
            assert.deepEqual(r.list().waiting, three);
        }
    });

    test('a page asked before the last answer cannot make a started run wait again', async () => {
        const r = await pressed();
        await r.poll();
        await r.answer('/lessons/action', started(three[0]!));
        await r.reread(page([]), runs_page(three));
        assert.deepEqual(r.list().waiting, [started(three[0]!).run, ...three.slice(1)]);
    });
});

test('a press is one of the commands, as JSON, and nothing else', () => {
    const commands: LessonsCommand[] = [
        { do: 'open' },
        { do: 'runs' },
        { do: 'fold' },
        { do: 'more' },
        { do: 'read', id: DRAFT.id },
        { do: 'preview', scope: { paths: ['store/**'], terms: [] } },
        send(KEEP.act!),
        { do: 'reflect_all', runs: [{ run: WAITING_RUN.run, if_rev: 0 }] },
    ];
    for (const command of commands) assert.deepEqual(parse_lessons_command(JSON.stringify(command)), command);
    const refused = [
        { do: 'open', tab: 'draft' },
        { do: 'read', id: '../memory' },
        { do: 'preview', scope: { paths: ['/etc/**'], terms: [] } },
        { do: 'send', action: { ...KEEP.act, author: 'operator' } },
        { do: 'reflect_all', runs: [] },
    ];
    for (const value of [undefined, '{', { do: 'fold' }, ...refused.map((one) => JSON.stringify(one))]) assert.equal(parse_lessons_command(value), null, JSON.stringify(value));
});
