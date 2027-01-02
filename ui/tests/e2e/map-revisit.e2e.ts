/** A parked idea that a later trace came against. The recap invites the operator once, and nothing but the operator changes the idea. */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { MAP_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, open_page, start_rack, stop_rack, watch } from './harness.ts';
import { ask_map, enroll_project, measuring_session, serve_map } from './map-desk.ts';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

test('a parked idea comes up once after a trace against it, and a dismissal is kept', async () => {
    await serve_map();
    const map = await open_page(MAP_PAGE, 'phone');
    map.setDefaultTimeout(UI_TIMEOUT_MS);
    await enroll_project(map);
    const project = (await ask_map(map, { op: 'projects' })).projects[0].id;

    const { goals: [goal] } = await ask_map(map, {
        op: 'create_goal', press: 'revisit-press-1', project, state: 'active', reason: null,
        says: {
            title: 'Turns that end on time', owner: null, intent: 'Nobody waits for a turn that is over.', revisit: null,
            cases: [{ id: 'new-1', title: 'The end is confirmed within a second', conditions: 'busy' }],
            exclusions: [], features: [], plans: [], decisions: [],
        },
    });
    const { idea } = await ask_map(map, {
        op: 'pin', press: 'revisit-press-2', project, title: 'Would a push notice be quicker?', detail: null, test: null, owner: null,
        origin: null, scope: null, revisit: null, evidence: [],
    });
    await ask_map(map, { op: 'link_idea', press: 'revisit-press-3', project, idea: idea.id, if_rev: idea.rev, goal: goal.id, goal_rev: goal.rev });
    await ask_map(map, {
        op: 'decide', press: 'revisit-press-4', project, idea: idea.id, if_rev: idea.rev, decision: 'park', reason: 'Polling is enough',
        scope: null, revisit: 'When an ending is late', evidence: [],
    });
    const parked = async () => (await ask_map(map, { op: 'select', project, ref: idea.id, known_at: null })).records.find((each: any) => each.id === idea.id);
    const before_all = await parked();

    await (await measuring_session('testers'))('A trace of a busy session', 'One ending was confirmed after 6 seconds.', 'busy, 3D off');
    await map.getByLabel('Project', { exact: true }).selectOption({ index: 1 });
    const recap = map.getByRole('region', { name: 'Project recap' });
    await recap.locator('.review').tap();
    await recap.getByRole('button', { name: 'Refresh recap' }).tap();
    await recap.getByText('What should we answer next?').waitFor();
    assert.equal(await recap.locator('.notice').count(), 0, 'nobody read the trace against the case yet');

    const trace = (await ask_map(map, { op: 'search', project, text: 'A trace of', known_at: null })).records[0];
    await ask_map(map, {
        op: 'read_case', press: 'revisit-press-5', project, goal: goal.id, goal_rev: goal.rev, case: goal.cases[0].id, ref: trace.id, if_read: 0,
        verdict: 'contradicts', reason: 'One took 6 seconds.', conditions: 'busy, 3D off',
    });
    await recap.getByRole('button', { name: 'Refresh recap' }).tap();
    const notice = recap.locator('.notice');
    for (const words of ['Polling is enough', 'When an ending is late', 'One ending was confirmed after 6 seconds.', '· contradicted', 'Repeat it under these conditions · busy, 3D off'])
        await notice.getByText(words).first().waitFor();
    assert.equal(await recap.locator('.questions article').count(), 1, 'one question for one decision');

    for (const colorScheme of ['dark', 'light'] as const) {
        await map.emulateMedia({ colorScheme });
        assert.ok(await map.evaluate(() => document.documentElement.scrollWidth <= innerWidth), colorScheme);
    }
    for (const control of await notice.locator('button, a').all()) assert.ok((await control.boundingBox())!.height >= 44);

    await notice.getByRole('button', { name: 'Dismiss this evidence' }).tap();
    await notice.getByText('Dismissed. This evidence does not come up again.').waitFor();
    await recap.getByRole('button', { name: 'Refresh recap' }).tap();
    const list = recap.getByRole('button', { name: /^\+ Closed choices with newer evidence against them · 1$/ });
    await list.waitFor();
    assert.equal(await notice.count(), 0);

    // By the keys alone, on a wide screen.
    await map.setViewportSize({ width: 1280, height: 900 });
    await list.focus();
    await map.keyboard.press('Enter');
    await recap.getByText('You dismissed this').waitFor();
    await recap.getByRole('button', { name: 'Bring it back' }).focus();
    await map.keyboard.press('Enter');
    await recap.getByText('Brought back. It can come up again.').waitFor();
    assert.deepEqual(await parked(), before_all, 'its state, its reason and its revision are as they were');
    assert.deepEqual(watch(map).problems(), []);
    await map.close();
});
