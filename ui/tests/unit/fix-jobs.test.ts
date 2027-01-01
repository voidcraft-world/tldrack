/**
 * The fix jobs of the findings page: what is read and when, what a lost answer is worth, and which problems a press starts
 * (`fix-jobs.ts`, `fix-rows.ts`, `problem-fixes.ts`). A lesson as a subject: `lesson-fixes.test.ts`. The bridge is `tests/fixes-bridge.ts`, and every text is invented.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import type { FindingPageReply, FindingRecord } from '@tldrack/schemas/findings.ts';
import { FIX_HELD, FIX_SUBJECTS_MAX, type FixJob, type FixStart } from '@tldrack/schemas/fixes.ts';

import { CLOSE_AT_ONCE, FIX_EVERY_POLLS, create_fix_jobs, new_press, send_starts, sent_text as sent_text_of, type FixJobs, type SentStarts } from '../../src/findings-page/fix-jobs.ts';
import {
    finished_jobs, is_out_of_reach, job_text, jobs_of, merge_press, needs_operator, open_pulls, pick_start, read_picks, repository_name, row_can_stop, short_text as short_text_of, start_presses, start_rows, start_text,
    subject_fixes, waits_for_pull, type StartPicks, type StartRow, type SubjectFix,
} from '../../src/findings-page/fix-rows.ts';
import { LESSON_WORDS, PROBLEM_WORDS } from '../../src/findings-page/fix-words.ts';
import { problem_subjects } from '../../src/findings-page/problem-fixes.ts';
import { problems_in, type Problem } from '../../src/findings-page/problems-view.ts';
import { SHOP, TIDES, at_work, finish_of, fixes_bridge, make_job, over, type FixesBridge } from '../fixes-bridge.ts';

const { steps } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/findings-exchange.json', import.meta.url), 'utf8')) as {
    steps: { read?: string; reply: unknown }[];
};
const [BASE] = (steps.find(({ read }) => read === 'limit=2')!.reply as FindingPageReply).findings as [FindingRecord];

const id_of = (seq: number): string => `f-${seq.toString(16).padStart(12, '0')}`;
const pull = (number: number): string => `https://github.com/example/shop/pull/${number}`;
const claim = (number: number, at: number) => ({ ref: pull(number), at, by: 'agent' as const });
/** When `over` says that a job was settled. */
const SETTLED = 1_797_003_200;
function finding(seq: number, more: Partial<FindingRecord> = {}): FindingRecord {
    return {
        ...BASE, id: id_of(seq), seq, rev: 1, state: 'open', repeats: 0, same_as: null, fix: null, decided_at: null,
        created_at: seq, updated_at: seq, seen_at: seq, description: `Bug ${seq}`, ...more,
    };
}
const problem_fixes = (problems: readonly Problem[], jobs: readonly FixJob[]) => subject_fixes(problem_subjects(problems), jobs);
const short_text = (job: FixJob): string => short_text_of(job, PROBLEM_WORDS);
const sent_text = (sent: SentStarts, line_of: (id: string) => string): string => sent_text_of(sent, line_of, PROBLEM_WORDS);
const listed = (...store: FindingRecord[]): Problem[] => problems_in([...store].sort((a, b) => b.seq - a.seq));
const many = (count: number): Problem[] => listed(...Array.from({ length: count }, (_, i) => finding(i + 1)));

// ── where a problem's fix stands ─────────────────────────────────────────────

describe('where the fix of a problem stands', () => {
    /** Its one row, with these jobs about it. */
    const of = (more: Partial<FindingRecord>, ...jobs: Partial<FixJob>[]): SubjectFix =>
        problem_fixes(listed(finding(1, more)), jobs.map((job, i) => make_job(i + 1, id_of(1), job)).reverse()).get(id_of(1))!;
    const said = ({ word, can_fix, jobs }: SubjectFix) => [word, can_fix, jobs.length];

    test('four words, and FIX only for what is to do', () => {
        assert.deepEqual(said(of({})), ['To do', true, 0]);
        assert.deepEqual(said(of({}, {})), ['Working', false, 1]);
        assert.deepEqual(said(of({}, at_work(1))), ['Working', false, 1]);
        assert.deepEqual(said(of({ fix: claim(1, SETTLED) }, over(1, { state: 'ready', pr: pull(1) }))), ['Ready for you', false, 1]);
        assert.deepEqual(said(of({ fix: claim(1, 5) })), ['Ready for you', false, 0]);
        assert.deepEqual(said(of({ state: 'resolved', decided_at: 9 })), ['Done', false, 0]);
        assert.deepEqual(said(of({ state: 'deferred', decided_at: 9 })), ['Deferred', false, 0]);
        assert.deepEqual(said(of({ state: 'dismissed', decided_at: 9 })), ['Dismissed', false, 0]);
        assert.deepEqual(said(of({ state: 'resolved', decided_at: 9, seen_at: 10, fix: claim(1, 5) })), ['To do · came back', true, 0]);
    });

    test('a ready job holds its problem before its claim was read, and not once the problem was reopened', () => {
        const ready = over(1, { state: 'ready', pr: pull(1) });
        assert.deepEqual(said(of({}, ready)), ['Ready for you', false, 1]);
        assert.deepEqual(said(of({ fix: claim(9, 5), decided_at: 6 }, ready)), ['Ready for you', false, 1]);
        assert.deepEqual(said(of({ fix: claim(1, SETTLED), decided_at: SETTLED + 1 }, ready)), ['To do', true, 0]);
    });

    test('FIX comes back when the pull request is set aside, until the same one is claimed again', () => {
        const aside = over(1, { state: 'stopped', pr: pull(1) });
        assert.deepEqual(said(of({ fix: claim(1, SETTLED) }, aside)), ['To do', true, 0]);
        assert.deepEqual([of({ fix: claim(1, SETTLED) }, aside).is_aside, of({ fix: claim(1, SETTLED) }, aside, {}).is_aside], [true, false]);
        assert.deepEqual(said(of({ fix: claim(1, SETTLED + 1) }, aside)), ['Ready for you', false, 0]);
        assert.deepEqual(said(of({ fix: claim(2, SETTLED) }, aside)), ['Ready for you', false, 0]);
    });

    test('a job that ended short says why, until another has the problem', () => {
        const cannot = over(1, { state: 'cannot', reason: 'The file is not here' });
        const fix = of({}, cannot);
        assert.deepEqual([short_text(fix.short!), fix.can_fix], ['The agent could not fix it: The file is not here', true]);
        assert.equal(short_text(of({}, over(1, { state: 'ended' })).short!), 'Its session ended without a pull request.');
        assert.equal(of({}, cannot, {}).short, null);
        assert.equal(of({ fix: claim(1, 5) }, cannot).short, null);
        assert.equal(of({}, over(1, { state: 'stopped' })).short, null);
    });

    test('a job goes with its finding into a group, and one that works is not hidden by a newer one that ended', () => {
        const problems = listed(finding(1), finding(2, { same_as: id_of(1) }));
        const jobs = [make_job(2, id_of(1), over(2, { state: 'ended' })), make_job(1, id_of(2), at_work(1)), make_job(9, id_of(77))];
        const fix = problem_fixes(problems, jobs).get(id_of(1))!;
        assert.deepEqual([fix.word, fix.jobs.map(({ seq }) => seq), fix.short], ['Working', [1], null]);
    });

    test('each ready job of a group holds it, unlike those of a lesson', () => {
        const problems = listed(finding(1, { fix: claim(2, SETTLED) }), finding(2, { same_as: id_of(1) }));
        const jobs = [make_job(2, id_of(1), over(2, { state: 'ready', pr: pull(2) })), make_job(1, id_of(2), over(1, { state: 'ready', pr: pull(1) }))];
        assert.deepEqual(problem_fixes(problems, jobs).get(id_of(1))!.jobs.map(({ seq }) => seq), [2, 1]);
    });

    test('a job that is still at work on a resolved problem can be stopped', () => {
        assert.deepEqual(said(of({ state: 'resolved', decided_at: 9 }, at_work(1))), ['Done', false, 1]);
    });

    test('what a job waits for is said, and an idle session is not called done', () => {
        assert.equal(job_text(make_job(1, id_of(1))), 'queued');
        assert.equal(new Set(FIX_HELD.map((held) => job_text(make_job(1, id_of(1), { held })))).size, FIX_HELD.length);
        assert.equal(job_text(make_job(1, id_of(1), { ...at_work(1), state: 'starting' })), 'starting');
        assert.deepEqual((['busy', 'idle', 'asks'] as const).map((now) => job_text(make_job(1, id_of(1), at_work(1, now)))), ['', 'idle, and has not said that it is done', 'waits for an answer from you']);
        assert.equal(job_text(make_job(1, id_of(1), over(1, { state: 'ready', pr: pull(1) }))), '');
    });

    test('a job has only the presses that can still do something', () => {
        const ready = (more: Partial<FixJob> = {}) => make_job(1, id_of(1), over(1, { state: 'ready', pr: pull(1), ...more }));
        const said = (job: FixJob, word?: string) => [merge_press(job, word), row_can_stop(job, word)];
        assert.deepEqual(said(make_job(1, id_of(1), at_work(1))), [null, true]); // a bridge that finishes nothing by itself
        assert.deepEqual(said(ready({ finish: null })), ['ask', false]);
        assert.deepEqual(said(ready({ finish: null }), 'landed'), [null, false]);
        assert.deepEqual(said(ready({ finish: null }), 'pull request closed'), [null, true]);
        assert.deepEqual(said(ready({ finish: finish_of({ waits: 'checks' }) })), ['take_back', false]);
        assert.deepEqual(said(ready({ finish: finish_of({ waits: 'flagged' }) })), ['take_back', true]);
    });

    test('what the operator has to see to is told from what goes on by itself', () => {
        const queued = (held: FixJob['held']) => make_job(1, id_of(1), { held });
        assert.deepEqual([null, 'pull_open', 'pull_closed', 'no_account'].map((held) => needs_operator(queued(held as FixJob['held']))), [false, false, true, true]);
        assert.deepEqual((['busy', 'idle', 'asks'] as const).map((now) => needs_operator(make_job(1, id_of(1), at_work(1, now)))), [false, false, true]);
        assert.equal(needs_operator(make_job(1, id_of(1), over(1, { state: 'ready', pr: pull(1), finish: finish_of({ waits: 'flagged' }) }))), true);
    });

    test('only an idle session whose pull request has landed is finished', () => {
        const ready = (seq: number, now: 'busy' | 'idle' | 'gone') => make_job(seq, id_of(seq), over(seq, { state: 'ready', pr: pull(seq) }, now));
        const jobs = [ready(1, 'idle'), ready(2, 'busy'), ready(3, 'idle'), ready(4, 'gone'), make_job(5, id_of(5), at_work(5, 'idle'))];
        const landed = new Map([1, 2, 4].map((seq) => [pull(seq), 'landed'] as const).concat([[pull(3), 'pull request open'] as never]));
        assert.deepEqual(finished_jobs(jobs, landed), [jobs[0]!.id]);
        assert.deepEqual(open_pulls(jobs), [pull(1), pull(2), pull(3)]);
    });

    test('the numbers say so when they are of the other kind too', () => {
        const [problem, lesson] = [make_job(1, id_of(1)), make_job(2, 'L-00000001')];
        assert.deepEqual([jobs_of([problem], PROBLEM_WORDS), jobs_of([lesson], LESSON_WORDS), jobs_of([], LESSON_WORDS)], ['', '', '']);
        assert.deepEqual([jobs_of([problem, lesson], PROBLEM_WORDS), jobs_of([problem], LESSON_WORDS)], Array(2).fill('problems and lessons together'));
    });
});

// ── what a press would start ─────────────────────────────────────────────────

describe('what START would start', () => {
    const where = (problems: readonly Problem[], repository = SHOP) => new Map(problems.map(({ id }) => [id, repository]));
    const ids = (problems: readonly Problem[]) => problems.map(({ id }) => id);
    const rows_of = (problems: readonly Problem[], suggested: ReadonlyMap<string, string>, picks: StartPicks, jobs: readonly FixJob[] = []): StartRow[] =>
        start_rows(ids(many(problems.length)), problem_subjects(problems), problem_fixes(problems, jobs), suggested, picks, PROBLEM_WORDS);
    let press = 0;
    const next_press = () => `press-${String((press += 1)).padStart(6, '0')}`;

    test('it says how many agents, where, and how many at once', () => {
        const problems = many(60);
        const picks = read_picks(ids(problems), problem_subjects(problems), new Map());
        const rows = rows_of(problems, where(problems), picks);
        assert.equal(start_text(rows, 3, [SHOP, TIDES]), 'Starts 60 agents in shop, at most 3 at once. The others wait for their turn.');
        assert.equal(start_text(rows.slice(0, 1), 3, [SHOP]), 'Starts 1 agent in shop.');
        assert.equal(start_text([], 3, []), 'Nothing is ticked.');
        const [sent] = start_presses(rows, next_press) as [FixStart];
        assert.deepEqual([sent.subjects.length, sent.subjects[0]], [60, { id: rows[0]!.id, if_rev: 1, repository: SHOP }]);
        assert.deepEqual(start_presses(rows_of(many(150), where(many(150)), new Map()), next_press).map(({ subjects }) => subjects.length), [FIX_SUBJECTS_MAX, 50]);
    });

    test('a row with no repository is left out until one is chosen', () => {
        const problems = many(2);
        const suggested = new Map([[id_of(1), SHOP]]);
        let picks = read_picks(ids(problems), problem_subjects(problems), new Map());
        const ticks = () => rows_of(problems, suggested, picks).map(({ id, ticked, repository }) => [id, ticked, repository]);
        assert.deepEqual(ticks(), [[id_of(2), false, null], [id_of(1), true, SHOP]]);
        picks = pick_start(rows_of(problems, suggested, picks)[0]!, { repository: TIDES }, picks);
        picks = pick_start(rows_of(problems, suggested, picks)[1]!, { on: false }, picks);
        assert.deepEqual(ticks(), [[id_of(2), true, TIDES], [id_of(1), false, SHOP]]);
        picks = pick_start(rows_of(problems, suggested, picks)[0]!, { on: false }, picks);
        assert.deepEqual(ticks()[0], [id_of(2), false, TIDES]);
    });

    test('one that changed loses its tick, and one that got a job or a fix meanwhile cannot be ticked', () => {
        const before = many(5);
        const picks = read_picks(ids(before), problem_subjects(before), new Map());
        const now = listed(finding(1, { rev: 2, repeats: 1 }), finding(2), finding(3, { fix: claim(3, 5) }), finding(4), finding(5, { state: 'dismissed', decided_at: 9 }));
        const rows = new Map(rows_of(now, where(now), picks, [make_job(1, id_of(2))]).map((row) => [row.id, row]));
        const said = (seq: number) => { const { ticked, taken, changed } = rows.get(id_of(seq))!; return [ticked, taken ?? changed]; };
        assert.deepEqual([1, 2, 3, 4, 5].map(said), [
            [false, '1 report changed'], [false, 'A fix job has it already.'], [false, 'It has a fix that waits for you.'], [true, null], [false, 'It is dismissed.'],
        ]);
        const again = pick_start(rows.get(id_of(1))!, { on: true }, picks);
        assert.equal(rows_of(now, where(now), again).find(({ id }) => id === id_of(1))!.ticked, true);
    });

    test('one that was found only in a pull request says what its job waits for, once that is known', () => {
        const seen = finding(1, { author: { kind: 'reviewer', name: 's1', audit_id: 'audit-0123456789ab' }, pull: pull(9) });
        const problems = listed(seen);
        const waits = (word?: string) => {
            const [row] = start_rows([seen.id], problem_subjects(problems), problem_fixes(problems, []), where(problems), new Map(), PROBLEM_WORDS, new Map(word ? [[pull(9), word]] : []));
            return row!.waits;
        };
        assert.deepEqual([waits(), waits('landed')], [null, null]);
        assert.equal(waits('pull request open'), 'Starts once example/shop#9 is merged: it was found only there.');
        assert.equal(waits('pull request closed'), 'Found only in example/shop#9, which was closed. It may be not a bug.');
    });

    test('one that came back in another pull request waits for that one, although the first has landed', () => {
        const reviewed = (seq: number, more: Partial<FindingRecord>) => finding(seq, { author: { kind: 'reviewer', name: 's1', audit_id: 'audit-0123456789ab' }, pull: pull(seq), ...more });
        const problems = listed(reviewed(1, { state: 'resolved', decided_at: 5 }), reviewed(9, { same_as: id_of(1) }));
        const landed = new Map([[pull(1), 'landed'], [pull(9), 'pull request open']]);
        const [row] = start_rows([id_of(1)], problem_subjects(problems), problem_fixes(problems, []), where(problems), new Map(), PROBLEM_WORDS, landed);
        assert.equal(row!.waits, 'Starts once example/shop#9 is merged: it was found only there.');
    });

    test('a repository is named without its hash unless two would read the same', () => {
        assert.equal(repository_name(SHOP, [SHOP, TIDES]), 'shop');
        assert.equal(repository_name(SHOP, [SHOP, 'shop-ffffffff']), SHOP);
    });

    test('a press id is one that the bridge takes, and no two are the same', () => {
        assert.match(new_press(), /^[0-9a-f]{32}$/);
        assert.notEqual(new_press(), new_press());
    });
});

// ── the client ───────────────────────────────────────────────────────────────

interface Desk { desk: FixJobs; bridge: FixesBridge; asked: string[]; page: { visible: boolean }; tick: () => Promise<void>; answer: { with: ((path: string) => Response | null) | null } }
async function settle(): Promise<void> {
    for (let i = 0; i < 40; i++) await new Promise((done) => setImmediate(done));
}
let origins = 0;
async function open(prepare: (bridge: FixesBridge) => void = () => {}, before: Desk['answer']['with'] = null): Promise<Desk> {
    const bridge = fixes_bridge(() => ({ rev: 1, standing: 'open' }));
    prepare(bridge);
    const asked: string[] = [];
    const page = { visible: true };
    const answer: Desk['answer'] = { with: before };
    let poll = (): void => {};
    // The decision secret is kept for each bridge, so each test has one of its own.
    const origin = `http://bridge-${(origins += 1)}.test`;
    const desk = create_fix_jobs({
        base_url: (path) => origin + path,
        words: PROBLEM_WORDS,
        visible: () => page.visible,
        on_change: () => {},
        set_interval: (fn) => { poll = fn; return 1 as never; },
        clear_interval: () => { poll = () => {}; },
        fetch_impl: async (input, init) => {
            const url = new URL(String(input));
            if (url.pathname === '/decision-secret') return Response.json({ secret: 'c'.repeat(64) });
            asked.push(url.pathname + url.search);
            const instead = answer.with?.(url.pathname) ?? null;
            const reply = instead ?? (init?.method === 'POST' ? bridge.act(JSON.parse(String(init.body))) : bridge.get(url.pathname, url.searchParams));
            return reply instanceof Response ? reply : Response.json(reply);
        },
    });
    desk.refresh();
    await settle();
    return { desk, bridge, asked, page, answer, tick: async () => { poll(); await settle(); } };
}
const start_of = (...seqs: number[]): FixStart => ({ action: 'start', press: new_press(), subjects: seqs.map((seq) => ({ id: id_of(seq), if_rev: 1, repository: SHOP })) });

describe('reading the jobs', () => {
    test('every job is read once, then the newest page, and all of them again when a count moves or a minute went by', async () => {
        const { desk, bridge, asked, tick, page } = await open((one) => { one.jobs = Array.from({ length: 150 }, (_, i) => make_job(i + 1, id_of(i + 1))); });
        assert.deepEqual([desk.view().status, desk.view().whole, desk.view().jobs.length], ['ready', true, 150]);
        const pages = async (): Promise<number> => { asked.length = 0; await tick(); return asked.filter((url) => url.startsWith('/fixes?')).length; };
        assert.equal(await pages(), 1);
        bridge.move(id_of(1), at_work(1)); // the oldest, which the newest page does not have
        assert.equal(await pages(), 1);
        assert.equal(await pages(), 2);
        assert.equal(desk.view().jobs.at(-1)!.state, 'working');
        const rest: number[] = [];
        for (let i = 0; i < FIX_EVERY_POLLS; i++) rest.push(await pages());
        assert.equal(rest.filter((count) => count === 2).length, 1);
        page.visible = false;
        assert.equal(await pages(), 0);
    });

    test('a bridge without the routes is asked once', async () => {
        const { desk, asked, tick } = await open(undefined, () => new Response(null, { status: 404 }));
        assert.equal(desk.view().status, 'missing');
        const before = asked.length;
        await tick();
        assert.equal(asked.length, before);
    });

    test('a read that fails is said and keeps what was read, and what is not whole does not look so', async () => {
        const { desk, answer, tick } = await open((one) => { one.jobs = [make_job(1, id_of(1))]; });
        answer.with = () => Response.json({ ok: false, error: 'the store cannot be used' }, { status: 500 });
        await tick();
        const { status, error, whole, jobs } = desk.view();
        assert.deepEqual([status, error, whole, jobs.length], ['failed', 'the store cannot be used', true, 1]);
        answer.with = null;
        await tick();
        assert.equal(desk.view().status, 'ready');
        const broken = await open(undefined, () => Response.json({ error: 'no' }, { status: 500 }));
        assert.deepEqual([broken.desk.view().status, broken.desk.view().whole], ['failed', false]);
    });

    test('the switch going off forgets the jobs', async () => {
        const { desk, answer, tick } = await open((one) => { one.jobs = [make_job(1, id_of(1))]; });
        answer.with = () => Response.json({ ok: false, code: 'off', feature: 'shared_memory', error: 'shared memory is off' }, { status: 503 });
        await tick();
        assert.deepEqual([desk.view().status, desk.view().whole, desk.view().jobs], ['failed', false, []]);
    });
});

describe('a press', () => {
    test('a start is drawn at once, and a second press meanwhile does nothing', async () => {
        const { desk, bridge } = await open();
        const first = desk.start(start_of(1, 2));
        assert.equal(desk.view().acting, 'start');
        assert.equal(await desk.start(start_of(3)), null);
        const answer = await first;
        assert.equal(answer?.kind, 'ok');
        assert.deepEqual(desk.view().jobs.map(({ subject }) => subject), [id_of(2), id_of(1)]);
        await settle();
        assert.deepEqual([bridge.actions.length, desk.view().acting, desk.view().counts?.queued], [1, null, 2]);
    });

    test('a start whose answer is lost is not repeated by itself, and sent again it starts nothing twice', async () => {
        const { desk, bridge, tick } = await open((one) => { one.instead = ['lost']; });
        const presses = [start_of(1, 2), start_of(3)];
        const lost = await send_starts(presses, desk.start);
        await tick();
        assert.equal(bridge.actions.length, 1);
        assert.deepEqual([lost.queued, lost.stopped?.lost, lost.stopped?.rest], [[], true, presses]);
        assert.match(sent_text(lost, String), /^0 of 3 fix jobs queued\. The bridge did not answer, so the rest may be queued too\. SEND AGAIN/);
        assert.equal(desk.view().jobs.length, 2, 'what was started shows all the same');
        const again = await send_starts(lost.stopped!.rest, desk.start, lost);
        assert.deepEqual([again.of, again.queued.length, again.stopped, bridge.jobs.length], [3, 3, null, 3]);
        assert.equal(sent_text(again, String), '3 of 3 fix jobs queued.');
    });

    test('a server error with no code is no refusal, and one with a code is', async () => {
        const { desk } = await open((one) => {
            one.instead = [Response.json({ ok: false, error: 'the store' }, { status: 500 }), Response.json({ ok: false, code: 'invalid', error: 'no such thing' }, { status: 400 }), Response.json({ ok: true })];
        });
        assert.equal((await desk.start(start_of(1)))?.kind, 'lost');
        const refused = await send_starts([start_of(1)], desk.start);
        assert.equal(sent_text(refused, String), '0 of 1 fix job queued. Then it stopped: no such thing. SEND AGAIN goes on from there.');
        assert.equal((await desk.start(start_of(1)))?.kind, 'lost', 'an answer that cannot be read says nothing');
        assert.equal((await send_starts([start_of(1)], async () => null)).stopped?.lost, false);
    });

    test('a subject that another page has a job for is named, and the others start', async () => {
        const { desk, bridge } = await open();
        bridge.jobs.push(make_job(1, id_of(1), at_work(1)));
        const sent = await send_starts([start_of(1, 2)], desk.start);
        assert.equal(sent_text(sent, () => 'Bug one'), '1 of 2 fix jobs queued. Left 1: “Bug one” (a fix job has it already).');
        assert.equal(desk.view().jobs.length, 2);
    });

    test('each other press says what came of it', async () => {
        const { desk, bridge } = await open((one) => {
            one.jobs = [make_job(1, id_of(1)), make_job(2, id_of(2), at_work(2)), make_job(3, id_of(3), over(3, { state: 'ready', pr: pull(3) })), make_job(4, id_of(4)), make_job(5, id_of(5))];
        });
        const said = () => desk.view().said;
        const job = (seq: number) => desk.view().jobs.find((one) => one.seq === seq)!;
        await desk.stop(job(1));
        assert.equal(said()?.text, 'Stopped before it was started.');
        await desk.stop(job(2));
        assert.match(said()!.text, /^Stopped\. The session fix-2 stays open/);
        await desk.stop(job(3));
        assert.match(said()!.text, /^Set aside\./);
        await desk.stop_queued();
        assert.match(said()!.text, /^Stopped 2 queued jobs\./);
        await desk.set_limit(5);
        assert.deepEqual([bridge.limit, desk.view().counts?.limit, said()?.ok], [5, 5, true]);
        bridge.instead = ['dropped', Response.json({ ok: false, code: 'bad_state', error: 'it is over' }, { status: 422 })];
        await desk.set_limit(2);
        assert.deepEqual([said()?.ok, desk.view().counts?.limit], [false, 5]);
        await desk.set_limit(2);
        assert.equal(said()?.text, 'Nothing was done: it is over');
    });

    test('sessions are closed a few at a time, and one that is not idle any more is left', async () => {
        const count = CLOSE_AT_ONCE + 2;
        const { desk, bridge } = await open((one) => {
            one.jobs = Array.from({ length: count }, (_, i) => make_job(i + 1, id_of(i + 1), over(i + 1, { state: 'ready', pr: pull(i + 1) }, i ? 'idle' : 'busy')));
        });
        const ids = bridge.jobs.map(({ id }) => id);
        await desk.close_sessions(ids);
        assert.deepEqual(bridge.actions.map((action) => 'jobs' in action && action.jobs.length), [CLOSE_AT_ONCE, 2]);
        assert.deepEqual(desk.view().said, { ok: false, text: `Closed ${count - 1} sessions. Left 1 open: only an idle one is closed.` });
        bridge.instead = ['dropped'];
        await desk.close_sessions(ids);
        assert.match(desk.view().said!.text, /^Closed 0 sessions, then it stopped\. No answer/);
    });

    test('where problems would be fixed is asked for a hundred at a time, and an answer about others is none', async () => {
        const { desk, bridge, asked, answer } = await open((one) => { one.suggests = { [id_of(2)]: null, [id_of(3)]: TIDES }; });
        asked.length = 0;
        const said = await desk.suggest(Array.from({ length: 130 }, (_, i) => id_of(i + 1)));
        assert.ok(said.ok);
        assert.deepEqual([asked.length, said.suggested.by_id.size, said.suggested.by_id.get(id_of(3))], [2, 129, TIDES]);
        assert.deepEqual(said.suggested.repositories, bridge.repositories);
        answer.with = () => Response.json({ suggested: [{ subject: id_of(9), repository: null }], repositories: [] });
        assert.deepEqual(await desk.suggest([id_of(1)]), { ok: false, error: 'the bridge answered about other problems' });
        answer.with = () => new Response(null, { status: 404 });
        assert.deepEqual(await desk.suggest([id_of(1)]), { ok: false, error: 'this bridge cannot tell' });
    });

    test('START NOW ends the wait for a pull request, and says so when the job had started already', async () => {
        const { desk, bridge } = await open((one) => {
            one.jobs = [make_job(3, id_of(3), at_work(3)), make_job(2, id_of(2), { held: 'pull_elsewhere' })];
        });
        const job = (seq: number) => desk.view().jobs.find((one) => one.seq === seq)!;
        assert.equal(waits_for_pull(job(2)), true);
        assert.deepEqual(await desk.start_now(job(2)), { ok: true, text: 'It waits for no pull request any more, and starts when its turn comes.' });
        assert.deepEqual([job(2).held, waits_for_pull(job(2))], [null, false]);
        assert.equal((await desk.start_now(job(3)))?.text, 'It had started already.');
        assert.deepEqual(bridge.actions, [2, 3].map((seq) => ({ action: 'start_now', job: job(seq).id })));
        bridge.instead = [Response.json({ ok: false, code: 'bad_state', state: 'stopped', error: 'it is over' }, { status: 422 })];
        assert.deepEqual(await desk.start_now(job(2)), { ok: false, text: 'Nothing was done: it is over' });
    });

    test('a job whose pull request GitHub has not told of says so, and is no alarm', () => {
        const job = make_job(1, id_of(1), { held: 'pull_unknown' });
        assert.equal(job_text(job), 'queued: GitHub has not said yet whether the pull request it was found in is merged');
        assert.deepEqual([waits_for_pull(job), is_out_of_reach(job), needs_operator(job)], [true, false, false]);
        assert.equal(needs_operator({ ...job, held: 'pull_closed' }), true);
    });

    test('a job is asked to finish by itself and taken back, and one whose merge was sent is left', async () => {
        const { desk, bridge } = await open((one) => {
            one.finishes = true;
            one.jobs = [1, 2, 3].map((seq) => make_job(seq, id_of(seq), over(seq, { state: 'ready', pr: pull(seq), finish: seq === 3 ? finish_of({ waits: 'merging' }) : null })));
        });
        const job = (seq: number) => desk.view().jobs.find((one) => one.seq === seq)!;
        const said = () => desk.view().said;
        for (const seq of [1, 2]) await desk.finish(job(seq), true);
        assert.deepEqual([job(1).finish?.waits, said()?.ok, said()?.text], [null, true, 'Auto-merge requested. The rack will show any blockers on this row.']);
        await desk.finish(job(1), false);
        assert.deepEqual([job(1).finish, said()?.text], [null, 'Taken back. Its pull request is yours to merge.']);
        await desk.finish_off();
        assert.equal(said()?.text, 'Taken back from 1 fix job. What they open is yours to merge. The merge of 1 other was sent already.');
        assert.deepEqual(bridge.actions.map(({ action }) => action), ['finish', 'finish', 'finish', 'finish_off']);
        bridge.instead = [Response.json({ ok: false, code: 'merging', error: 'its merge was sent' }, { status: 409 })];
        await desk.finish(job(3), false);
        assert.deepEqual(said(), { ok: false, text: 'Nothing was done: its merge was sent' });
    });

    test('whether a repository has checks is null when nobody can say, and an older bridge has no switch', async () => {
        const { desk, bridge, answer } = await open((one) => { one.checks = { [TIDES]: false }; });
        assert.deepEqual([...(await desk.checks([SHOP, TIDES]))], [[SHOP, true], [TIDES, false]]);
        for (const reply of [() => Response.json({ checks: [{ repository: TIDES, checks: true }] }), () => new Response(null, { status: 500 })]) {
            answer.with = reply;
            assert.deepEqual([...(await desk.checks([SHOP]))], [[SHOP, null]]);
        }
        answer.with = null;
        const can = async () => { const said = await desk.suggest([id_of(1)]); return said.ok && said.suggested.can_finish; };
        assert.equal(await can(), false);
        bridge.finishes = true;
        assert.equal(await can(), true);
    });

    test('nothing is drawn or sent after the page went away', async () => {
        const { desk, bridge } = await open();
        const out = desk.start(start_of(1));
        desk.dispose();
        assert.equal(await out, null);
        await desk.stop_queued();
        assert.equal(bridge.actions.filter(({ action }) => action === 'stop_queued').length, 0);
    });
});
