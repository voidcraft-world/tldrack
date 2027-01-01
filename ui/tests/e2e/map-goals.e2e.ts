/** A question and a separately reported defect keep separate decisions. */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { FINDINGS_PAGE, MAP_PAGE } from '../../src/config/pages.ts';
import { idea_hash } from '../../src/project-map/address.ts';
import {
    UI_TIMEOUT_MS, come_back, eventually, launched_lead, open_page, origin_repository, post_from_pane,
    read_findings, set_feature, snapshot, spawned_worker, start_rack, stop_rack,
} from './harness.ts';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

test('a parked question stays parked through resolution and reopening of its linked finding', async () => {
    origin_repository();
    await set_feature('project_map', true);
    await set_feature('shared_memory', true);
    const map = await open_page(MAP_PAGE);
    map.setDefaultTimeout(UI_TIMEOUT_MS);
    await map.getByText('Manage projects').click();
    await map.getByLabel('Repository').selectOption({ index: 1 });
    await map.getByText('Enroll repository').click();
    await map.getByText('Choose a project to see its indexed runs.').waitFor();
    const project = (await map.getByLabel('Project', { exact: true }).locator('option').nth(1).getAttribute('value'))!;
    await map.close();

    const lead = await launched_lead('folds');
    const { run } = await lead.lead<{ run: string }>('start', { title: 'Paper boats', plan_text: '# Boats\n\nTry a new fold.' });
    await lead.lead('step', { steps: [{ id: 'S1', title: 'Test folds', brief: 'Float two boats.', kind: 'report' }] });
    const worker = await spawned_worker('folds-s1', lead, run, 'S1');
    await eventually('the rack recognises the worker', async () =>
        (await snapshot()).sessions.some((row) => row.session === worker.session && !!row.worker));
    const [draft] = await post_from_pane<{idea: {id: string}}>(worker.session, '/map', [{
        op: 'propose', project, press: 'fold-press-1', title: 'Would wax help?', detail: null, test: null, owner: null,
        scope: null, origin: null, revisit: null, evidence: [],
    }]);
    const address = FINDINGS_PAGE + idea_hash(project, draft!.idea.id);
    const page = await open_page(address, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await page.setViewportSize({ width: 390, height: 844 });
    const save = page.getByRole('button', { name: 'Save', exact: true });
    const article = page.locator('.ideas article');
    await page.getByText('Accept draft').press('Enter');
    await page.getByLabel('Reason').fill('Worth checking.');
    await save.tap();
    await article.getByText('Reason · Worth checking.').waitFor();
    await article.getByText('Edit', { exact: true }).tap();
    await page.getByLabel('How to check').fill('Compare two batches.');
    await save.tap();
    await article.getByText('Check · Compare two batches.').waitFor();
    await article.getByText('Park', { exact: true }).tap();
    await page.getByLabel('Reason').fill('Need more wax.');
    await page.getByLabel('Revisit when').fill('Next delivery');
    await save.tap();
    await article.getByText('Reason · Need more wax.').waitFor();
    const open_links = article.getByText('Goals and linked defects');
    await open_links.press('Enter');
    await page.getByLabel('New goal title').fill('Keep paper boats afloat');
    await page.getByText('Save draft goal').tap();
    await page.getByText('Link question').press('Enter');
    await article.getByText('Question · parked · operator').waitFor();
    const [found] = await post_from_pane<{ id: string }>(worker.session, '/findings', [{
        submission_id: 'boat-tears', description: 'Paper tears at the seam', impact: 'The boat sinks',
        evidence: [{ text: 'Torn on both trials' }], next_check: 'Check the seam after folding',
    }]);
    const held = await read_findings({});
    await page.getByLabel('Existing finding ID').fill(found!.id);
    await page.getByText('Link finding', {exact: true}).tap();
    await article.getByText('Paper tears at the seam').waitFor();
    assert.deepEqual(await read_findings({}), held);
    for (const colorScheme of ['light', 'dark'] as const) {
        await page.emulateMedia({colorScheme});
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    for (const [decision, reason, state] of [['resolve', 'A wider seam worked.', 'resolved'], ['reopen', 'Another tear.', 'open']] as const) {
        await article.getByRole('link', { name: /Finding history/ }).tap();
        await page.locator('.pane__decide textarea').fill(reason);
        await page.locator('.pane__decide [data-act="' + decision + '"]').tap();
        await page.getByText(/Recorded: (Resolved|Open)\./).waitFor();
        await page.goto(new URL(address, page.url()).href);
        await open_links.tap();
        await article.getByText('Defect · ' + state + ' · operator').waitFor();
        await article.getByText(reason, { exact: true }).waitFor();
        await article.getByText('Question · parked · operator').waitFor();
    }
    await article.getByText('History', {exact: true}).tap();
    await article.locator('ol li').nth(3).waitFor();
    assert.equal(await article.locator('ol li').count(), 4);
    const goal_button = article.getByRole('button', { name: /Remove link to goal/ });
    const finding_button = article.getByRole('button', { name: /Remove link to Paper tears/ });
    const after = await read_findings({});
    await goal_button.press('Enter');
    await article.getByText('This question has no goal yet.').waitFor();
    await finding_button.tap();
    await article.getByText('Paper tears at the seam').waitFor({ state: 'detached' });
    await article.getByRole('combobox', { name: 'Goal' }).selectOption({ index: 1 });
    await article.getByText('Link question').tap();
    await goal_button.waitFor();
    await page.getByLabel('Existing finding ID').fill(found!.id);
    await page.getByText('Link finding', {exact: true}).tap();
    await finding_button.tap();
    await finding_button.waitFor({state: 'detached'});
    await page.getByLabel('Existing finding ID').fill(found!.id);
    await page.getByText('Link finding', {exact: true}).tap();
    await article.getByText('Another tear.', {exact: true}).waitFor();
    assert.deepEqual(await read_findings({}), after);
    assert.equal(await article.locator('ol li').count(), 4);
    await set_feature('shared_memory', false);
    await page.getByText('Reload links').tap();
    await article.getByText('Paper tears at the seam').waitFor({state: 'detached'});
    await come_back(page);
    await page.getByRole('tab', {name: 'MEMORY'}).waitFor({state: 'detached'});
    await article.getByText('Question · parked · operator').waitFor();
    assert.equal(await page.getByLabel('Existing finding ID').count(), 0);
    assert.ok(!(await article.innerText()).includes(found!.id));
    await article.getByRole('button', {name: /Remove link to unavailable record/}).tap();
    await article.getByText('Unavailable link').waitFor({ state: 'detached' });
});
