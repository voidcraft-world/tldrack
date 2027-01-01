/**
 * Journey: a finished LEAD run teaches one lesson, from the switch to a KEEP that a restart does not lose. With the feature
 * off the rack counts nothing and asks no `/lessons` route, and a run ends in the same words as with it on. Then a run ends,
 * the rack counts it and opens the findings page on it, it is read while the page says so, and drafts a lesson that the operator edits and keeps. The bridge restarts, and the
 * lesson is there as it was kept. The next run's first answer is refused and its session is closed, so that reading fails with its reason; its second drafts a lesson that is
 * dropped, and a third run, read in a second window, teaches nothing.
 *
 * Then the kept lesson reaches the workers of a later run: one Claude and one Codex, spawned before a restart of the bridge and
 * briefed after it. A third step it fits goes without, and the page alone says so. The Codex worker reports the lesson wrong,
 * and no step after that gets it. With the feature off a brief is the one with no lesson in it. Last, the operator has an agent turn
 * the lesson into code: its pull request claims the lesson, and the operator can still mark an unverified fix by hand, with the link.
 *
 * THE AGENTS ARE DOUBLES (`scripts/review_double.py`), and so are the first runs' launch and spawn (`lead_double.py` says what
 * they leave out). Every route, the packet, the session that REFLECT starts, the answer's check and the store are the bridge's
 * own, and so are the spawns of the later run: only the `claude` and `codex` in their panes are the double's. It proves the path,
 * and says nothing of whether a model would find a lesson worth keeping, or heed one. Each way an attempt can fail, and the races:
 * `bridge/tests/test_lesson_routes.py`. The briefs byte for byte: `bridge/tests/test_lesson_delivery.py`. Every state of the section: `ui/tests/components/lessons.spec.ts`.
 *
 * Planted breaks: `enabled: () => true` in `switched-section.ts` fails this at "asks nothing"; `v-html` for the lesson's words in
 * `CodeText.vue` fails it at "drawn as text"; `UPDATE lessons SET state = 'retired'` in `recover` of
 * `bridge/tldrack/lessons/service.py` fails it at the restart. The store refuses a break that deletes a lesson. `[]` for
 * `self._lessons_for(run, step)` in `verb_brief` of `bridge/tldrack/lead/service.py` fails it at "reaches a Claude and a Codex
 * worker", and so does `return 'given'` in `_arm` of `bridge/tldrack/lessons/assign.py`, at the step that goes without.
 */
import assert from 'node:assert/strict';
import { after, afterEach, before, beforeEach, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import {
    lesson_answer_issue, lesson_answer_schema, lesson_packet_schema, type LessonAnswer, type LessonDetailReply, type LessonPacket, type LessonPageReply,
    type LessonRunsReply,
} from '@tldrack/schemas/lessons.ts';
import { FINDINGS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, bridge_json, briefed_sessions, close_session, come_back, ended_run, eventually, has_brief, launched_lead, open_from_count, open_page, open_rack, origin_repository, read_lessons, restart_bridge,
    review_double, run_in_pane, set_feature, start_rack, stop_rack, waiting_count, watch, worker_brief, type RunSession,
} from './harness.ts';

const PULL = 'https://github.com/example/shop/pull/12';
/** What starting a session in a new worktree may take on a busy runner. */
const START_MS = 60_000;
const HOSTILE = '<img src=x onerror="alert(1)">';
const QUESTION = `The weekly menu still reads the old column. Do I change it too? ${HOSTILE}`;
const CUE = 'a step renames a column';
const LESSON = `Search the views for the old name first. ${HOSTILE}`;
const EDITED = `Change the views in the same commit as the column. ${HOSTILE}`;

/** A lesson that rests on `evidence`. */
const drafts = (evidence: string): LessonAnswer =>
    lesson_answer_schema.parse({
        tried: [{ what: 'Renamed the column alone.', verdict: 'hurt', why: 'A view still read the old name.', evidence: [evidence] }],
        lesson: { cue: CUE, lesson: LESSON, evidence: [evidence], confidence: 'medium', why: 'Seen once.', scope: { paths: ['store/**'], terms: ['rename'] } },
    });

const run_named = (name: string) => ended_run(name, QUESTION);

/** The steps of the run that lessons are handed to, in the order they start: three that the lesson fits, of which the draw holds
 *  back the last, and one it does not. S5 starts once the lesson was reported wrong. */
const SHELVES = 'Files:\n  store/shelves.sql\n\nChange: Count each shelf.';
const STEPS = [
    { id: 'S1', title: 'Count the shelves', brief: SHELVES, lane: 'claude' },
    { id: 'S2', title: 'Name the shelves', brief: SHELVES, lane: 'codex' },
    { id: 'S3', title: 'Sort the shelves', brief: SHELVES, lane: 'claude' },
    { id: 'S4', title: 'Water the fern', brief: 'Change: Water the fern.', lane: 'claude' },
    { id: 'S5', title: 'Dust the shelves', brief: SHELVES, lane: 'codex' },
];
const LAST_DRAW = 0.9;
const LESSONS_HEAD = 'Lessons from earlier runs in this repository.';

/** `lead` starts the worker of `step`, and the session it is in. */
const spawned = async (lead: RunSession, step: string): Promise<string> => (await lead.lead<{ session: string }>('spawn', { step })).session;

/** What the session of press `count` was given to read, once it is there; no other session may be. */
async function sent(count: number): Promise<LessonPacket> {
    await eventually(`session ${count} has its packet`, async () => review_double.packets().length >= count);
    assert.equal(review_double.packets().length, count, 'one session for one press');
    return lesson_packet_schema.parse(review_double.packets().at(-1));
}

/** The session that reads `run` now, once the bridge names one. */
async function reading(run: string): Promise<string> {
    let session: string | undefined;
    await eventually(`${run} is being read`, async () => {
        const { runs } = await read_lessons<LessonRunsReply>({ runs: 'waiting' });
        session = runs.find((row) => row.run === run)?.session;
        return session !== undefined;
    });
    return session!;
}

/** Once `run` is read, or its reading failed: the page reads again at once, and not at its next poll. */
async function read_again(page: Page, run: string): Promise<void> {
    await eventually(`the reading of ${run} is over`, async () => {
        const { runs } = await read_lessons<LessonRunsReply>({ runs: 'all' });
        const state = runs.find((row) => row.run === run)?.reflection?.state;
        return state !== undefined && state !== 'running';
    });
    await come_back(page);
}

const shows = (within: Locator, text: string | RegExp): Promise<void> => within.getByText(text).first().waitFor({ timeout: UI_TIMEOUT_MS });
const press = (within: Locator, name: string): Promise<void> => within.getByRole('button', { name, exact: true }).click({ timeout: UI_TIMEOUT_MS });

/** What went wrong on `page`. Reviews are off here, and a page whose first read of that was slow asks for them once and is told
 *  so (`review-client.ts` `poll_once`): not this journey's. */
const problems = (page: Page): string[] => watch(page).problems().filter((line) => !line.includes('/reviews?limit='));

/** The section on a page that just loaded: its next read is a wait. */
async function open_lessons(page: Page): Promise<Locator> {
    await page.reload({ waitUntil: 'load' });
    const section = page.locator('.lessons');
    await section.locator('.lessons__rest').waitFor({ timeout: UI_TIMEOUT_MS });
    return section;
}

/** The card of `key`, a lesson or a run that waits, once its row is pressed. */
async function open_card(section: Locator, key: string): Promise<Locator> {
    await section.locator(`[data-item="${key}"]`).click({ timeout: UI_TIMEOUT_MS });
    const card = section.locator(`[data-card="${key}"]`);
    await card.waitFor({ timeout: UI_TIMEOUT_MS });
    return card;
}

/** The draft that reading `run` gave, as the open card. */
async function open_draft(section: Locator, run: string): Promise<Locator> {
    await read_again(section.page(), run);
    const { lessons } = await read_lessons<LessonPageReply>({ state: 'draft' });
    return open_card(section, lessons.find((lesson) => lesson.run === run)!.id);
}
/** Open a part of the card that is closed. */
const unfold = (card: Locator, name: string): Promise<void> => card.locator(`[data-fold="${name}"] > summary`).click({ timeout: UI_TIMEOUT_MS });
const words_of = (card: Locator): Promise<string> => card.locator('#lesson-card-title').innerText();

describe('a finished run teaches a lesson', () => {
    let rack: Page;
    /** The findings page, on LESSONS. */
    let page: Page;
    let off: { run: string; told: object };
    let menu: { run: string; told: object };
    let kept: LessonDetailReply;

    before(() => start_rack({ reviewer: 'double', lesson_draw: LAST_DRAW }));
    after(stop_rack);

    // Each step goes on from the one before. Once one failed, the rest fail here by its name, not after a page timeout each.
    let broken = '';
    beforeEach(() => assert.ok(!broken, `not run: "${broken}" failed before it`));
    afterEach((step) => {
        if (!step.passed) broken ||= step.name;
    });

    test('with the feature off a run ends, and the rack counts nothing and asks nothing', async (t) => {
        rack = await open_rack();
        const asked: string[] = [];
        rack.on('request', (request) => asked.push(new URL(request.url()).pathname));
        const of_lessons = (): string[] => asked.filter((path) => path.startsWith('/lessons'));
        await rack.reload({ waitUntil: 'domcontentloaded' });
        // The first worker reaches the bridge before its pane resolves, then before its session is live.
        const send = globalThis.fetch;
        const attempts: string[] = [];
        const delayed = t.mock.method(globalThis, 'fetch', (input: URL, init: RequestInit) => {
            if (input.pathname === '/lead/brief' || input.pathname === '/lead/ask') {
                attempts.push(input.pathname);
                if (attempts.length <= 2) {
                    const body = attempts.length === 1 ? init.body : JSON.stringify({ session: 'pending' });
                    return send(input, { ...init, headers: { 'Content-Type': 'application/json' }, body });
                }
            }
            return send(input, init);
        });
        off = await run_named('early');
        delayed.mock.restore();
        assert.deepEqual(attempts.filter((path) => path === '/lead/ask'), ['/lead/ask'], 'the question is sent only once');
        await eventually('the page read the switches', async () => asked.includes('/features'));
        assert.deepEqual([of_lessons(), await rack.locator('.review-counts').count()], [[], 0]);
        await assert.rejects(read_lessons(), /503/);
        await set_feature('lead_lessons', true);
        await rack.reload({ waitUntil: 'domcontentloaded' });
        await shows(rack.locator('.review-counts'), 'Nothing waits for you. Findings are off.');
        assert.deepEqual(new Set(of_lessons()), new Set(['/lessons/counts']), 'the rack asks for the counts alone');
    });

    test('a run that ended after it is counted, and its count opens it; one that ended before is not there', async () => {
        menu = await run_named('menu');
        assert.deepEqual(menu.told, off.told, 'a run ends the same');
        await rack.reload({ waitUntil: 'domcontentloaded' }); // its next read is a wait of 15 seconds
        page = await open_from_count(await waiting_count(rack, 'runs', '1 run waits for a reflection'));
        assert.deepEqual(problems(rack), []);
        await rack.close();
        const section = await open_lessons(page);
        await shows(section, 'The menu run');
        await shows(section.locator('.lessons__path'), 'reads a finished run');
        assert.deepEqual(await section.locator('[data-item]').evaluateAll((all) => all.map((one) => one.getAttribute('data-item'))), [menu.run]);
        assert.deepEqual(review_double.packets(), [], 'nothing is read until the operator presses');
    });

    test('REFLECT reads it, and its draft is on the page with the evidence it rests on, as text', async () => {
        const section = page.locator('.lessons');
        review_double.hold(true);
        await press(section, 'REFLECT');
        const packet = await sent(1);
        assert.deepEqual([packet.run, packet.known], [menu.run, []]);
        const asked = packet.evidence.find((item) => item.kind === 'question')!;
        assert.ok(asked.text.includes(QUESTION));
        const session = await reading(menu.run);
        await shows(section.locator(`[data-work="${menu.run}"]`), `Being read in ${session}`);
        review_double.answers(drafts(asked.id));
        review_double.hold(false);
        await read_again(page, menu.run);
        const card = section.locator('[data-stage="draft"]'); // it is all that waits, so it is the card
        await card.waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual([await card.locator('#lesson-card-cue').innerText(), await words_of(card)], [`When ${CUE}`, LESSON], 'drawn as text');
        await unfold(card, 'evidence');
        await shows(section, `${asked.id} · question · S1 · the lesson rests on it`);
        await shows(section, QUESTION);
        assert.equal(await section.locator('img, a').count(), 0);
    });

    test('edited and kept, it outlives a restart of the bridge', async () => {
        const section = page.locator('.lessons');
        await press(section, 'EDIT');
        await section.getByLabel('Do this').fill(EDITED);
        await press(section, 'KEEP AS EDITED');
        await shows(section.locator('.lessons__told'), `Kept: When ${CUE}`);
        const { lessons } = await read_lessons<LessonPageReply>({ state: 'kept' });
        assert.deepEqual(lessons.map(({ run, cue, lesson, rev }) => [run, cue, lesson, rev]), [[menu.run, CUE, EDITED, 2]]);
        kept = await read_lessons<LessonDetailReply>({ id: lessons[0]!.id });
        assert.deepEqual(problems(page), []);
        await page.close(); // what a page says of a bridge that is down is not this journey's

        await restart_bridge();
        assert.deepEqual(await read_lessons<LessonDetailReply>({ id: kept.lesson!.id }), kept);
        page = await open_page(`${FINDINGS_PAGE}#lessons`);
        const again = page.locator(`[data-card="${kept.lesson!.id}"]`);
        await shows(again, /^(59|60) days left$/); // 60 within the second it was kept in
        assert.deepEqual([await again.getAttribute('data-stage'), await words_of(again)], ['kept', EDITED]);
        await unfold(again, 'history');
        await shows(again, /^r2 · Draft → Kept/);
        assert.equal(review_double.packets().length, 1, 'a restart reads nothing again');
    });

    test('a reading that fails says why and waits, and the draft of the next one is dropped', async () => {
        const { run, told } = await run_named('pantry');
        assert.deepEqual(told, off.told);
        const section = await open_lessons(page);
        await open_card(section, run);
        const nowhere = drafts('e999');
        review_double.answers(nowhere);
        await press(section, 'REFLECT');
        const packet = await sent(2);
        assert.deepEqual([packet.run, packet.known.map(({ id, lesson }) => [id, lesson])], [run, [[kept.lesson!.id, EDITED]]], 'it hears what was kept');
        assert.ok(lesson_answer_issue(packet, nowhere), 'the answer cites evidence that is not there');
        const session = await reading(run);
        const refused = await worker_brief(session);
        assert.ok(refused.status !== 0 && refused.said.includes('evidence'), refused.said);
        assert.equal((await reading(run)), session, 'a refused answer ends nothing');
        await close_session(session);
        await read_again(page, run);
        const failed = await open_card(section, run);
        await shows(failed, 'Not read: its session closed before it answered');
        await shows(failed, 'Press REFLECT to try again.');
        review_double.answers(drafts('e1'));
        await press(section, 'REFLECT');
        await sent(3);
        const card = await open_draft(section, run);
        await card.locator('[data-act="drop"]').click({ timeout: UI_TIMEOUT_MS });
        await card.locator('[data-field="reason"]').fill('It says what the first one says.');
        await press(card, 'DROP LESSON');
        await shows(section.locator('.lessons__told'), `Dropped: When ${CUE}`);
    });

    test('read in a second window, a run that teaches nothing gives none, in the model’s words', async () => {
        const { run } = await run_named('spice');
        review_double.answers(null);
        const findings = await open_page(`${FINDINGS_PAGE}#lessons`);
        const section = findings.locator('.lessons');
        await open_card(section, run);
        assert.equal(review_double.packets().length, 3, 'it opens by itself, and reads no run by itself');
        await press(section, 'REFLECT');
        await sent(4);
        await read_again(findings, run);
        await section.locator('[data-fold="runs"] > summary').click({ timeout: UI_TIMEOUT_MS });
        await section.locator(`[data-run="${run}"]`, { hasText: 'No lesson: nothing new' }).click({ timeout: UI_TIMEOUT_MS });
        await shows(section.locator(`[data-card="${run}"]`), 'A test double looked and found nothing new');
        const { runs } = await read_lessons<LessonRunsReply>({ runs: 'all' });
        assert.deepEqual(runs.map(({ reflection }) => [reflection!.attempt, reflection!.state]), [[1, 'none'], [2, 'lesson'], [1, 'lesson']]);
        const { lessons } = await read_lessons<LessonPageReply>();
        assert.deepEqual(lessons.map(({ state }) => state), ['dropped', 'kept']);
        assert.deepEqual([...problems(page), ...problems(findings)], []);
        await findings.close();
    });

    let lead: RunSession;
    let workers: string[];
    const lesson_line = (): string => `  ${kept.lesson!.id} When ${CUE}: ${EDITED}\n`;

    test('it reaches a Claude and a Codex worker spawned before a restart, and not the step that goes without', async () => {
        origin_repository();
        lead = await launched_lead('shelves');
        const { run } = await lead.lead<{ run: string }>('start', { title: 'The shelves run', plan_text: '# shelves' });
        await lead.lead('step', { steps: STEPS });
        review_double.hold(true); // no worker draws its input yet, so no first line is typed
        workers = [await spawned(lead, 'S1'), await spawned(lead, 'S2'), await spawned(lead, 'S3')];
        await page.close();
        await restart_bridge();
        assert.deepEqual(workers.map(has_brief), [false, false, false]);
        review_double.hold(false);
        const briefs = await Promise.all(workers.map(worker_brief));
        assert.deepEqual(briefs.map(({ cli, command, status }) => [cli, command, status]), [
            ['claude', 'tldrack lead brief', 0],
            ['codex', 'tldrack lead brief', 0],
            ['claude', 'tldrack lead brief', 0],
        ]);
        briefs.forEach(({ said }, at) => assert.ok(said.includes(`${run} · The shelves run · your step S${at + 1} (change)`), said));
        assert.deepEqual(briefs.map(({ said }) => [said.includes(LESSONS_HEAD), said.includes(lesson_line())]), [[true, true], [true, true], [false, false]]);
        assert.ok(!briefs[2]!.said.includes(kept.lesson!.id), 'nor is it named to the step that goes without');

        page = await open_page(`${FINDINGS_PAGE}#lessons`);
        const section = page.locator(`[data-card="${kept.lesson!.id}"]`);
        await unfold(section, 'given');
        await shows(section.locator('[data-arm="given"]'), /S1/);
        await shows(section.locator('[data-arm="given"]'), /S2/);
        await shows(section.locator('[data-arm="held_out"]'), /S3/);
    });

    test('reported wrong by the Codex worker, it is given to no later step', async () => {
        const id = kept.lesson!.id;
        const reported = await run_in_pane(workers[1]!, ['lead', 'lesson', id, '--wrong', 'The view is gone.']);
        assert.equal(reported.status, 0, reported.stderr);
        const { lesson } = await read_lessons<LessonDetailReply>({ id });
        assert.deepEqual([lesson!.state, lesson!.wrong!.step, lesson!.wrong!.reason], ['paused', 'S2', 'The view is gone.']);
        await close_session(workers[1]!); // three workers at once is the most a run has
        await close_session(workers[2]!);
        const later = [await spawned(lead, 'S4'), await spawned(lead, 'S5')];
        const briefs = await Promise.all(later.map(worker_brief));
        assert.deepEqual(briefs.map(({ cli, status, said }) => [cli, status, said.includes(LESSONS_HEAD)]), [['claude', 0, false], ['codex', 0, false]]);
        const { given, held_out } = await read_lessons<LessonDetailReply>({ id });
        assert.deepEqual([given, held_out], [2, 1], 'and neither was stored as one that had it');
    });

    test('with the feature off, the worker that had it reads its brief without it', async () => {
        const read = async (): Promise<string> => (await run_in_pane(workers[0]!, ['lead', 'brief'])).stdout;
        const on = await read();
        // Before the switch: LESSONS is open and polls until the page rereads it, and each of those polls is rightly a 503.
        assert.deepEqual(problems(page), []);
        await set_feature('lead_lessons', false);
        const without = await read();
        const at = on.indexOf(LESSONS_HEAD);
        assert.ok(at > 0 && on.includes(lesson_line()), 'a paused lesson stays with the step that has it');
        assert.equal(without, on.slice(0, at) + on.slice(on.indexOf(lesson_line()) + lesson_line().length + 1));
    });

    test('FIX starts one agent that turns it into code, and with its pull request the lesson is fixed', async () => {
        const id = kept.lesson!.id;
        await page.close();
        await set_feature('lead_lessons', true);
        await set_feature('shared_memory', true);
        page = await open_page(`${FINDINGS_PAGE}#lessons`);
        const section = page.locator('.lessons');
        const card = section.locator(`[data-card="${id}"]`);
        await shows(card, 'The view is gone.');
        await card.locator('[data-act="fix"]').click({ timeout: UI_TIMEOUT_MS });
        const start = section.locator('[data-act="start-fixes"]');
        await eventually('START can be pressed', async () => start.isEnabled());
        const before = briefed_sessions();
        await start.click({ timeout: UI_TIMEOUT_MS });
        await shows(section, /^1 fix job queued\./);
        await shows(section.locator(`[data-work="${id}"]`), 'Working');
        const session = await eventually('the job has a session', async () => {
            const { jobs } = await bridge_json<{ jobs: { subject: string; session: { name: string } | null }[] }>('/fixes');
            return jobs.find(({ subject }) => subject === id)?.session?.name;
        }, { timeout_ms: START_MS });
        const brief = await worker_brief(session);
        assert.deepEqual([brief.status, brief.said.includes(EDITED), before.includes(session)], [0, true, false], brief.said);
        const { status, stderr } = await run_in_pane(session, ['fix', 'ready', '--pr', PULL]);
        assert.equal(status, 0, stderr);
        await shows(card, 'Ready for you');
        const { lesson } = await read_lessons<LessonDetailReply>({ id });
        assert.deepEqual([lesson!.state, lesson!.claim?.link, lesson!.applied], ['paused', PULL, null], 'a claim settles nothing');

        const mark = card.locator('[data-act="mark"]');
        await eventually('it can be marked', async () => mark.isEnabled());
        await mark.click({ timeout: UI_TIMEOUT_MS });
        await card.locator('[data-act="mark"]', { hasText: 'PRESS AGAIN' }).click({ timeout: UI_TIMEOUT_MS });
        await shows(section.locator('.lessons__told'), `Fixed: When ${CUE}`);
        await section.locator('[data-view="history"]').click({ timeout: UI_TIMEOUT_MS });
        await section.getByLabel('Search lessons and runs').fill('same commit');
        await section.locator('.queue__row', { hasText: 'Fixed' }).click({ timeout: UI_TIMEOUT_MS });
        assert.equal(await card.getByRole('link', { name: 'example/shop#12' }).getAttribute('href'), PULL);
        assert.equal((await read_lessons<LessonDetailReply>({ id })).lesson!.applied?.link, PULL);
        assert.deepEqual(problems(page), []);
    });
});
