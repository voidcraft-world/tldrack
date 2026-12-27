/**
 * Journey: LESSONS as one card at a time, with a finished run taken all the way twice. On the desk by its keys, from a page with no
 * lesson that says how one comes to be: REFLECT, the draft, KEEP, FIX, its pull request, that it landed, MARK FIXED. On a phone by
 * touch, the same. After each press the next card is there with the focus on its title, and one line says what was done.
 *
 * The bridge, the sessions, their worktrees and the store are real. The agents and GitHub are doubles: owned by
 * `scripts/review_double.py`. Every state of a card, and each refusal: `ui/tests/components/lessons-tab.spec.ts`. EDIT, DROP, a
 * reading that fails, and the briefs a lesson reaches: `lessons.e2e.ts`. MARK ALL FIXED: `fixes.e2e.ts`.
 *
 * Planted breaks: `return null` in `press_for_key` (`src/findings-page/lesson-cards.ts`) fails this at the desk's REFLECT;
 * `min-height: 30px` for `.card__press` (`src/findings-page/CardFrame.vue`) fails it at "as large as a finger".
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import { FIXES_ROUTE, type FixPageReply } from '@tldrack/schemas/fixes.ts';
import { lesson_answer_schema, lesson_packet_schema, type LessonDetailReply, type LessonPageReply } from '@tldrack/schemas/lessons.ts';
import { FINDINGS_PAGE } from '../../src/config/pages.ts';
import {
    NOBODY_THERE, UI_TIMEOUT_MS, bridge_json, come_back, ended_run, eventually, open_page, origin_repository, read_lessons, restart_bridge, review_double,
    run_in_pane, set_feature, stale_secret, start_rack, stop_rack, watch, worker_brief,
} from './harness.ts';

const timeout = UI_TIMEOUT_MS;
/** What starting a session in a new worktree may take on a busy runner. */
const START_MS = 60_000;
const pull = (number: number): string => `https://github.com/example/shop/pull/${number}`;

/** One operator at one screen. `press`: a button of the open card, by its `data-act`. */
interface Hands {
    page: Page;
    press: (act: string) => Promise<void>;
}

describe('one card at a time', { timeout: 300_000 }, () => {
    let page: Page;
    let read = 0;
    const card = (on: Page, stage: string): Locator => on.locator(`.card[data-stage="${stage}"]`);
    const told = (on: Page, text: string): Promise<void> => on.locator('.lessons__told', { hasText: text }).waitFor({ timeout });
    const focus_on_title = (on: Page): Promise<unknown> =>
        eventually('the focus is on the title', () => on.evaluate(() => document.activeElement?.id === 'lesson-card-title'));
    const problems = (on: Page): string[] => {
        const restart = [NOBODY_THERE, stale_secret('/lessons/action'), stale_secret(FIXES_ROUTE)];
        return watch(on).problems().filter((line) => !restart.some((known) => known.test(line)));
    };

    before(async () => {
        await start_rack({ reviewer: 'double', lesson_draw: 0 });
        origin_repository();
        for (const key of ['shared_memory', 'lead_lessons']) await set_feature(key, true);
        review_double.github({ [pull(12)]: 'open', [pull(13)]: 'landed' });
    });
    after(stop_rack);

    /** From a run that ended to a draft, and to a kept lesson: its id. */
    async function to_kept({ page, press }: Hands, run: string, words: { cue: string; lesson: string }): Promise<string> {
        await page.locator(`.card[data-card="${run}"]`).waitFor({ timeout });
        review_double.hold(true); // the answer cites the record, so it is written once the session was given that
        await press('reflect');
        await page.locator(`[data-work="${run}"]`).waitFor({ timeout });
        await eventually('its session has the record', async () => review_double.packets().length > read, { timeout_ms: START_MS });
        const evidence = [lesson_packet_schema.parse(review_double.packets()[read++]).evidence[0]!.id];
        const tried = [{ what: 'Renamed the column alone.', verdict: 'hurt', why: 'A view still read the old name.', evidence }];
        review_double.answers(lesson_answer_schema.parse({ tried, lesson: { ...words, evidence, confidence: 'medium', why: 'Seen once.', scope: { paths: ['store/**'], terms: ['rename'] } } }));
        review_double.hold(false);
        const id = await eventually('it gave a draft', async () => (await read_lessons<LessonPageReply>({ state: 'draft' })).lessons[0]?.id, { timeout_ms: START_MS });
        await come_back(page);
        await card(page, 'draft').getByRole('heading', { name: words.lesson }).waitFor({ timeout });
        await press('keep');
        await told(page, `Kept: When ${words.cue}`);
        return id;
    }

    /** From FIX to the pull request that its agent named. */
    async function to_ready({ page, press }: Hands, id: string, link: string): Promise<void> {
        await page.locator(`.card[data-card="${id}"][data-stage="kept"]`).waitFor({ timeout });
        await press('fix');
        const start = page.locator('[data-act="start-fixes"]:enabled');
        await start.waitFor({ timeout });
        assert.deepEqual((await bridge_json<FixPageReply>(FIXES_ROUTE)).jobs.filter(({ subject }) => subject === id), [], 'the box starts nothing');
        await start.press('Enter');
        await told(page, '1 fix job queued.');
        await page.locator(`[data-work="${id}"]`, { hasText: 'Working' }).waitFor({ timeout: START_MS });
        const session = await eventually('its agent is there', async () =>
            (await bridge_json<FixPageReply>(FIXES_ROUTE)).jobs.find(({ subject }) => subject === id)?.session?.name, { timeout_ms: START_MS });
        await worker_brief(session);
        const { status, stderr } = await run_in_pane(session, ['fix', 'ready', '--pr', link]);
        assert.equal(status, 0, stderr);
    }

    /** MARK FIXED, pressed twice, and the lesson found again. */
    async function to_fixed({ page, press }: Hands, id: string, link: string, cue: string): Promise<void> {
        await card(page, 'landed').locator('.lesson-card__now', { hasText: '· landed' }).waitFor({ timeout });
        await press('mark');
        await page.locator('[data-act="mark"]', { hasText: 'PRESS AGAIN' }).waitFor({ timeout });
        assert.equal((await read_lessons<LessonDetailReply>({ id })).lesson!.applied, null, 'one press marks nothing');
        await press('mark');
        await told(page, `Fixed: When ${cue}`);
        await page.getByText('0 queued · 1 ready').waitFor({ state: 'hidden', timeout: 3_000 }); // before the next poll says so
        assert.equal((await read_lessons<LessonDetailReply>({ id })).lesson!.applied?.link, link);
        await page.locator('[data-act="back"]').click({ timeout });
        await card(page, 'fixed').locator('.lesson-card__now', { hasText: 'Became code in' }).waitFor({ timeout });
    }

    test('on the desk, by its keys, from no lesson to one that is code', async () => {
        const { run } = await ended_run('menu', 'Do I change the weekly menu too?');
        page = await open_page(`${FINDINGS_PAGE}#lessons`);
        const hands: Hands = {
            page,
            press: async (act) => {
                const button = page.locator(`.card__press[data-act="${act}"]:enabled`);
                await button.waitFor({ timeout });
                await page.keyboard.press((await button.locator('kbd').innerText()).toLowerCase()); // the key that the button shows
            },
        };
        await page.locator('.lessons__path').waitFor({ timeout });
        assert.deepEqual(await page.locator('.lessons__path b').allInnerTexts(), ['1 REFLECT', '2 KEEP', '3 FIX', '4 MARK FIXED']);
        const words = { cue: 'a step renames a column', lesson: 'Search the views for the old name first.' };
        const id = await to_kept(hands, run, words);
        assert.equal(await page.locator('.lessons__path').count(), 0, 'there is a lesson now');
        await focus_on_title(page);
        await to_ready(hands, id, pull(12));
        await card(page, 'ready').locator('.lesson-card__now', { hasText: '· pull request open' }).waitFor({ timeout });

        review_double.github({ [pull(12)]: 'landed', [pull(13)]: 'landed' });
        await restart_bridge(); // which forgets that it was open
        await come_back(page); // as from the pull request that was merged
        await to_fixed(hands, id, pull(12), words.cue);
        await focus_on_title(page);
        assert.deepEqual(problems(page), []);
        await page.close();
    });

    test('on a phone, by touch, the same, and every press is as large as a finger', async () => {
        const { run } = await ended_run('shelf', 'Do I count the lower shelf too?');
        page = await open_page(`${FINDINGS_PAGE}#lessons`, 'phone');
        const hands: Hands = { page, press: (act) => page.locator(`.card__press[data-act="${act}"]:enabled`).tap({ timeout }) };
        const fits = async (what: string): Promise<void> => {
            const { small, wide } = await page.evaluate(() => {
                const pressed = [...document.querySelectorAll<HTMLElement>('.lessons :is(button, select, summary, input, textarea)')].filter((one) => one.checkVisibility());
                const target = (one: HTMLElement): DOMRect => (one.closest('label') ?? one).getBoundingClientRect();
                return {
                    small: pressed.filter((one) => target(one).height < 43.9 || target(one).width < 43.9).map((one) => one.outerHTML.slice(0, 120)),
                    wide: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                };
            });
            assert.deepEqual({ small, wide }, { small: [], wide: 0 }, what);
        };
        await page.locator(`.card[data-card="${run}"]`).waitFor({ timeout });
        await fits('a run');
        const words = { cue: 'a step counts a shelf', lesson: 'Count the lower shelf first.' };
        const id = await to_kept(hands, run, words);
        await focus_on_title(page);
        await page.locator('[data-fold="all"] > summary').tap({ timeout });
        await fits('a kept lesson, and all of them');
        await to_ready(hands, id, pull(13));
        await to_fixed(hands, id, pull(13), words.cue);
        await fits('a fixed one');
        assert.deepEqual(problems(page), []);
    });
});
