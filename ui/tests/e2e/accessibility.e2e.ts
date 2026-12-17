import { AxeBuilder } from '@axe-core/playwright';
import { mkdirSync, writeFileSync } from 'node:fs';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { REVIEW_PAGE, SETTINGS_PAGE } from '../../src/config/pages.ts';
import { report_table } from '../report-table.ts';
import { UI_TIMEOUT_MS, open_page, open_rack, select_row, spawn_shell, start_rack, stop_rack } from './harness.ts';

async function scan(screen: string, page: Page) {
    // Store only axe's rule metadata and counts. DOM text, selectors and markup stay in the browser test process.
    const results = await new AxeBuilder({ page }).analyze();
    const violations = results.violations.map(({ id, impact, help, nodes }) => ({
        rule: id,
        impact: impact ?? 'unknown',
        help,
        count: nodes.length,
    }));
    return { screen, violations };
}

describe('accessibility on the sealed rack', () => {
    before(async () => {
        await start_rack();
    });
    after(async () => {
        await stop_rack();
    });

    test('all four screens can be inspected, violations are advisory', async () => {
        const rack = await open_rack();
        const timeout = UI_TIMEOUT_MS;
        await rack.getByText('No tmux sessions').waitFor({ timeout });
        const results = [await scan('Rack', rack)];

        const session = 'journey-accessibility';
        await spawn_shell(session);
        await select_row(rack, session);
        await rack.getByRole('group', { name: 'View controls' }).waitFor({ timeout });
        results.push(await scan('Session and canvas', rack));
        await rack.close();

        const settings = await open_page(SETTINGS_PAGE);
        await settings.getByRole('heading', { name: 'Directories' }).waitFor({ timeout });
        await settings.getByRole('button', { name: 'Add directory' }).click({ timeout });
        await settings.getByLabel('Display name').waitFor({ timeout });
        results.push(await scan('Directory editor', settings));

        const review = await open_page(REVIEW_PAGE);
        await review.getByRole('navigation', { name: 'View' }).waitFor({ timeout });
        results.push(await scan('Review', review));

        mkdirSync('output', { recursive: true });
        writeFileSync('output/accessibility.json', JSON.stringify(results, null, 2) + '\n');
        const rows = results.flatMap(({ screen, violations }) =>
            violations.length
                ? violations.map(({ rule, impact, help, count }) => [screen, impact, rule, count, help])
                : [[screen, '—', '—', 0, 'No findings']]
        );
        report_table('Accessibility · advisory', ['Screen', 'Impact', 'Rule', 'Nodes', 'Review'], rows);
    });
});
