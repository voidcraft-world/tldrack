/** A quiet result suggests two different checks. Only the operator's readings change what is left. */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { MAP_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, eventually, open_page, start_rack, stop_rack, watch } from './harness.ts';
import { ask_map, enroll_project, measuring_session, serve_map } from './map-desk.ts';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

test('compare the next checks, inspect a reading and stop once both cases hold', async () => {
    await serve_map();
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await enroll_project(page);
    const project = (await ask_map(page, { op: 'projects' })).projects[0].id;
    const { features } = await ask_map(page, {
        op: 'commit_features', project, press: 'test-surfaces', if_version: 0, overrides: [],
        features: [{ id: 'new-1', name: 'Confirmations', globs: ['endings/**'] }],
    });
    async function create(title: string, cases: string[][]) {
        const { goals } = await ask_map(page, {
            op: 'create_goal', project, press: 'check-' + title, state: 'active', reason: null,
            says: { title, owner: null, intent: 'One second or less', revisit: null, features: [features[0].id],
                decisions: [], plans: [], exclusions: [],
                cases: cases.map(([claim, conditions], i) => ({ id: 'new-' + (i + 1), title: claim, conditions })) },
        });
        return goals[0];
    }
    const goal = await create('Delivery', [['Show receipt', 'Quiet rack'], ['Show receipt', 'Queued load'], ['Send alert', 'Phone']]);
    const other = await create('Reminders', [['Send reminder', 'Phone']]);
    const measure = await measuring_session('observations');
    async function result(title: string, outcome: string, conditions: string) {
        await measure(title, outcome, conditions);
        return (await ask_map(page, { op: 'search', project, text: title, known_at: null })).records[0].id;
    }
    let press = 0;
    function read(index: number, ref: string, reason: string, verdict = 'supports', if_read = 0) {
        return ask_map(page, { op: 'read_case', project, press: 'case-read-' + ++press, goal: goal.id, goal_rev: goal.rev,
            case: goal.cases[index].id, ref, if_read, verdict, reason, conditions: goal.cases[index].conditions });
    }
    const quiet = await result('Quiet run', 'Prompt', 'Quiet rack');
    await read(0, quiet, 'The receipt appeared immediately.');
    await page.getByLabel('Project', { exact: true }).selectOption(project);
    await page.getByText('Search, tools & 3D').tap();
    await page.getByRole('button', { name: /GOAL CASES/ }).tap();
    const panel = page.getByRole('region', { name: 'Roadmap' });
    const pick = panel.getByRole('combobox', { name: 'Compare goal', exact: true });
    await pick.selectOption(goal.id);
    await panel.getByText('Compare next checks').press('Enter');
    const list = panel.getByRole('region', { name: 'Next checks' });
    const options = list.getByRole('article');
    await list.getByText('What would change the order?').waitFor();
    assert.deepEqual(await options.locator('h4').allTextContents(), ['Show receipt · Queued load', 'Send alert · Phone']);
    assert.equal(await list.getByText('Cost · Unknown').count(), 2);
    for (const colorScheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme });
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        assert.ok(await list.evaluate((node) => node.scrollWidth <= node.clientWidth));
    }
    await options.first().getByRole('button').tap();
    await panel.locator(`[data-ref="${quiet}"]:focus`).waitFor();
    await page.keyboard.press('Escape');
    await pick.selectOption(other.id);
    await list.getByText(/No check to recommend/).waitFor();
    assert.equal(await options.count(), 0);
    await pick.selectOption(goal.id);
    await list.getByText('What would change the order?').waitFor();

    // The browser can run on another host. The bridge dates both the cutoff and the later reading.
    const read_time = async () => (await ask_map(page, { op: 'cases_at', project, goal: goal.id })).read_at;
    const boundary = await read_time();
    await eventually('the bridge has passed the cutoff', async () => (await read_time()) > boundary);
    const late = await result('Late alert', 'Six seconds', 'Phone');
    const denial = await read(2, late, 'Alert was late.', 'contradicts');
    const reload = panel.getByText('Reload goals');
    await reload.tap();
    await options.first().getByText(/Resolve contrary evidence/).waitFor();
    const both = await result('Both surfaces', 'Prompt on both', 'Queued and phone');
    await read(1, both, 'Receipt in time.');
    await read(2, both, 'Alert in time.');
    await reload.tap();
    await list.getByRole('button', { name: /For .*Alert in time/ }).waitFor();
    await list.getByRole('button', { name: /Against .*Alert was late/ }).waitFor();
    await read(2, late, 'Wrong timer.', 'elsewhere', denial.rev);
    await reload.press('Enter');
    await list.getByText(/Stop here/).waitFor();
    assert.equal(await options.count(), 0);
    const url = page.url().split('#')[0] + '#project=' + project;
    await page.goto(url + '&at=' + boundary);
    await page.getByRole('button', { name: /Show latest/ }).waitFor();
    await page.getByRole('button', { name: /GOAL CASES/ }).tap();
    await pick.selectOption(goal.id);
    await panel.getByText('Compare next checks').tap();
    await list.getByText('What would change the order?').waitFor();
    assert.equal(await options.count(), 2);
    assert.equal(await list.getByText(/Alert was late/).count(), 0);
    await page.goto(url + '&record=' + both + '&reading=1');
    await page.getByRole('button', { name: 'Show full map' }).waitFor();
    assert.equal(await panel.count(), 0);
    await page.goto(url + '&pilot=1');
    await page.getByRole('region', { name: 'Local pilot', exact: true }).waitFor();
    assert.equal(await panel.count(), 0);
    assert.deepEqual(watch(page).problems(), []);
    await page.close();
});
