import { AxeBuilder } from '@axe-core/playwright';
import { mkdirSync, writeFileSync } from 'node:fs';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { FINDINGS_PAGE, PLAYBOOKS_PAGE, REVIEW_PAGE, SETTINGS_PAGE, STATS_PAGE } from '../../src/config/pages.ts';
import { report_table } from '../report-table.ts';
import {
    UI_TIMEOUT_MS, board_hands, build_playbook, open_page, open_rack, post_from_pane, save_directories, select_row, set_feature, spawn_shell, start_rack,
    step_says, step_session_in, stop_rack,
} from './harness.ts';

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
        await start_rack({ reviewer: 'double', lesson_draw: 0 }); // a playbook run needs an agent, and no model
    });
    after(async () => {
        await stop_rack();
    });

    test('all thirteen screens can be inspected, violations are advisory', async () => {
        const timeout = UI_TIMEOUT_MS;
        for (const key of ['shared_memory', 'lead_lessons', 'adversarial_review']) await set_feature(key, true);
        const rack = await open_rack();
        await rack.getByText('No tmux sessions').waitFor({ timeout });
        await rack.locator('.review-counts').getByText('Nothing waits for you.').waitFor({ timeout });
        const results = [await scan('Rack', rack)];

        const session = 'journey-accessibility';
        await spawn_shell(session);
        await select_row(rack, session);
        await rack.getByRole('group', { name: 'View controls' }).waitFor({ timeout });
        results.push(await scan('Session and canvas', rack));
        await rack.close();

        const bug = { description: 'Renaming a board drops its label', impact: 'It reads wrong until a reload', evidence: [{ text: 'Seen in the preview' }] };
        await post_from_pane(session, '/findings', [{ ...bug, submission_id: 'journey-label-0001', next_check: 'Rename any board' }]);
        await post_from_pane(session, '/memory', [{ op: 'set', scope: 'rack', key: 'observations/labels', if_rev: 0, value: 'A label can be empty' }]);
        const findings = await open_page(`${FINDINGS_PAGE}#findings`);
        await findings.locator('.problems__open', { hasText: bug.description }).click({ timeout });
        await findings.locator('.pane').getByText(bug.impact).waitFor({ timeout });
        results.push(await scan('Findings', findings));
        for (const [tab, words] of [
            ['LESSONS', 'No finished run to reflect on.'],
            ['REVIEWS', 'None yet. Start one with REVIEW'],
            ['MEMORY', 'A label can be empty'],
        ] as const) {
            await findings.getByRole('tab', { name: tab }).click({ timeout });
            await findings.getByText(words).waitFor({ timeout });
            results.push(await scan(`Findings page · ${tab}`, findings));
        }

        const settings = await open_page(SETTINGS_PAGE);
        await settings.getByRole('heading', { name: 'Directories' }).waitFor({ timeout });
        await settings.getByRole('button', { name: 'Add directory' }).click({ timeout });
        await settings.getByLabel('Display name').waitFor({ timeout });
        results.push(await scan('Directory editor', settings));

        const stats = await open_page(STATS_PAGE);
        await stats.getByRole('heading', { name: 'Accounts' }).waitFor({ timeout });
        results.push(await scan('Stats', stats));

        const review = await open_page(REVIEW_PAGE);
        await review.getByRole('navigation', { name: 'View' }).waitFor({ timeout });
        results.push(await scan('Review', review));

        const [fern, moss] = (await save_directories('fern', 'moss')) as [string, string];
        await set_feature('playbooks', true);
        const board = await open_page(PLAYBOOKS_PAGE);
        await board.getByRole('button', { name: 'Update dependencies' }).waitFor({ timeout });
        results.push(await scan('Playbook starters', board));
        await build_playbook(board, 'Morning round', [
            { directory: fern, title: 'Water the fern', instruction: 'Give it a cup.' },
            { directory: moss, title: 'Mist the moss', instruction: 'Mist it twice.', after: ['Water the fern'] },
        ]);
        await board.getByRole('button', { name: 'RUN', exact: true }).click({ timeout });
        await board.getByRole('form', { name: 'Start a run' }).waitFor({ timeout });
        results.push(await scan('Playbook editor', board));
        await board.getByRole('button', { name: 'START THE RUN' }).click({ timeout });
        await board.locator('.step .question').waitFor({ timeout: 45_000 }); // its first turn is over: one step waits for a person
        results.push(await scan('Playbook run', board));
        const { step, press, run_is } = board_hands(board);
        await step('Mist the moss').click({ timeout });
        await press('SKIP');
        const agent = await step_session_in(fern);
        await step_says(agent, 'caveat', 'The can leaks');
        await step_says(agent, 'done', 'One cup');
        await run_is('done');
        await board.getByRole('button', { name: 'KEEP', exact: true }).waitFor({ timeout });
        results.push(await scan('Playbook learned', board));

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
