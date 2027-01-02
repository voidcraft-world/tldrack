/**
 * The operator carries two approved texts on. One goes to a plan step by the command that the page shows, run in a session's own shell: the
 * plan's file has it once, and a second run adds nothing. The other waits in NEW PLAN's box. The page itself writes and starts nothing.
 *
 * Planted break: have `add_approved` skip its look for the line, and the second run is refused instead of finding the note.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { after, before, test } from 'node:test';
import type { Page } from 'playwright';
import { MAP_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, open_page, run_in_pane, set_feature, start_rack, stop_rack, watch } from './harness.ts';
import { around_the_map, ask_map, bell_question, enroll_project, fits_a_phone, measuring_session, open_step, plan_file, serve_map, steps_of, open_map_tools } from './map-desk.ts';

const NOTE = 'Ring the bell once with one queued.\nStop when one ring takes longer than a second.';
const BRIEF = 'Plan a shorter queue.\nIt has to ring in time on a phone.';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

async function fits(page: Page) {
    const section = page.getByRole('region', { name: 'Hand this text on' });
    await fits_a_phone(page, section);
    return section;
}

test('an approved note reaches its step once, by the operator’s own command, and a draft changes nothing', async () => {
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
    const { goal } = await bell_question(page, project, plan, step);
    const { questions } = await ask_map(page, { op: 'next_questions', project, goal: goal.id });
    const question = { id: questions[0].id, kind: questions[0].kind, ref: questions[0].at_stake.ref };
    for (const [target, text] of [[{ plan, step }, NOTE], [null, BRIEF]] as const) {
        const of = { project, goal: goal.id, question, target, text };
        const { key } = await ask_map(page, { op: 'preview_followup', ...of });
        await ask_map(page, { op: 'approve_text', press: target ? 'press-note' : 'press-brief', key, ...of });
    }
    const before_it = await around_the_map();
    const was = readFileSync(path, 'utf8');

    await page.getByLabel('Project', { exact: true }).selectOption(project);
    await open_map_tools(page);
    await page.getByRole('button', { name: /GOAL CASES/ }).tap();
    const panel = page.getByRole('region', { name: 'Roadmap' });
    await panel.getByText('Compare next checks').tap();
    await panel.getByRole('button', { name: 'Texts to hand on' }).tap();
    const opener = panel.getByRole('button', { name: 'Add to the step…' });
    await opener.press('Enter');
    const section = await fits(page);
    await section.getByText(/Late bell/).waitFor();
    assert.equal(await section.locator('pre').innerText(), NOTE);
    const command = (await section.locator('code').innerText()).trim();
    assert.match(command, /^tldrack plan note --handoff sha256:[0-9a-f]{64}$/);
    await section.getByRole('button', { name: 'Check again' }).press('Enter');
    await section.getByText('Checked just now.').waitFor();
    assert.deepEqual(await around_the_map(), before_it);
    assert.equal(readFileSync(path, 'utf8'), was);

    const args = command.split(' ').slice(1);
    const first = await run_in_pane('scribe', args);
    assert.equal(first.status, 0, first.stderr);
    assert.match(first.stdout, new RegExp(`^noted on ${step} in `));
    const again = await run_in_pane('scribe', args);
    assert.match(again.stdout, new RegExp(`^already noted on ${step} in `));
    const noted = (found: any[]) => found.filter(({ notes }) => notes?.includes('Ring the bell once'));
    for (const steps of [steps_of(path), (await around_the_map()).plans[0].steps]) {
        assert.deepEqual(noted(steps).map(({ id }) => id), [step]);
        assert.equal(noted(steps)[0].notes.split('Ring the bell once').length, 2);
        assert.equal(noted(steps)[0].state, 'todo');
    }
    assert.deepEqual((await around_the_map()).sessions, before_it.sessions);
    await section.getByRole('button', { name: 'Check again' }).tap();
    await section.getByText(`Step ${step} has this note.`).waitFor();
    assert.equal(await section.locator('code').count(), 0);
    await panel.getByText('Its step has this note.').waitFor();

    await panel.getByRole('button', { name: 'Start a plan…' }).tap();
    await fits(page);
    const settled = await around_the_map();
    await section.getByRole('button', { name: 'Open in NEW PLAN' }).press('Enter');
    const box = page.getByRole('textbox', { name: 'What should it plan?' });
    await box.waitFor();
    assert.equal(await box.inputValue(), BRIEF);
    await box.fill(BRIEF + ' Ask me first.');
    assert.deepEqual(await around_the_map(), settled);
    await page.reload();
    await page.getByRole('button', { name: /NEW PLAN/ }).waitFor();
    assert.equal(await box.count(), 0);
    assert.deepEqual(watch(page).problems(), []);
    await page.close();
});
