/**
 * Journey: a finished LEAD run teaches one lesson, from the switch to a KEEP that a restart does not lose. With the feature
 * off the page draws no section and asks no `/lessons` route, and a run ends in the same words as with it on. Then a run ends,
 * waits, is read while the page says so, and drafts a lesson that the operator edits and keeps. The bridge restarts, and the
 * lesson is there as it was kept. The next run's first reading fails with its reason, its second drafts a lesson that is
 * dropped, and a third run teaches nothing.
 *
 * THE REFLECTOR IS A DOUBLE (`scripts/review_double.py`), and so are the launch and the spawn (`lead_double.py` says what they
 * leave out). Every route, the packet, the launch, the answer's check and the store are the bridge's own. It proves the path,
 * and says nothing of whether a model would find a lesson worth keeping. Each way an attempt can fail, and the races:
 * `bridge/tests/test_lesson_routes.py`. Every state of the section: `ui/tests/components/lessons.spec.ts`.
 *
 * Planted breaks: `enabled: () => true` in `switched-section.ts` fails this at "asks nothing"; `v-html` for the lesson's words in
 * `LessonsBar.vue` fails it at "drawn as text"; `UPDATE lessons SET state = 'retired'` in `recover` of
 * `bridge/tldrack/lessons/service.py` fails it at the restart. The store refuses a break that deletes a lesson.
 */
import assert from 'node:assert/strict';
import { after, afterEach, before, beforeEach, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import {
    lesson_answer_issue, lesson_answer_schema, lesson_packet_schema, type LessonAnswer, type LessonDetailReply, type LessonPacket, type LessonPageReply,
    type LessonRunsReply,
} from '@tldrack/schemas/lessons.ts';
import {
    UI_TIMEOUT_MS, close_step, eventually, launched_lead, open_rack, read_lessons, restart_bridge, review_double, set_feature, spawned_worker,
    start_rack, stop_rack, watch,
} from './harness.ts';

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

/** An invented run of one report step, from its launch to its end: its id, and what its lead was told at the end. The worker's
 *  question is what makes it worth a call: a run with no question, correction or failing check ends as `none` without one. */
async function ended_run(name: string): Promise<{ run: string; told: object }> {
    const lead = await launched_lead(name);
    const { run } = await lead.lead<{ run: string }>('start', { title: `The ${name} run`, plan_text: `# ${name}\n\nRename the column.` });
    await lead.lead('step', { steps: [{ id: 'S1', title: 'Who reads the column', brief: 'List what reads it.', kind: 'report' }] });
    const worker = await spawned_worker(`${name}-s1`, lead, run, 'S1');
    const { question } = await worker.lead<{ question: string }>('ask', { text: QUESTION, blocking: false, assume: 'I list it' });
    await lead.lead('tell', { step: 'S1', question, text: 'Yes, in the same commit.' });
    await worker.lead('report', { text: '# Found\n\nThe weekly menu reads it.\n' });
    await close_step(lead, worker, 'S1');
    const { run: ended, ...told } = await lead.lead<{ run: string }>('end');
    assert.equal(ended, run);
    return { run, told };
}

/** What the client of launch `count` was sent, once it is there; no other launch may be. */
async function sent(count: number): Promise<LessonPacket> {
    await eventually(`launch ${count} has its packet`, async () => review_double.packets().length >= count);
    assert.equal(review_double.packets().length, count, 'one call for one press');
    return lesson_packet_schema.parse(review_double.packets().at(-1));
}

const shows = (within: Locator, text: string | RegExp): Promise<void> => within.getByText(text).first().waitFor({ timeout: UI_TIMEOUT_MS });
const press = (within: Locator, name: string): Promise<void> => within.getByRole('button', { name, exact: true }).click({ timeout: UI_TIMEOUT_MS });

/** What went wrong on `page`. Reviews are off here, and a page whose first read of that was slow asks for them once and is told
 *  so (`review-client.ts` `poll_once`): not this journey's. */
const problems = (page: Page): string[] => watch(page).problems().filter((line) => !line.includes('/reviews?limit='));

/** The section, opened on a page that just loaded: its folded counts are a wait of 15 seconds. */
async function open_lessons(page: Page, head: RegExp): Promise<Locator> {
    await page.reload({ waitUntil: 'load' });
    const section = page.locator('.lessons');
    await section.locator('.lessons__head', { hasText: head }).click({ timeout: UI_TIMEOUT_MS });
    return section;
}

/** From a press on REFLECT to the draft it gave, open. */
async function open_draft(section: Locator): Promise<void> {
    await press(section, 'SEE HOW IT GOES');
    await section.getByRole('button', { name: 'OPEN LESSON' }).first().click({ timeout: UI_TIMEOUT_MS });
    await shows(section, /^Draft · L-/);
}

describe('a finished run teaches a lesson', () => {
    let page: Page;
    let off: { run: string; told: object };
    let menu: { run: string; told: object };
    let kept: LessonDetailReply;

    before(() => start_rack({ reviewer: 'double' }));
    after(stop_rack);

    // Each step goes on from the one before. Once one failed, the rest fail here by its name, not after a page timeout each.
    let broken = '';
    beforeEach(() => assert.ok(!broken, `not run: "${broken}" failed before it`));
    afterEach((step) => {
        if (!step.passed) broken ||= step.name;
    });

    test('with the feature off a run ends, and the page draws no section and asks nothing', async () => {
        page = await open_rack();
        const asked: string[] = [];
        page.on('request', (request) => asked.push(new URL(request.url()).pathname));
        const of_lessons = (): string[] => asked.filter((path) => path.startsWith('/lessons'));
        await page.reload({ waitUntil: 'load' });
        off = await ended_run('early');
        await eventually('the page read the switches', async () => asked.includes('/features'));
        assert.deepEqual([of_lessons(), await page.locator('.lessons').count()], [[], 0]);
        await assert.rejects(read_lessons(), /503/);
        await set_feature('lead_lessons', true);
        await page.reload({ waitUntil: 'load' });
        await page.locator('.lessons__head', { hasText: 'nothing to decide' }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual(new Set(of_lessons()), new Set(['/lessons/counts']), 'folded, it asks for the counts alone');
    });

    test('a run that ended after it waits, and one that ended before is not there', async () => {
        menu = await ended_run('menu');
        assert.deepEqual(menu.told, off.told, 'a run ends the same');
        const section = await open_lessons(page, /1 run waiting/);
        await shows(section, 'Not read yet');
        assert.deepEqual(await section.locator('[data-run]').evaluateAll((rows) => rows.map((row) => row.getAttribute('data-run'))), [menu.run]);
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
        await press(section, 'SEE HOW IT GOES');
        await shows(section, 'Reading the run…');
        review_double.answers(drafts(asked.id));
        review_double.hold(false);
        await section.getByRole('button', { name: 'OPEN LESSON' }).click({ timeout: UI_TIMEOUT_MS });
        await shows(section, /^Draft · L-/);
        await shows(section, `When ${CUE}:`);
        assert.equal(await section.locator('.lessons__words').innerText(), LESSON, 'drawn as text');
        await shows(section, `${asked.id} · question · S1 · the lesson rests on it`);
        await shows(section, QUESTION);
        assert.equal(await section.locator('img, a').count(), 0);
    });

    test('edited and kept, it outlives a restart of the bridge', async () => {
        const section = page.locator('.lessons');
        await press(section, 'EDIT');
        await section.getByLabel('Do this').fill(EDITED);
        await press(section, 'keep LESSON');
        await shows(section, 'Recorded: Kept.');
        const { lessons } = await read_lessons<LessonPageReply>({ state: 'kept' });
        assert.deepEqual(lessons.map(({ run, cue, lesson, rev }) => [run, cue, lesson, rev]), [[menu.run, CUE, EDITED, 2]]);
        kept = await read_lessons<LessonDetailReply>({ id: lessons[0]!.id });
        assert.deepEqual(problems(page), []);
        await page.close(); // what a page says of a bridge that is down is not this journey's

        await restart_bridge();
        assert.deepEqual(await read_lessons<LessonDetailReply>({ id: kept.lesson!.id }), kept);
        page = await open_rack();
        const again = await open_lessons(page, /nothing to decide/);
        await again.locator('.lessons__tab', { hasText: 'Kept' }).click({ timeout: UI_TIMEOUT_MS });
        await again.locator(`[data-lesson="${kept.lesson!.id}"]`).click({ timeout: UI_TIMEOUT_MS });
        await shows(again, /^Kept · 59 days left · L-/);
        assert.equal(await again.locator('.lessons__words').innerText(), EDITED);
        await shows(again, /^r2 · Draft → Kept/);
        assert.equal(review_double.packets().length, 1, 'a restart reads nothing again');
    });

    test('a reading that fails says why and waits, and the draft of the next one is dropped', async () => {
        const { run, told } = await ended_run('pantry');
        assert.deepEqual(told, off.told);
        const section = await open_lessons(page, /1 run waiting/);
        const nowhere = drafts('e999');
        review_double.answers(nowhere);
        await press(section, 'REFLECT');
        const packet = await sent(2);
        assert.deepEqual([packet.run, packet.known.map(({ id, lesson }) => [id, lesson])], [run, [[kept.lesson!.id, EDITED]]], 'it hears what was kept');
        assert.ok(lesson_answer_issue(packet, nowhere), 'the answer cites evidence that is not there');
        await shows(section.locator(`[data-run="${run}"]`), 'Not read: the answer failed a check, and nothing of it was kept');
        await shows(section.locator(`[data-run="${run}"]`), 'Press REFLECT to try again.');
        review_double.answers(drafts('e1'));
        await press(section, 'REFLECT');
        await sent(3);
        await open_draft(section);
        await section.locator('[data-act="drop"]').click({ timeout: UI_TIMEOUT_MS });
        await section.locator('.lessons__input').fill('It says what the first one says.');
        await press(section, 'drop LESSON');
        await shows(section, 'Recorded: Dropped.');
    });

    test('a run that teaches nothing gives none, in the model’s words', async () => {
        const { run } = await ended_run('spice');
        review_double.answers(null);
        const section = await open_lessons(page, /1 run waiting/);
        await press(section, 'REFLECT');
        await sent(4);
        await press(section, 'SEE HOW IT GOES');
        const row = section.locator(`[data-run="${run}"]`);
        await shows(row, 'No lesson: nothing new');
        await shows(row, 'A test double looked and found nothing new');
        const { runs } = await read_lessons<LessonRunsReply>({ runs: 'all' });
        assert.deepEqual(runs.map(({ reflection }) => [reflection!.attempt, reflection!.state]), [[1, 'none'], [2, 'lesson'], [1, 'lesson']]);
        const { lessons } = await read_lessons<LessonPageReply>();
        assert.deepEqual(lessons.map(({ state }) => state), ['dropped', 'kept']);
        assert.deepEqual(problems(page), []);
    });
});
