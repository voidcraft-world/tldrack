import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { FINDINGS_PAGE, MAP_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, come_back, open_page, start_rack, stop_rack } from './harness.ts';
import { idea_hash } from '../../src/project-map/address.ts';
import { ask_map, enroll_project, fits_a_phone, open_map_tools, serve_map } from './map-desk.ts';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

test('an erase needs a fresh second press, including on return to a card in a second window', async () => {
    await serve_map();
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await enroll_project(page);
    const project = (await ask_map(page, { op: 'projects' })).projects[0].id;
    const title = 'Should a delayed bell ring twice?';
    const pin = (press: string, detail = 'Compare the queues') => ask_map(page, {
        op: 'pin', project, press, title, detail, test: null, owner: null,
        origin: null, scope: null, revisit: null, evidence: [],
    });
    const before = 'Ask the ringer at the old pier';
    const { idea } = await pin('bell-first', before);
    await ask_map(page, { op: 'edit', project, press: 'bell-edit', idea: idea.id, if_rev: idea.rev, changes: { detail: 'Compare the queues' } });
    const name = 'Arrival chimes';
    await ask_map(page, { op: 'commit_features', project, press: 'bell-rules', if_version: 0, overrides: [],
        features: [{ id: 'new-1', name, globs: ['ring/**'] }] });
    await page.getByLabel('Project', { exact: true }).selectOption(project);
    assert.equal(await page.locator('.erase').count(), 0);
    await open_map_tools(page);
    await page.getByRole('button', { name: /SEARCH$/ }).press('Enter');
    await page.getByRole('searchbox').fill(title);
    await page.keyboard.press('Enter');
    await page.locator('form[role=search] ~ button.map-run', { hasText: title }).press('Enter');
    const twin = await open_page(MAP_PAGE + '#project=' + project + '&record=' + idea.id, 'phone');
    twin.setDefaultTimeout(UI_TIMEOUT_MS);
    await twin.getByRole('heading', { name: title }).waitFor();
    // Another browser, which no message of this one reaches, and a draft in IDEAS with the same words.
    const elsewhere = await open_page(MAP_PAGE + '#project=' + project + '&record=' + idea.id, 'desk');
    elsewhere.setDefaultTimeout(UI_TIMEOUT_MS);
    await elsewhere.getByRole('heading', { name: title }).waitFor();
    const ideas = await open_page(FINDINGS_PAGE + idea_hash(project, idea.id), 'desk');
    ideas.setDefaultTimeout(UI_TIMEOUT_MS);
    await ideas.getByRole('button', { name: 'Edit', exact: true }).click();
    await ideas.getByLabel('Details').fill(title);
    const button = page.getByRole('button', { name: 'Erase text…' });
    const modal = page.getByRole('dialog', { name: 'Erase text?' });
    const confirm = modal.getByRole('button', { name: /^Erase here/ });
    await button.press('Enter');
    await confirm.waitFor();
    assert.ok(await modal.getByText('Cancel').evaluate(node => node === document.activeElement));
    await page.keyboard.press('Enter');
    await modal.waitFor({ state: 'hidden' });
    await button.press('Enter');
    await modal.getByText('Text to erase').waitFor();
    await modal.getByRole('combobox').press('ArrowDown');
    await modal.getByText('Compare the queues', { exact: true }).first().waitFor();
    assert.equal(await modal.getByText(before).count(), 0);
    await modal.getByRole('button', { name: 'Older versions' }).press('Enter');
    const older = modal.locator('optgroup option', { hasText: before });
    await older.waitFor({ state: 'attached' });
    assert.ok(await modal.getByRole('combobox').evaluate(node => node === document.activeElement));
    await modal.getByRole('combobox').selectOption(await older.getAttribute('value'));
    await modal.locator('blockquote', { hasText: before }).waitFor();
    const stays = modal.locator('summary', { hasText: 'What stays · other wordings' });
    assert.ok(await stays.evaluate(node => node.clientHeight < 2 * 24 + 22), 'it stays on one line');
    await fits_a_phone(page, modal);
    await confirm.press('Enter');
    await modal.waitFor({ state: 'hidden' });
    await button.press('Enter');
    await modal.getByRole('button', { name: 'Older versions' }).press('Enter');
    await modal.getByText('No older text.').waitFor();
    assert.ok(!(await page.content()).includes(before));
    await page.keyboard.press('Escape');
    await button.press('Enter');
    await confirm.waitFor();
    await pin('bell-later');
    await confirm.press('Enter');
    await modal.getByText(/Something changed/).waitFor();
    assert.equal(await confirm.innerText(), 'Erase here and in 1 other thing');
    await fits_a_phone(page, modal);
    await confirm.press('Enter');
    const marker = /^Erased · \d{4}-\d\d-\d\d$/;
    for (const tab of [page, twin]) {
        await tab.getByRole('heading', { name: marker }).waitFor();
        assert.equal(await tab.evaluate(word => [document.body.outerHTML, location.href, JSON.stringify(history.state),
            JSON.stringify(localStorage), JSON.stringify(sessionStorage)].some(text => text.includes(word)), title), false);
    }
    await elsewhere.getByRole('heading', { name: title }).waitFor();
    await come_back(elsewhere);
    await elsewhere.getByRole('heading', { name: marker }).waitFor();
    assert.ok(!(await elsewhere.content()).includes(title));
    await ideas.getByRole('button', { name: 'Save', exact: true }).click();
    await ideas.getByText(/^a text in this was erased on .* UTC/).waitFor();
    assert.equal(await ideas.getByLabel('Details').inputValue(), title, 'the operator keeps what they typed');
    await ideas.reload();
    await ideas.getByText(/^\[erased .* UTC #2\]$/).first().waitFor();
    assert.ok(!(await ideas.content()).includes(title));
    await page.goBack();
    const feature = page.getByRole('treeitem', { name: new RegExp(name) });
    await feature.waitFor();
    await page.goForward();
    await page.getByRole('heading', { name: marker }).waitFor();
    await page.goBack();
    await feature.tap();
    await button.tap();
    await modal.getByText('Cancel').tap();
    await button.tap();
    await modal.locator('.row summary').tap();
    await modal.getByText(/Feature version 1/).waitFor();
    await fits_a_phone(page, modal);
    await confirm.tap();
    await page.getByRole('treeitem', { name: /Erased ·/ }).waitFor();
    assert.equal(await page.locator('.expanded-row .erase').count(), 0);
    assert.ok(!(await page.content()).includes(name));
});
