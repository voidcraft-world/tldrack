/** Release a check from the map, submit twice in a sealed pane, then review it in the owning editor. */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { MAP_PAGE, PLAYBOOKS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, bridge_json, build_playbook, open_page, run_in_pane, save_directories, set_feature, snapshot,
    start_rack, stop_rack, watch,
} from './harness.ts';
import { ask_map, bell_question, enroll_project, serve_map, open_map_tools } from './map-desk.ts';

before(() => start_rack({ reviewer: 'double' }));
after(stop_rack);

test('only the command offers a draft and only the editor can approve it', async () => {
    await serve_map();
    await set_feature('playbooks', true);
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await enroll_project(page);
    const project = (await ask_map(page, { op: 'projects' })).projects[0].id;
    await bell_question(page, project);
    const [directory] = await save_directories('bells');
    const board = await open_page(PLAYBOOKS_PAGE);
    await build_playbook(board, 'Bell delivery', [{ directory: directory!, title: 'Ring once', instruction: 'Ring a bell.' }]);
    const books = () => bridge_json<any>('/playbooks');
    const { playbooks } = await books();
    const sessions = async () => (await snapshot()).sessions.map((one) => one.session).sort();
    const before_it = await sessions();
    await page.getByLabel('Project', { exact: true }).selectOption(project);
    await open_map_tools(page);
    await page.getByRole('button', { name: /GOAL CASES/ }).tap();
    const panel = page.getByRole('region', { name: 'Roadmap' });
    await panel.getByText('Compare next checks').tap();
    await panel.getByRole('button', { name: 'Prepare a handoff' }).press('Enter');
    const preview = panel.getByRole('region', { name: 'Handoff preview' });
    const check = 'Check the bell on a phone. Stop after the first ring.';
    await preview.getByRole('textbox', { name: 'Text' }).fill(check);
    await preview.getByRole('button', { name: 'Review text' }).tap();
    await preview.getByRole('button', { name: 'Approve this text' }).tap();
    await preview.getByText(/You approved version 1/).waitFor();
    await preview.getByRole('button', { name: 'Close' }).tap();
    await panel.getByRole('button', { name: 'Texts to hand on' }).tap();
    const offer = panel.getByRole('group', { name: 'Playbook draft' });
    await offer.getByText('Choose a playbook').press('Enter');
    await offer.getByRole('combobox').selectOption({ index: 1 });
    await offer.getByText('Prepare command').tap();
    const line = offer.getByRole('textbox', { name: 'Submission command' });
    const command = await line.inputValue();
    assert.ok(await line.evaluate((field: HTMLTextAreaElement) => document.activeElement === field && field.selectionEnd === field.value.length));
    assert.match(command, /^tldrack map playbook-draft prj-[0-9a-f]{12} [0-9a-f]{32}$/);
    for (const colorScheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme });
        assert.ok(await offer.evaluate((node) => node.scrollWidth <= node.clientWidth));
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        assert.ok((await offer.getByRole('button').boundingBox())!.height >= 44);
    }
    const receipt = offer.getByText('Check receipt');
    await receipt.press('Enter');
    await offer.getByText('No receipt yet.').waitFor();
    assert.deepEqual((await books()).drafts, []);
    for (let attempt = 0; attempt < 2; attempt++) {
        const result = await run_in_pane('bells-1', command.split(' ').slice(1));
        assert.equal(result.status, 0, result.stderr);
        assert.match(result.stdout, /DRAFT-/);
    }
    await receipt.tap();
    const { drafts } = await books();
    assert.equal(drafts.length, 1);
    assert.equal(drafts[0].by.name, 'bells-1');
    await board.getByRole('group', { name: 'Proposed by bells-1' }).getByText(/1 added/).waitFor({ timeout: UI_TIMEOUT_MS });
    const [editor] = await Promise.all([page.waitForEvent('popup'), offer.getByRole('link', { name: new RegExp(drafts[0].id) }).tap()]);
    editor.setDefaultTimeout(UI_TIMEOUT_MS);
    await editor.getByText('EDIT FIRST').waitFor();
    await editor.locator('.draft .touched').filter({ hasText: 'Check the result' }).click();
    await editor.locator('.draft').getByText(check).waitFor();
    await editor.getByText('EDIT FIRST').press('Enter');
    await editor.getByText('SEE THE CHANGES').waitFor();
    const after_it = await books();
    assert.deepEqual(after_it.playbooks, playbooks);
    assert.deepEqual(after_it.runs, []);
    assert.deepEqual(after_it.drafts, drafts);
    assert.deepEqual(await sessions(), before_it);
    assert.deepEqual(watch(page).problems(), []);
    await Promise.all([page.close(), board.close(), editor.close()]);
});
