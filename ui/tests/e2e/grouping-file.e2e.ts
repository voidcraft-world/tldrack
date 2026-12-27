/**
 * Journey: a prepared file says which of 40 reports are the same 12 bugs. The operator picks it on the findings page, reads
 * what would change, and one press makes them 12 rows, with a pull request on the first. Nothing is stored before that press,
 * and a page that is opened afresh finds the same file applied, with nothing left to send.
 *
 * The planted break: `[]` for `commands` where a group is `ready` (`src/findings-page/grouping-file.ts`) sends nothing, and
 * fails this at "one press".
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { FINDINGS_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, eventually, open_page, post_from_pane, read_findings, set_feature, spawn_shell, start_rack, stop_rack, watch } from './harness.ts';

const SESSION = 'import';
const PULL = 'https://github.com/example/shop/pull/12';
const REPORTS = 40;
const BUGS = 12;
const timeout = UI_TIMEOUT_MS;

interface Held {
    id: string;
    same_as: string | null;
    fix: { ref: string } | null;
}
const held = async (): Promise<Held[]> => (await read_findings<{ findings: Held[] }>({ limit: '100' })).findings;

describe('40 reports and a file of 12 groups', () => {
    let file: { name: string; mimeType: string; buffer: Buffer };
    let ids: string[];

    async function open_with_file(): Promise<Page> {
        const page = await open_page(`${FINDINGS_PAGE}#findings`);
        await page.locator('.problems__row').first().waitFor({ timeout });
        await page.getByLabel('Grouping file', { exact: true }).and(page.locator('input')).setInputFiles(file);
        await page.locator('.grouping__groups').waitFor({ timeout });
        return page;
    }

    before(async () => {
        await start_rack();
        await set_feature('shared_memory', true);
        await spawn_shell(SESSION);
        const bodies = Array.from({ length: REPORTS }, (_, i) => ({
            submission_id: `journey-group-${1000 + i}`,
            description: `Board ${(i % BUGS) + 1} loses its label, seen in preview ${i + 1}`,
            impact: 'It reads wrong until a reload',
            evidence: [{ text: 'Seen in the import preview' }],
            next_check: 'Repeat it on a fresh board',
        }));
        ids = (await post_from_pane<{ id: string }>(SESSION, '/findings', bodies)).map(({ id }) => id);
        const groups = Array.from({ length: BUGS }, (_, bug) => {
            const [head, ...members] = ids.filter((_id, i) => i % BUGS === bug);
            return { head, members, ...(bug === 0 ? { fix: PULL } : {}) };
        });
        file = { name: 'groups.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify({ groups })) };
    });
    after(stop_rack);

    test('the file is read and drawn, and nothing is stored until one press makes 40 rows 12', async () => {
        const page = await open_with_file();
        const rows = (): Promise<number> => page.locator('.problems__row').count();
        await page.getByText(`${REPORTS} rows would become ${BUGS}.`).waitFor({ timeout });
        assert.equal(await rows(), REPORTS);
        assert.ok((await held()).every(({ same_as, fix }) => same_as === null && fix === null));

        await page.locator('.grouping [data-act="apply"]').click({ timeout });
        await page.getByText(`Applied ${BUGS} of ${BUGS} groups.`).waitFor({ timeout });
        await eventually('12 rows', async () => (await rows()) === BUGS);
        const now = await held();
        assert.equal(now.filter(({ same_as }) => same_as !== null).length, REPORTS - BUGS);
        assert.deepEqual(now.filter(({ fix }) => fix !== null).map(({ id, fix }) => [id, fix!.ref]), [[ids[0], PULL]]);
        assert.deepEqual(watch(page).problems(), []);
        await page.close();
    });

    test('the same file on a fresh page is applied already', async () => {
        const page = await open_with_file();
        await page.getByText(`${BUGS} groups applied.`).waitFor({ timeout });
        assert.equal(await page.locator('.grouping [data-act="apply"]').count(), 0);
        assert.equal(await page.locator('.problems__row').count(), BUGS);
        await page.close();
    });
});
