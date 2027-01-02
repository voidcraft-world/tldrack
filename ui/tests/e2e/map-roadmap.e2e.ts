/** Intent and work stay separate at a feature, at an earlier date and through an interrupted edit. */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { MAP_PAGE, FINDINGS_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, open_page, start_rack, stop_rack, watch } from './harness.ts';
import { ask_map, enroll_project, measuring_session, serve_map } from './map-desk.ts';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

test('from a feature to a contradicted case, a proposed check and back to the same period', async () => {
    await serve_map();
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await enroll_project(page);
    const project = (await ask_map(page, { op: 'projects' })).projects[0].id;
    const { features } = await ask_map(page, {
        op: 'commit_features', press: 'road-rules', project, if_version: 0, overrides: [],
        features: [{ id: 'new-1', name: 'Receipts', globs: ['endings/**'] }, { id: 'new-2', name: 'Invoices', globs: ['billing/**'] }],
    });
    const says = {
        title: 'Deliver one receipt', intent: 'Retries must not duplicate a receipt.', owner: null, revisit: null,
        features: [features[0].id], decisions: [], plans: [], exclusions: [],
        cases: [{ id: 'new-1', title: 'One receipt after retry', conditions: 'Network offline' }],
    };
    const { goals: [goal] } = await ask_map(page, { op: 'create_goal', press: 'road-intent', project, state: 'active', reason: null, says });
    const { goals: [empty] } = await ask_map(page, {
        op: 'create_goal', press: 'road-park', project, state: 'parked', reason: 'Wait for paper stock.',
        says: { ...says, title: 'Printed receipts', cases: [], intent: null },
    });
    await ask_map(page, { op: 'create_goal', press: 'road-other', project, state: 'draft', reason: null,
        says: { ...says, features: [features[1].id], title: 'Group invoices' } });
    const { idea } = await ask_map(page, {
        op: 'pin', project, press: 'road-idea', title: 'Cache the delivery ID?', test: 'Replay the same delivery twice.',
        detail: null, owner: null, scope: null, origin: null, revisit: null, evidence: [],
    });
    const of_idea = { project, idea: idea.id, if_rev: idea.rev };
    await ask_map(page, { op: 'link_idea', press: 'road-link', ...of_idea, goal: goal.id, goal_rev: goal.rev });
    await ask_map(page, { op: 'decide', press: 'road-wait', ...of_idea, decision: 'park', reason: 'One sender so far.',
        scope: null, revisit: 'A retry sends twice', evidence: [] });
    await (await measuring_session('courier'))('Delivery retry', 'Two receipts arrived.', 'Network offline');
    const trace = (await ask_map(page, { op: 'search', project, text: 'Delivery retry', known_at: null })).records[0];
    await ask_map(page, {
        op: 'read_case', project, press: 'road-read', goal: goal.id, goal_rev: goal.rev, case: goal.cases[0].id,
        ref: trace.id, if_read: 0, verdict: 'contradicts', reason: 'The retry sent a second copy.', conditions: 'Network offline',
    });

    // Supply the separate review and defect that a single sealed measurement cannot produce.
    const head = 'a'.repeat(40);
    let release!: () => void;
    const hold = new Promise<void>((resolve) => { release = resolve; });
    let pause = false;
    const requests: string[] = [];
    await page.route('**/map', async (route) => {
        const body = route.request().postDataJSON();
        requests.push(body.op);
        if (pause && body.op === 'revise_goal') {
            const response = await route.fetch();
            await hold;
            return route.fulfill({ response });
        }
        if (!['cases_at', 'case_evidence'].includes(body.op) || body.goal !== goal.id || body.known_at !== undefined) return route.continue();
        const response = await route.fetch();
        const json = await response.json();
        if (!response.ok()) return route.fulfill({ response });
        const row = body.op === 'cases_at' ? json.cases[0] : json.case;
        row.counts.unread += 2;
        if (json.evidence) {
            const near = { ...json.evidence[0], source: null, reading: null, group: 'unread', near: ['feature'], said: null,
                scope: { paths: ['endings/confirm.ts'], conditions: 'Offline replay', revision: head } };
            json.evidence.push(
                { ...near, ref: 'review-000000000001', kind: 'review', state: 'held', owner: 'audit-000000000001', title: 'Review concern about retries' },
                { ...near, ref: 'f-000000000002', kind: 'finding', state: 'open', owner: 'f-000000000002', title: 'Independently reproduced duplicate' },
            );
        }
        return route.fulfill({ json });
    });

    const picker = page.getByLabel('Project', { exact: true });
    await picker.selectOption(project);
    const grid = page.getByRole('region', { name: 'Direction', exact: true });
    await page.getByText('Search, tools & 3D').press('Enter');
    await grid.getByText(/Periods & filters/).tap();
    await grid.getByLabel('Period').selectOption('7');
    const receipts = grid.getByRole('treeitem', { name: /Receipts/ });
    await receipts.press('Enter');
    const current = grid.locator('[data-column=current]');
    await current.press('Enter');
    const compare = grid.getByText('Compare goals · Receipts');
    await compare.press('Enter');
    const panel = page.getByRole('region', { name: 'Roadmap' });
    const choose = panel.getByRole('combobox', { name: 'Compare goal', exact: true });
    await panel.getByText('Observed work · current').waitFor();
    await panel.getByText(says.intent).waitFor();
    assert.equal(await choose.locator('option').count(), 2);
    await panel.getByRole('button', { name: /^Not read yet: 2/ }).tap();
    for (const [title, target] of [['Review concern', 'review=audit-000000000001'], ['Independently reproduced', 'finding=f-000000000002']]) {
        const record = panel.getByRole('article').filter({ hasText: title });
        await record.getByText(head).waitFor();
        assert.equal(await record.getByRole('link').first().getAttribute('href'), FINDINGS_PAGE + '#' + target);
        await record.getByText(/Nobody has said/).waitFor();
    }
    await panel.getByText('Show related idea').tap();
    await panel.getByText('Proposed check · Replay the same delivery twice.').waitFor();
    await panel.getByText('Question · parked · operator').waitFor();
    for (const colorScheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme });
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        assert.ok(await panel.evaluate((node) => node.scrollWidth <= node.clientWidth));
    }
    await choose.selectOption(empty.id);
    await panel.getByText('Intent · parked').waitFor();
    await panel.getByText(/This goal names no case/).waitFor();
    assert.equal(await panel.locator('aside').count(), 0);
    await choose.selectOption(goal.id);
    await panel.getByText('Edit goal').tap();
    await panel.getByLabel('Conditions 1').fill('Network restored');
    await panel.getByText('Save goal').tap();
    await panel.getByText('Network restored', { exact: true }).waitFor();
    await panel.getByText('1 stale', { exact: true }).waitFor();
    await panel.getByText('Undo last edit').press('Enter');
    await panel.getByText('Network offline', { exact: true }).waitFor();
    await page.keyboard.press('Escape');
    await panel.waitFor({ state: 'detached' });
    assert.ok(await compare.evaluate((node) => document.activeElement === node));
    assert.equal(await current.getAttribute('aria-current'), 'true');
    assert.equal(await grid.getByLabel('Period').inputValue(), '7');

    await grid.getByText('Open timeline · Receipts').tap();
    const timeline = page.getByRole('dialog', { name: 'Feature timeline' });
    await timeline.getByText('Compare goals at this date').waitFor();
    await timeline.getByLabel('Through date').fill('2001-01-01');
    await timeline.getByLabel('Filter events').fill('retry');
    await timeline.getByText('Compare goals at this date').tap();
    await panel.getByText(/No goal links this feature at that time/).waitFor();
    assert.equal(await panel.locator('form, aside').count(), 0);
    await panel.getByText(/Back to/).press('Enter');
    await panel.waitFor({ state: 'detached' });
    assert.equal(await timeline.getByLabel('Through date').inputValue(), '2001-01-01');
    assert.equal(await timeline.getByLabel('Filter events').inputValue(), 'retry');
    assert.equal(await timeline.getByLabel(/Only what the map knew/).isChecked(), false);
    await page.keyboard.press('Escape');
    await timeline.waitFor({ state: 'detached' });

    await current.tap();
    await compare.waitFor({ state: 'detached' });
    await page.getByRole('button', { name: /GOAL CASES/ }).tap();
    await choose.selectOption(empty.id);
    await panel.getByText('Edit goal').tap();
    await panel.getByText('Linked features · 1').tap();
    assert.ok(await panel.getByLabel('Receipts', { exact: true }).isChecked());
    await panel.getByLabel('Invoices', { exact: true }).check();
    await panel.getByText('Cancel', { exact: true }).tap();
    await panel.getByText('← Back to map').tap();
    await panel.waitFor({ state: 'detached' });
    await receipts.tap();
    await current.tap();
    await compare.tap();
    await panel.getByText('Edit goal').tap();
    await panel.getByLabel('Conditions 1').fill('Connection interrupted');
    pause = true;
    const sent = page.waitForRequest((request) => new URL(request.url()).pathname === '/map' && request.postDataJSON().op === 'revise_goal');
    await panel.getByText('Save goal').tap();
    await sent;
    await picker.selectOption('');
    release();
    await panel.waitFor({ state: 'detached' });
    await picker.selectOption(project);
    await grid.getByRole('treeitem', { name: /Invoices/ }).tap();
    await current.tap();
    await grid.getByText('Compare goals · Invoices').tap();
    await panel.getByText('Intent · draft').waitFor();
    assert.equal(await panel.getByText('Connection interrupted').count(), 0);
    assert.equal(requests.filter((op) => op === 'revise_goal').length, 2);
    assert.ok(!requests.includes('decide'));
    assert.deepEqual(watch(page).problems(), []);
    await page.close();
});
