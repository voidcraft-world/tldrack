/**
 * Journey: from what sessions reported to what is settled, end to end. The operator ticks three problems of four and presses
 * FIX, two at a time. The bridge restarts while two agents are at work and none has read its brief: both go on, and nothing is
 * started twice. One says that it cannot, which lets the third start. Two are ready, and GitHub says that one has landed.
 * RESOLVE ALL FIXED settles that one and leaves the other. Then a lesson that three reports taught is fixed, its pull request
 * lands, and the bridge applies it automatically. The page stays open all along.
 *
 * The bridge, its engine, the worktrees and the panes are real. The agents are doubles and so is the `gh` that says what
 * landed: owned by `scripts/review_double.py`. So this says nothing of whether an agent would fix anything. One row's presses,
 * STOP, SET ASIDE and the phone: `fix-jobs.e2e.ts`. How a lesson is made: `problem-lesson.e2e.ts`.
 *
 * Planted breaks: `(pick?.on ?? true)` for the tick in `fixed_rows` (`src/findings-page/resolve-fixed.ts`) fails this at "RESOLVE
 * ALL FIXED"; `return FIX_LIMIT_DEFAULT` in `_limit` (`bridge/tldrack/fixes/store.py`) fails it at "two at a time".
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import { FINDINGS_ACTION_ROUTE, type FindingPageReply } from '@tldrack/schemas/findings.ts';
import { FIXES_ROUTE, type FixJob, type FixPageReply } from '@tldrack/schemas/fixes.ts';
import type { LessonDetailReply } from '@tldrack/schemas/lessons.ts';
import { FINDINGS_PAGE } from '../../src/config/pages.ts';
import {
    NOBODY_THERE, UI_TIMEOUT_MS, bridge_json, eventually, has_brief, open_page, origin_repository, post_from_pane, read_findings,
    read_lessons, restart_bridge, review_double, run_in_pane, session_lineage, set_feature, snapshot, spawn_shell, stale_secret, start_rack, stop_rack, taught_lesson,
    watch, worker_brief,
} from './harness.ts';

const SESSION = 'import';
const timeout = UI_TIMEOUT_MS;
/** What starting a session in a new worktree may take on a busy runner. */
const START_MS = 60_000;
/** The first is reported three times, and teaches the lesson. The last is never ticked. */
const TESTS = 'The first test fails while the test database is down';
const LABEL = 'Renaming a board drops its label';
const CLOCK = 'The export clock is late';
const UNDO = 'Undo skips a step';
const WHY = 'The clock is the export server’s own, and nothing here sets it.';
const CUE = 'a step runs the tests on a new machine';
const LESSON = 'Start the test database first.';
const pull = (number: number): string => `https://github.com/example/shop/pull/${number}`;
const [LANDS, WAITS, APPLIES] = [pull(12), pull(13), pull(14)] as const;

const jobs = async (): Promise<FixJob[]> => (await bridge_json<FixPageReply>(FIXES_ROUTE)).jobs;
/** The sessions of fix jobs that are there: one more of them is one more agent that uses the operator's plan. */
const fixers = async (): Promise<string[]> =>
    (await snapshot()).sessions
        .filter(({ live, lineage }) => live !== false && (lineage as { purpose?: unknown } | null)?.purpose === 'fix')
        .map(({ session }) => session)
        .sort();

describe('from reports to what is settled', { timeout: 240_000 }, () => {
    let page: Page;
    let lesson = '';
    /** Each reported problem, by its words. */
    const ids: Record<string, string> = {};
    const row = (text: string): Locator => page.locator('.problems__row', { hasText: text });
    const act = (name: string, hasText?: string | RegExp): Promise<void> => page.locator(`[data-act="${name}"]`, { hasText }).click({ timeout });
    const view = (id: string): Promise<void> => page.locator(`[data-view="${id}"]`).click({ timeout });
    const says = (text: string | RegExp): Promise<void> => page.getByText(text).first().waitFor({ timeout });
    const stage = (text: string, word: string): Promise<void> => row(text).locator('.problems__standing', { hasText: word }).waitFor({ timeout: START_MS });
    /** The session at work on the problem or the lesson `subject`. */
    const fixer_of = (subject: string): Promise<string> =>
        eventually(`an agent works on ${subject}`, async () => {
            const job = (await jobs()).find((one) => one.subject === subject && one.state === 'working');
            return job?.session?.name;
        }, { timeout_ms: START_MS });
    const agent_says = async (subject: string, args: string[], stdin?: string): Promise<void> => {
        const { status, stderr } = await run_in_pane(await fixer_of(subject), ['fix', ...args], { stdin });
        assert.equal(status, 0, stderr);
    };
    const states = async (): Promise<Record<string, string>> => {
        const { findings } = await read_findings<FindingPageReply>({ limit: '100' });
        return Object.fromEntries(Object.entries(ids).map(([words, id]) => [words, findings.find((one) => one.id === id)!.state]));
    };
    /** What went wrong on the page, but for what a restart does to one that stays open. RESOLVE is its first press after it. */
    const problems = (): string[] => {
        const restart = [NOBODY_THERE, stale_secret(FINDINGS_ACTION_ROUTE)];
        return watch(page).problems().filter((line) => !restart.some((known) => known.test(line)));
    };

    before(async () => {
        await start_rack({ reviewer: 'double', lesson_draw: 0 });
        origin_repository('example/shop');
        for (const key of ['shared_memory', 'lead_lessons']) await set_feature(key, true);
        // As GitHub has it before any of them is claimed: the bridge keeps an answer that is not `landed` for a minute.
        review_double.github({ [LANDS]: 'landed', [WAITS]: 'open', [APPLIES]: 'landed' });
        await spawn_shell(SESSION);
        let reports = 0;
        const report = async (description: string, more: object = {}): Promise<string> => {
            const [saved] = await post_from_pane<{ id: string }>(SESSION, '/findings', [{
                submission_id: `journey-fixes-${1000 + reports++}`, description, impact: 'It costs a rerun', evidence: [{ text: 'Seen in the import' }], next_check: 'Repeat it', ...more,
            }]);
            return saved!.id;
        };
        for (const words of [TESTS, LABEL, CLOCK, UNDO]) ids[words] = await report(words);
        for (let again = 0; again < 2; again++) await report(TESTS, { repeats: ids[TESTS] });
        lesson = await taught_lesson(ids[TESTS]!, { cue: CUE, lesson: LESSON });
        page = await open_page(`${FINDINGS_PAGE}#findings`);
    });
    after(stop_rack);

    /** The three that are ticked, in the order in which their agents started. */
    let stuck: string;
    let lands: string;
    let waits: string;

    test('three of four problems are ticked, and FIX starts them two at a time', async () => {
        for (const words of [TESTS, LABEL, CLOCK]) await row(words).locator('.problems__check').check({ timeout });
        await act('fix-ticked', 'FIX 3');
        await page.locator('.start [data-act="fix-limit"]').selectOption('2', { timeout });
        await says(/Starts 3 agents in .+, at most 2 at once\./);
        assert.deepEqual([await jobs(), await fixers()], [[], []], 'the box starts nothing');
        review_double.hold(true); // an agent that starts now draws no input, so its first line waits in the bridge
        await act('start-fixes', 'START 3');
        await says('3 fix jobs queued.');
        await view('fixing');
        await says(/^2 working · 1 queued · 0 ready/);
        await view('waiting');
        const at_work = await eventually('two agents', async () => {
            const working = (await jobs()).filter(({ state }) => state === 'working');
            return working.length === 2 && working;
        }, { timeout_ms: START_MS });
        const words_of = (id: string): string => Object.keys(ids).find((words) => ids[words] === id)!;
        [stuck, lands] = at_work.map(({ subject }) => words_of(subject)) as [string, string];
        waits = [TESTS, LABEL, CLOCK].find((words) => words !== stuck && words !== lands)!;
        assert.equal((await fixers()).length, 2);
        assert.equal(await row(UNDO).locator('[data-act="fix"]').count(), 1, 'the one that was not ticked is still to do');
    });

    test('the bridge restarts: both agents go on and read their brief, and nothing starts twice', async () => {
        assert.deepEqual(problems(), []);
        const before = await fixers();
        const lineages = await Promise.all(before.map(session_lineage));
        await restart_bridge();
        assert.deepEqual(before.map(has_brief), [false, false]);
        review_double.hold(false);
        for (const words of [stuck, lands]) {
            const { command, status, said } = await worker_brief(await fixer_of(ids[words]!));
            assert.deepEqual([command, status, said.includes(words)], ['tldrack fix brief', 0, true], said);
        }
        assert.deepEqual([await fixers(), await Promise.all(before.map(session_lineage))], [before, lineages]);
        assert.deepEqual((await jobs()).map(({ state }) => state).sort(), ['queued', 'working', 'working']);
    });

    test('one says that it cannot, the third starts in its place, and two are ready', async () => {
        await agent_says(ids[stuck]!, ['cannot', '-'], WHY);
        await row(stuck).getByText(`The agent could not fix it: ${WHY}`).waitFor({ timeout });
        await row(stuck).locator('[data-act="fix"]', { hasText: 'FIX AGAIN' }).waitFor({ timeout });
        await agent_says(ids[lands]!, ['ready', '--pr', LANDS]);
        await worker_brief(await fixer_of(ids[waits]!));
        await agent_says(ids[waits]!, ['ready', '--pr', WAITS]);
        for (const words of [lands, waits]) await stage(words, 'Ready for you');
        await row(lands).getByRole('link', { name: 'Its fix: example/shop#12, landed' }).waitFor({ timeout });
        await row(waits).getByRole('link', { name: 'Its fix: example/shop#13, pull request open' }).waitFor({ timeout });
        await view('fixing');
        await says(/^0 working · 0 queued · 2 ready · 1 ended without a fix/);
        await view('waiting');
        assert.deepEqual(await states(), { [TESTS]: 'open', [LABEL]: 'open', [CLOCK]: 'open', [UNDO]: 'open' }, 'landed or not, only the operator settles one');
    });

    test('RESOLVE ALL FIXED settles the one that landed, and the other is not', async () => {
        await act('show-fixed', 'RESOLVE ALL FIXED · 1');
        await says(/^1 of 2 problems ticked\./);
        await page.locator('.fixed__row', { hasText: waits }).getByText('Has not landed: pull request open.').waitFor({ timeout });
        await act('resolve-fixed', 'RESOLVE 1');
        await says('Resolved 1 of 1 problem.');
        assert.deepEqual(await states(), { [TESTS]: 'open', [LABEL]: 'open', [CLOCK]: 'open', [UNDO]: 'open', [lands]: 'resolved' });
        await act('close-fixed');
        await view('solved');
        await row(lands).getByRole('link', { name: 'Its fix: example/shop#12' }).waitFor({ timeout });
        await act('more');
        await act('close-finished', 'CLOSE 1 FINISHED');
        await act('close-finished', 'PRESS AGAIN');
        await eventually('its session is closed, and the other two are not', async () => (await fixers()).length === 2);
    });

    test('a lesson is fixed, and marked once its pull request has landed', async () => {
        await page.getByRole('tab', { name: 'LESSONS' }).click({ timeout });
        const section = page.locator('.lessons');
        await section.locator(`[data-card="${lesson}"]`).waitFor({ timeout });
        await act('fix', 'FIX');
        await eventually('START can be pressed', async () => page.locator('[data-act="start-fixes"]').isEnabled());
        await act('start-fixes', 'START 1');
        const { status, said } = await worker_brief(await fixer_of(lesson));
        assert.deepEqual([status, said.includes(LESSON)], [0, true], said);
        await agent_says(lesson, ['ready', '--pr', APPLIES]);
        await eventually('merged lesson applied', async () => (await read_lessons<LessonDetailReply>({ id: lesson })).lesson?.applied);
        const { state, applied } = (await read_lessons<LessonDetailReply>({ id: lesson })).lesson!;
        assert.deepEqual([state, applied?.link], ['retired', APPLIES]);
        await section.locator('[data-view="history"]').click({ timeout });
        await section.locator('.queue__row', { hasText: CUE }).click({ timeout });
        await section.locator(`[data-card="${lesson}"][data-stage="fixed"]`).getByText('Became code in').waitFor({ timeout });
        assert.deepEqual(problems(), []);
    });
});
