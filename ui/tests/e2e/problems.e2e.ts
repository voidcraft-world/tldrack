/**
 * Journey: one bug that agents reported 25 times is one row on the findings page, and one press settles it. The operator
 * selects the rows and groups them, an agent claims a pull request for one of the reports, and RESOLVE takes it as the reason
 * for all 25. SOLVED then shows the problem and that pull request. A page that has not heard that another report joined is
 * refused, shows the problem as it stands, and keeps what was typed. LATER in a row is one press, and UNDO takes it back.
 *
 * The planted break: `undefined` for `named` in `decide_problem` (`src/findings-page/problems-view.ts`), which decides about
 * the head alone, fails this at "one press resolves all 25".
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { FINDINGS_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, eventually, open_page, post_from_pane, read_findings, set_feature, spawn_shell, stall_reads, start_rack, stop_rack, watch } from './harness.ts';

const SESSION = 'import';
const BUG = 'Renaming a board drops its label';
const OTHER_BUG = 'The clock on the export page is late';
const PULL = 'https://github.com/example/shop/pull/12';
const REPORTS = 25;
const timeout = UI_TIMEOUT_MS;

const submission = (description: string, id: string): object => ({
    submission_id: `journey-${id}`,
    description,
    impact: 'It reads wrong until a reload',
    evidence: [{ text: 'Seen in the import preview' }],
    next_check: 'Repeat it on a fresh board',
});
const states = async (): Promise<Record<string, number>> => {
    const { findings } = await read_findings<{ findings: { state: string }[] }>({ limit: '100' });
    const counts: Record<string, number> = {};
    for (const { state } of findings) counts[state] = (counts[state] ?? 0) + 1;
    return counts;
};

describe('one bug, reported 25 times', () => {
    let page: Page;
    let ids: string[];
    const row = (text: string) => page.locator('.problems__row', { hasText: text });
    const press = (act: string) => page.locator(`.pane [data-act="${act}"]`).first().click({ timeout });
    const says = (text: string | RegExp) => page.locator('.problems').getByText(text).first().waitFor({ timeout });
    const listed = async (count: number, what: string): Promise<void> => {
        await eventually(what, async () => (await page.locator('.problems__row').count()) === count);
    };

    before(async () => {
        await start_rack();
        await set_feature('shared_memory', true);
        await spawn_shell(SESSION);
        const bodies = [submission(OTHER_BUG, 'clock-0001'), ...Array.from({ length: REPORTS }, (_, i) => submission(`${BUG}, seen on board ${i + 1}`, `label-${1000 + i}`))];
        ids = (await post_from_pane<{ id: string }>(SESSION, '/findings', bodies)).map(({ id }) => id);
        page = await open_page(`${FINDINGS_PAGE}#findings`);
    });
    after(stop_rack);

    test('nothing is grouped until the operator does, and then it is one row', async () => {
        await listed(REPORTS + 1, 'a row for each report');
        await page.getByRole('searchbox', { name: 'Search the reports' }).fill('drops its label');
        await listed(REPORTS, 'only the rows of the bug');
        for (const box of await page.locator('.problems__check').all()) await box.check({ timeout });
        await page.locator('.problems__under select').selectOption(ids[1]!);
        await page.locator('[data-act="group"]').click({ timeout });
        await says(`Grouped: ${REPORTS - 1} joined it.`);
        await listed(1, 'one row');
        assert.equal(await page.locator('.problems__count').innerText(), String(REPORTS));
        await page.getByRole('searchbox').fill('');
        await listed(2, 'the other bug beside it');
    });

    test('one press resolves all 25, and SOLVED shows the pull request', async () => {
        await post_from_pane(SESSION, '/findings/fix', [{ submission_id: 'journey-fix-0001', id: ids[9], ref: PULL }]);
        await row(BUG).getByText('Ready for you').waitFor({ timeout });
        await row(BUG).locator('.problems__open').click({ timeout });
        await page.locator('.pane [data-act="resolve"]', { hasText: 'example/shop#12' }).waitFor({ timeout });
        await press('resolve');
        await says('Recorded: Resolved.');
        assert.deepEqual(await states(), { open: 1, resolved: REPORTS });
        await page.locator('[data-view="solved"]').click({ timeout });
        await page.locator('[data-view="solved"]', { hasText: /SOLVED\s*1$/ }).waitFor({ timeout });
        assert.equal(await row(BUG).locator('.problems__pull', { hasText: '#12' }).getAttribute('href'), PULL);
        assert.equal(await page.locator('.pane').getByRole('link', { name: 'example/shop#12' }).getAttribute('href'), PULL);
        assert.deepEqual(watch(page).problems(), []);
    });

    test('a page that has not heard of a new report is refused, and keeps what was typed', async () => {
        await page.locator('[data-view="waiting"]').click({ timeout });
        await row(OTHER_BUG).locator('.problems__open').click({ timeout });
        const reason = page.locator('.pane__decide textarea');
        await reason.fill('The server was an hour behind', { timeout });
        const other = await open_page(`${FINDINGS_PAGE}#findings`);
        await other.locator('.problems__row', { hasText: OTHER_BUG }).waitFor({ timeout });
        const [{ id: late }] = await post_from_pane<{ id: string }>(SESSION, '/findings', [submission('The export clock is behind again', 'clock-0002')]) as [{ id: string }];
        // This page hears nothing from now on, and the operator groups the new report in the other one.
        const answer_reads = await stall_reads(page, '/findings');
        await eventually('the new report in the other page', async () => (await other.locator('.problems__row').count()) === 2, { timeout_ms: 30_000 });
        for (const box of await other.locator('.problems__check').all()) await box.check({ timeout });
        await other.locator('.problems__under select').selectOption(ids[0]!);
        await other.locator('[data-act="group"]').click({ timeout });
        await other.getByText('Grouped: 1 joined it.').waitFor({ timeout });
        assert.deepEqual(watch(other).problems(), []);
        await other.close();

        await press('dismiss');
        await says(/^Not recorded:/);
        await says(/1 report joined/);
        assert.equal(await reason.inputValue(), 'The server was an hour behind');
        assert.deepEqual(await states(), { open: 2, resolved: REPORTS });
        await page.locator(`.pane [data-report="${late}"]`).waitFor({ state: 'attached', timeout });
        await answer_reads();
        await press('accept');
        await press('dismiss');
        await says('Recorded: Dismissed.');
        assert.deepEqual(await states(), { dismissed: 2, resolved: REPORTS });
        await page.locator('.pane__head button').click({ timeout });
        await page.locator('[data-act="more"]').click({ timeout });
        await page.locator('.more__items [data-view="dismissed"]').click({ timeout });
        await row(OTHER_BUG).locator('[data-act="reopen"]').click({ timeout });
        await says('Back in Waiting.');
        await page.locator('[data-view="waiting"]').click({ timeout });
        await row(OTHER_BUG).locator('[data-act="defer"]').click({ timeout });
        await says('Moved to Later.');
        await listed(0, 'the row is gone');
        assert.deepEqual(await states(), { deferred: 2, resolved: REPORTS });
        await page.locator('[data-act="undo"]').click({ timeout });
        await listed(1, 'the row is back');
        assert.deepEqual(await states(), { open: 2, resolved: REPORTS });
        const refused = watch(page).problems();
        assert.ok(refused.length > 0 && refused.every((line) => /409/.test(line) && line.includes('/findings/action')), refused.join('\n'));
    });
});
