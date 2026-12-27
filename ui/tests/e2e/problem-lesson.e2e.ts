/**
 * Journey: a problem that five sessions reported, and that was fixed, teaches one lesson. Nothing is read until the operator
 * presses MAKE A LESSON in the resolved problem. One session then gets every report, the fix and the decision, and its answer is
 * a draft that the operator keeps. The lesson and its problem lead to each other, the worker of a later run gets the lesson in
 * its brief, and it is marked as code. Reported once more after that, the problem brings it back.
 *
 * The bridge, its store, the session's launch and the answer's check are real, and so is the repository: the worktree plugin
 * serves it. The agents are doubles (`scripts/review_double.py`), so this says nothing of whether a model would find a lesson
 * worth keeping. Each refusal and the races: `bridge/tests/test_lesson_problem.py`.
 *
 * Planted breaks: `serves` answering None in `bridge/tldrack/main.py` fails this at "one press"; `v-html` for a report's words
 * in `MakeLesson.vue` or `LessonOrigin.vue` has nothing to draw, because neither has them.
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import {
    lesson_answer_schema, lesson_problem_packet_schema, type LessonAnswer, type LessonDetailReply, type LessonProblemPacket, type LessonProblemReply,
} from '@tldrack/schemas/lessons.ts';
import { FINDINGS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, decide_lesson, eventually, launched_lead, open_page, origin_repository, post_from_pane, read_lessons, review_double, set_feature, spawn_shell,
    start_rack, stop_rack, watch, worker_brief,
} from './harness.ts';

const timeout = UI_TIMEOUT_MS;
/** What starting a session may take on a busy runner. */
const START_MS = 60_000;
const HOSTILE = '<img src=x onerror="alert(1)">';
const BUG = `The first test fails while the test database is down ${HOSTILE}`;
const PULL = 'https://github.com/example/shop/pull/12';
const CUE = 'a step runs the tests on a new machine';
const LESSON = `Start the test database first. ${HOSTILE}`;

const report = (n: number, more: object = {}) => ({
    submission_id: `journey-report-${1000 + n}`, description: BUG, impact: 'The tests cannot run', evidence: [{ text: `Seen by session ${n}` }], next_check: 'Run the tests', ...more,
});
const drafts = (evidence: string): LessonAnswer =>
    lesson_answer_schema.parse({
        tried: [{ what: 'Started it by hand, each time.', verdict: 'no_effect', why: 'The next session met it again.', evidence: [evidence] }],
        lesson: { cue: CUE, lesson: LESSON, evidence: [evidence], confidence: 'high', why: 'Five sessions met it.', scope: { paths: ['store/**'], terms: ['tests'] } },
    });

describe('a problem that keeps being reported teaches a lesson', () => {
    let page: Page;
    let problem = '';
    let lesson = '';
    const pane = (): Locator => page.locator('.pane');
    const act = (within: Locator, name: string): Locator => within.locator(`[data-act="${name}"]`);
    const shows = (within: Locator, text: string | RegExp): Promise<void> => within.getByText(text).first().waitFor({ timeout });
    const stands = async () => (await read_lessons<LessonProblemReply>({ problem })).problem!;

    before(async () => {
        await start_rack({ reviewer: 'double', lesson_draw: 0.9 });
        origin_repository();
        for (const key of ['shared_memory', 'lead_lessons']) await set_feature(key, true);
        for (let n = 1; n <= 5; n++) await spawn_shell(`reporter-${n}`);
        for (let n = 1; n <= 5; n++) {
            const [saved] = await post_from_pane<{ id: string }>(`reporter-${n}`, '/findings', [report(n, problem ? { repeats: problem } : {})]);
            problem ||= saved!.id;
        }
        await post_from_pane('reporter-5', '/findings/fix', [{ submission_id: 'journey-claim-1000', id: problem, ref: PULL }]);
        page = await open_page(`${FINDINGS_PAGE}#findings`);
    });
    after(stop_rack);

    test('resolved, it still offers MAKE A LESSON, and nothing was read before the press', async () => {
        await page.locator('.problems__open', { hasText: BUG }).click({ timeout });
        await act(pane(), 'resolve').click({ timeout });
        await page.locator('[data-view="solved"]').click({ timeout });
        await shows(pane(), '5 reports of one problem.');
        await eventually('it knows where the lesson would go', () => act(pane(), 'make-lesson').isEnabled());
        assert.deepEqual([review_double.packets(), (await stands()).reflection], [[], null]);
    });

    test('one press starts one session, which gets the reports, the fix and the decision', async () => {
        review_double.hold(true);
        await act(pane(), 'make-lesson').click({ timeout });
        await eventually('its session has the record', async () => review_double.packets().length > 0, { timeout_ms: START_MS });
        assert.equal(review_double.packets().length, 1);
        const packet: LessonProblemPacket = lesson_problem_packet_schema.parse(review_double.packets()[0]);
        assert.deepEqual([packet.problem.id, packet.problem.reports, packet.problem.standing], [problem, 5, 'resolved']);
        assert.ok(packet.evidence.some(({ kind, text }) => kind === 'finding' && text.includes(BUG)));
        const texts = (of: string): string[] => packet.evidence.filter(({ kind }) => kind === of).map(({ text }) => text);
        assert.deepEqual(texts('pr'), [`Named as its fix by a session\n${PULL}`]);
        assert.deepEqual(texts('decision'), [`The operator: resolve\nFixed by ${PULL}`]);
        const { session } = await stands();
        await shows(pane(), `Being read in ${session}`);
        review_double.answers(drafts(packet.evidence[0]!.id));
        review_double.hold(false);
        lesson = await eventually('it gave a lesson', async () => (await stands()).reflection?.lesson ?? undefined);
    });

    test('its lesson opens from the problem as a draft, is kept, and leads back', async () => {
        await act(pane(), 'show-lesson').click({ timeout });
        const section = page.locator('.lessons');
        await section.locator(`[data-card="${lesson}"][data-stage="draft"]`).waitFor({ timeout });
        assert.equal(await section.locator('#lesson-card-title').innerText(), LESSON, 'drawn as text');
        await section.locator('[data-fold="sure"] > summary').click({ timeout });
        await shows(section, `From the reported problem ${problem}`);
        await act(section, 'keep').click({ timeout });
        await shows(section, `Kept: When ${CUE}`);
        await act(section, 'show-problem').click({ timeout });
        await shows(pane(), `LESSON · Gave the lesson ${lesson}`);
        assert.equal(await page.locator('.findings img').count(), 0);
        assert.deepEqual(watch(page).problems(), []);
    });

    test('a later run’s worker gets it, and once it is code one more report brings it back', async () => {
        const lead = await launched_lead('shelves');
        await lead.lead('start', { title: 'The shelves run', plan_text: '# shelves' });
        await lead.lead('step', { steps: [{ id: 'S1', title: 'Count the shelves', brief: 'Files:\n  store/shelves.sql\n\nChange: Count each shelf.' }] });
        const { session } = await lead.lead<{ session: string }>('spawn', { step: 'S1' });
        const brief = await worker_brief(session);
        assert.ok(brief.said.includes(`${lesson} When ${CUE}: ${LESSON}`), brief.said);
        const read = () => read_lessons<LessonDetailReply>({ id: lesson });
        await decide_lesson({ action: 'applied', id: lesson, if_rev: (await read()).lesson!.rev, link: PULL });
        const { applied, came_back_problems } = (await read()).lesson!;
        assert.equal(came_back_problems, null);
        // A time is in whole seconds, and only a later report brings it back.
        await eventually('the next second', async () => Date.now() / 1000 >= applied!.at + 1);
        await post_from_pane('reporter-1', '/findings', [report(6, { repeats: problem })]);
        await eventually('it came back', async () => (await read()).lesson!.came_back_problems?.problem === problem);
        assert.equal(review_double.packets().length, 1, 'and nothing was read again');
    });
});
