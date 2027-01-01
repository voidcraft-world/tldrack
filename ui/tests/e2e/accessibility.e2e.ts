import { AxeBuilder } from '@axe-core/playwright';
import { mkdirSync, writeFileSync } from 'node:fs';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { FINDINGS_PAGE, PLAYBOOKS_PAGE, REVIEW_PAGE, SETTINGS_PAGE, STATS_PAGE } from '../../src/config/pages.ts';
import { report_table } from '../report-table.ts';
import {
    UI_TIMEOUT_MS, board_hands, build_playbook, come_back, open_page, open_rack, origin_repository, post_from_pane, review_double, save_directories,
    select_row, set_feature, spawn_shell, start_rack, step_says, step_session_in, stop_rack, taught_lesson,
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

/** What FIX, RESOLVE ALL FIXED, MAKE A LESSON and the FIX of a lesson draw, on the open findings page: eight screens. */
async function scan_fixes(session: string, findings: Page, results: Awaited<ReturnType<typeof scan>>[]): Promise<void> {
    const timeout = UI_TIMEOUT_MS;
    const act = (name: string) => findings.locator(`[data-act="${name}"]`).first();
    const tab = (name: string): Promise<void> => findings.getByRole('tab', { name }).click({ timeout });
    const [again, fixed] = ['The first test fails while the database is down', 'The export clock is late'] as const;
    const report = { impact: 'It costs a rerun', evidence: [{ text: 'Seen in the import' }], next_check: 'Repeat it' };
    const saved = async (id: string, description: string, more: object = {}): Promise<string> =>
        (await post_from_pane<{ id: string }>(session, '/findings', [{ ...report, submission_id: `journey-fixes-${id}`, description, ...more }]))[0]!.id;
    origin_repository();
    const pull = 'https://github.com/example/shop/pull/12';
    review_double.github({ [pull]: 'landed' });
    const problem = await saved('0001', again);
    for (const id of ['0002', '0003']) await saved(id, again, { repeats: problem });
    await post_from_pane(session, '/findings/fix', [{ submission_id: 'journey-claim-0001', id: await saved('0004', fixed), ref: pull }]);

    await tab('FINDINGS');
    await findings.locator('.problems__open', { hasText: again }).click({ timeout });
    await findings.locator('[data-act="make-lesson"]:enabled').waitFor({ timeout });
    results.push(await scan('Findings · MAKE A LESSON', findings));
    await act('show-fixed').click({ timeout });
    await findings.locator('.fixed__row', { hasText: fixed }).waitFor({ timeout });
    results.push(await scan('Findings · RESOLVE ALL FIXED', findings));
    await act('close-fixed').click({ timeout });

    const lesson = await taught_lesson(problem, { cue: 'a step runs the tests', lesson: 'Start the database first.' });
    review_double.hold(true); // the job stays at work
    await act('fix-all').click({ timeout });
    await findings.locator('[data-act="start-fixes"]:enabled').waitFor({ timeout });
    results.push(await scan('Findings · What FIX starts', findings));
    await act('then-merge').check({ timeout });
    await findings.locator('[data-act="start-fixes"]:enabled', { hasText: 'THEN MERGE' }).waitFor({ timeout });
    results.push(await scan('Findings · What FIX starts, then merges', findings));
    await act('start-fixes').click({ timeout });
    await findings.locator('[data-view="fixing"]').click({ timeout });
    await findings.locator('.problems__standing', { hasText: 'Working' }).first().waitFor({ timeout });
    await findings.locator('.pane [data-act="dont-merge"]').waitFor({ timeout });
    results.push(await scan('Findings · Fix jobs', findings));
    await findings.locator('.pane__head button').click({ timeout });
    await act('more').click({ timeout });
    await findings.locator('.more__items').waitFor({ timeout });
    results.push(await scan('Findings · Rows and the menu', findings));
    await findings.keyboard.press('Escape');
    await tab('LESSONS');
    await come_back(findings);
    await findings.locator(`[data-card="${lesson}"]`).waitFor({ timeout });
    await findings.locator('[data-view="all"]').click({ timeout });
    results.push(await scan('Lessons · List and detail', findings));
    await act('fix').click({ timeout });
    await findings.locator('[data-act="start-fixes"]:enabled').waitFor({ timeout });
    results.push(await scan('Lessons · What FIX starts', findings));
    await act('close-start').click({ timeout });
    review_double.hold(false);
}

describe('accessibility on the sealed rack', () => {
    before(async () => {
        await start_rack({ reviewer: 'double', lesson_draw: 0, scene: true }); // a playbook run needs an agent, and no model; the scan reads the canvas too
    });
    after(async () => {
        await stop_rack();
    });

    test('all twenty-one screens can be inspected, violations are advisory', async () => {
        const timeout = UI_TIMEOUT_MS;
        for (const key of ['shared_memory', 'lead_lessons', 'adversarial_review', 'session_tell']) await set_feature(key, true);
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
        await findings.getByRole('button', { name: 'Recent reviews' }).click({ timeout });
        await findings.getByText('None yet. REVIEW on a finished').waitFor({ timeout });
        results.push(await scan('Findings · automatic reviews', findings));
        for (const [tab, words] of [
            ['LESSONS', 'No finished run to reflect on.'],
            ['MEMORY', 'A label can be empty'],
            ['MESSAGES', 'No messages yet.'],
        ] as const) {
            await findings.getByRole('tab', { name: tab }).click({ timeout });
            await findings.getByText(words).waitFor({ timeout });
            results.push(await scan(`Findings page · ${tab}`, findings));
        }

        await scan_fixes(session, findings, results);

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
