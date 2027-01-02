/**
 * A check that the operator approved goes to a plan step, a LEAD run delivers that step with two workers, and the morning view has what they found
 * beside the question. Nothing of it answers until the operator reads it against the case, both answers stay when they disagree, and the idea is
 * as open as it was. The run, its workers, the note and the readings are the rack's own.
 *
 * Planted break: have `_role` in `bridge/tldrack/project_map/followup.py` take an unread report for a delivery, and no result waits to be read.
 */
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { MAP_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, close_step, launched_lead, open_page, run_in_pane, set_feature, spawned_worker, start_rack, stop_rack, watch,
} from './harness.ts';
import { around_the_map, ask_map, bell_question, enroll_project, fits_a_phone, measuring_session, open_step, plan_file, serve_map } from './map-desk.ts';

const NOTE = 'Ring the bell once with one queued.\nStop when one ring takes longer than a second.';
const ASKED = 'Does a shorter queue ring in time?';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

test('what two workers found comes back to the question, and only the operator makes it an answer', async () => {
    await serve_map();
    await set_feature('shared_memory', true);
    await set_feature('adversarial_review', true);
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await enroll_project(page);
    const project = (await ask_map(page, { op: 'projects' })).projects[0].id;
    await measuring_session('scribe');
    const { path, key: plan } = await plan_file('scribe');
    const step = open_step(path);
    const { goal, late } = await bell_question(page, project, plan, step);
    const { questions } = await ask_map(page, { op: 'next_questions', project, goal: goal.id });
    const question = { id: questions[0].id, kind: questions[0].kind, ref: questions[0].at_stake.ref };
    const of = { project, goal: goal.id, question, target: { plan, step }, text: NOTE };

    await page.getByLabel('Project', { exact: true }).selectOption(project);
    const open_recap = page.getByText('Open project recap');
    const recap = page.getByRole('region', { name: 'Project recap' });
    const came = recap.getByRole('region', { name: 'What came of an approved check' });
    if (await open_recap.count()) await open_recap.tap();
    await recap.getByText('Refresh recap').waitFor();
    assert.equal(await came.count(), 0, 'nothing was approved');

    const { key } = await ask_map(page, { op: 'preview_followup', ...of });
    await ask_map(page, { op: 'approve_text', press: 'press-note', key, ...of });
    const noted = await run_in_pane('scribe', ['plan', 'note', '--handoff', key]);
    assert.equal(noted.status, 0, noted.stderr);
    const refresh = recap.getByRole('button', { name: 'Refresh recap' });
    await refresh.tap();
    await came.getByText('No run of this is known yet').waitFor();
    await came.getByText('Where the text went').tap();
    await came.getByText('No LEAD run delivers its step yet.').waitFor();

    const lead = await launched_lead('ringer');
    const { run } = await lead.lead<{ run: string }>('start', { title: 'The bell run', plan_text: '# Bells', plan_path: path });
    await lead.lead('step', { steps: [
        { id: 'S1', title: 'Ring on a phone', brief: NOTE, kind: 'report', plan_step: step },
        { id: 'S2', title: `${step} Ring on a train`, brief: NOTE, kind: 'report' },
    ] });
    for (const [id, text] of [['S1', 'It rang in half a second.'], ['S2', 'It rang after four seconds.']] as const) {
        const worker = await spawned_worker('ringer-' + id.toLowerCase(), lead, run, id);
        await worker.lead('report', { text: `# ${text}\n\n${text}\n` });
        await close_step(lead, worker, id);
    }
    await refresh.tap();
    await came.getByText('A result waits for you').waitFor();
    assert.equal(await came.locator('article.unread').count(), 2);
    assert.equal(await came.getByText(/The answer/).count(), 0, 'a run that ended is no answer');

    const before_it = await around_the_map();
    const unsure = came.locator('.work', { hasText: 'Ring on a train' });
    await unsure.getByText(/Suggested, not confirmed/).waitFor();
    await unsure.getByRole('button', { name: 'Yes, it came of this' }).press('Enter');
    await unsure.getByText(/Confirmed by you/).waitFor();
    assert.ok(await came.getByRole('status').evaluate((node) => document.activeElement === node));

    await came.locator('article', { hasText: 'Ring on a phone' }).getByText('Read its source').press('Enter');
    await page.getByRole('dialog').getByText('It rang in half a second.').first().waitFor();
    await page.keyboard.press('Escape');

    const { trail } = await ask_map(page, { op: 'trace_followup', project });
    for (const [title, verdict] of [['Ring on a phone', 'supports'], ['Ring on a train', 'contradicts']] as const) {
        const { ref } = trail.results.find((each: any) => each.title.includes(title));
        const reading = { ref, if_read: 0, verdict, reason: title + ' was timed once', conditions: 'Phone, three queued' };
        await ask_map(page, { op: 'read_case', project, press: 'came-' + verdict, goal: goal.id, goal_rev: goal.rev, case: goal.cases[0].id, ...reading });
        await refresh.tap();
        await came.getByText(verdict === 'supports' ? 'The answer supports this case' : 'Results disagree').waitFor();
    }
    await came.getByText('2 different sessions stand behind it.').waitFor();
    await came.locator('.asked', { hasText: ASKED }).waitFor();
    await came.getByText(/still open\. Only you settle it/).waitFor();
    await came.getByText('The reasoning as you approved it').press('Enter');
    assert.equal(await came.locator('pre').innerText(), NOTE);
    await came.getByRole('button', { name: 'Late bell' }).first().waitFor();
    await fits_a_phone(page, came);
    for (const colorScheme of process.env.SHOTS ? (['light', 'dark'] as const) : []) {
        await page.emulateMedia({ colorScheme });
        for (const width of [390, 1200]) {
            await page.setViewportSize({ width, height: 900 });
            await came.screenshot({ path: join(process.env.SHOTS!, `followup-${colorScheme}-${width}.png`) });
        }
        await page.setViewportSize({ width: 390, height: 844 });
    }

    const kept = await ask_map(page, { op: 'trace_followup', project });
    await came.getByRole('button', { name: 'Open the goal and its cases' }).tap();
    const goals = page.getByRole('region', { name: 'Roadmap' }).locator('select', { hasText: 'Ring in time' });
    await goals.waitFor();
    assert.equal(await goals.inputValue(), goal.id);
    await page.goBack();
    await came.locator('article.answer').getByRole('button', { name: /Ring on a phone/ }).press('Enter');
    await page.getByText('Trace result →').first().waitFor();
    await page.goBack();
    await came.getByText('Results disagree').waitFor();
    assert.deepEqual(await ask_map(page, { op: 'trace_followup', project }), { ...kept, read_at: (await ask_map(page, { op: 'trace_followup', project })).read_at });
    assert.deepEqual(await around_the_map(), before_it, 'following it starts nothing');

    const url = page.url().split('&')[0]!;
    for (const reading of ['&record=' + late + '&reading=1', '&pilot=1']) {
        await page.goto(url + reading);
        await page.reload();
        await page.locator('main').getByRole('region').first().waitFor();
        assert.equal(await page.getByText('What came of a check you approved').count(), 0, 'a measured reading has nothing new');
    }
    assert.deepEqual(watch(page).problems(), []);
    await page.close();
});
