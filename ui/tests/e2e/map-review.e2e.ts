/** The sealed playbook agent reads its own map once. Only the operator's press in IDEAS changes an item. */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { FINDINGS_PAGE, MAP_PAGE, PLAYBOOKS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, board_hands, briefed_sessions, open_page, run_in_pane, save_directories, set_feature,
    start_rack, step_says, step_session_in, step_sessions, stop_rack, watch, worker_brief,
} from './harness.ts';
import { around_the_map, ask_map, enroll_project, measuring_session, serve_map } from './map-desk.ts';

before(() => start_rack({ reviewer: 'double', lesson_draw: 0 }));
after(stop_rack);

test('a one-project review is explicit, cited and leaves every idea open', async () => {
    await serve_map();
    await set_feature('shared_memory', true);
    await set_feature('adversarial_review', true);
    await set_feature('playbooks', true);
    const map = await open_page(MAP_PAGE, 'phone');
    map.setDefaultTimeout(UI_TIMEOUT_MS);
    await enroll_project(map);
    const project = (await ask_map(map, { op: 'projects' })).projects[0].id;
    const measure = await measuring_session('bells');
    const review = ['map', 'review'];
    assert.match((await run_in_pane('bells', review)).stdout, /before 0 · after 0[\s\S]+No proposals/);
    await measure('Delay', 'Six seconds', 'With three bells');
    const result = (await ask_map(map, { op: 'search', project, text: 'Delay', known_at: null })).records[0].id;
    const title = 'Would a shorter queue help?';
    const pin = (press: string) => ask_map(map, {
        op: 'pin', project, press, title, detail: null, test: 'Time a single bell.', owner: null, origin: null,
        scope: null, revisit: null, evidence: [result],
    });
    const { idea } = await pin('bell-one');
    const other = (await pin('bell-two')).idea;
    const search = () => ask_map(map, { op: 'search', project, text: 'queue', known_at: null });
    const before_run = await search();
    const [directory, second] = await save_directories('chimes', 'drums');
    for (const mode of ['reading', 'pilot']) {
        const hidden = await open_page(PLAYBOOKS_PAGE + '?' + mode + '=1', 'phone');
        await hidden.getByRole('button', { name: /Update dependencies/ }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await hidden.getByRole('button', { name: /MAP REVIEW/ }).count(), 0);
        await hidden.close();
    }
    const board = await open_page(PLAYBOOKS_PAGE, 'phone');
    board.setDefaultTimeout(UI_TIMEOUT_MS);
    const offer = board.getByRole('button', { name: /MAP REVIEW/ });
    await offer.waitFor();
    for (const colorScheme of ['light', 'dark'] as const) {
        await board.emulateMedia({ colorScheme });
        assert.ok(await board.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        assert.ok((await offer.boundingBox())!.height >= 44);
    }
    await offer.press('Enter');
    const first = board.getByRole('radio', { name: directory! });
    assert.ok(await first.evaluate((radio) => radio === document.activeElement));
    await board.getByRole('radio', { name: second! }).tap();
    await first.press('Space');
    assert.equal(await board.getByRole('radio', { checked: true }).count(), 1);
    await board.getByText('Make the playbook', { exact: true }).tap();
    await board.locator('.saved', { hasText: 'Saved' }).waitFor();
    const { press, is_done } = board_hands(board);
    await press('RUN');
    assert.deepEqual(await step_sessions(), []);
    await press('START THE RUN');
    const session = await step_session_in(directory!);
    const { said } = await worker_brief(session);
    assert.match(said, /ASK FIRST is on/);
    assert.match(said, /tldrack map review/);
    const before_read = await around_the_map();
    const { status, stdout, stderr } = await run_in_pane(session, review);
    assert.equal(status, 0, stderr);
    assert.match(stdout, /before 2 · after 2/);
    assert.match(stdout, /duplicate \[idea-\w+ idea-\w+ src-\w+\]/);
    assert.ok(stdout.includes(idea.id) && stdout.includes(other.id) && stdout.includes('Time a single bell.'));
    assert.deepEqual(await around_the_map(), before_read);
    const after_read = await search();
    assert.equal(after_read.rev, before_run.rev);
    assert.deepEqual(after_read.records, before_run.records);
    await step_says(session, 'done', 'Two open. Check for duplication in IDEAS.');
    await is_done('Review chimes');

    const target = stdout.match(/findings\.html#ideas\/prj-[0-9a-f]{12}/)?.[0];
    assert.equal(target, FINDINGS_PAGE + `#ideas/${project}`);
    const ideas = await open_page(target + '/' + idea.id, 'phone');
    ideas.setDefaultTimeout(UI_TIMEOUT_MS);
    await ideas.getByText('Park', { exact: true }).tap();
    await ideas.getByLabel('Reason').fill('One measurement covers both.');
    await ideas.getByLabel('Revisit when').fill('The queues diverge.');
    await ideas.getByText('Save', { exact: true }).tap();
    await ideas.getByText('Reason · One measurement covers both.').waitFor();
    assert.match((await run_in_pane('bells', review)).stdout, /before 1 · after 1/);
    await set_feature('project_map', false);
    const off = await run_in_pane('bells', review);
    assert.notEqual(off.status, 0);
    assert.equal(off.stdout, '');
    assert.deepEqual(briefed_sessions(), [session]);
    assert.deepEqual(watch(board).problems(), []);
});
