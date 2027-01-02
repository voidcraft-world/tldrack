/** A decision path says what the records say: a session's draft, a report that was edited, and a step that its lead gave up. */
import assert from 'node:assert/strict';
import { appendFileSync, globSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import type { MapSelectReply } from '@tldrack/schemas/project-map.ts';
import { MAP_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, close_step, current_rack, eventually, launched_lead, open_page, origin_repository, post_from_pane, set_feature,
    snapshot, spawned_worker, start_rack, stop_rack,
} from './harness.ts';
import { open_map_tools } from './map-desk.ts';

// The worktrees of its workers are where the reviewer's double says (`spawned_worker`).
before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

const REASON = 'The yearly list grew to 40 MB.';

test('a draft, an edited report and an abandoned step each say what they are', async () => {
    origin_repository();
    await set_feature('project_map', true);
    await set_feature('shared_memory', true);
    const map = await open_page(MAP_PAGE);
    map.setDefaultTimeout(UI_TIMEOUT_MS);
    await map.getByText('Manage projects').click();
    await map.getByLabel('Repository').selectOption({ index: 1 });
    await map.getByText('Enroll repository').click();
    await map.getByText('Choose a project to see its indexed runs.').waitFor();
    const project = await map.getByLabel('Project', { exact: true }).locator('option').nth(1).getAttribute('value');

    const lead = await launched_lead('menu');
    const { run } = await lead.lead<{ run: string }>('start', { title: 'The menu run', plan_text: '# Menu\n\nFind what is slow.' });
    await lead.lead('step', { steps: [
        { id: 'S1', title: 'What makes the menu slow', brief: 'Measure it.', kind: 'report' },
        { id: 'S2', title: 'List a year of menus', brief: 'Write one list.', kind: 'report' },
    ] });
    const worker = await spawned_worker('menu-s1', lead, run, 'S1');
    await eventually('the rack recognises the reporting worker', async () =>
        (await snapshot()).sessions.some((row) => row.session === worker.session && !!row.worker));
    const seen = 'Two identical reads for the same item.';
    await post_from_pane('menu-s1', '/findings', [{
        submission_id: 'menu-reads', description: 'The menu is read twice', impact: 'Longer wait',
        evidence: [{ text: seen }], next_check: 'Count the reads again',
    }]);
    await worker.lead('report', { text: '# Found\n\nEach row is read twice.\n' });
    const ask = async <T>(body: object) => (await post_from_pane<T>('menu-s1', '/map', [body]))[0]!;
    const { runs: [row] } = await ask<{ runs: Array<{ source: string }> }>({ op: 'runs', project });
    const page = await ask<MapSelectReply>({ op: 'select', project, ref: row!.source, known_at: null });
    const origin = page.sources.find(({ locator }) => locator.kind === 'step' && locator.step === 'S1')!.id;
    await ask({
        op: 'propose', press: 'press-menu-1', project, title: 'Read each row once?', detail: null, test: null, owner: null,
        origin, scope: null, revisit: null, evidence: [],
    });
    await close_step(lead, worker, 'S1');
    await lead.lead('abandon', { step: 'S2', reason: REASON });
    const [saved] = globSync(join(current_rack().root, '**', run, '**', 'S1.md'));
    appendFileSync(saved!, '\nOne more line.\n');

    await map.getByLabel('Project', { exact: true }).selectOption(project!);
    await open_map_tools(map);
    await map.getByRole('button', { name: /INDEXED RUNS/ }).press('Enter');
    await map.locator('.map-run', { hasText: 'The menu run' }).click();
    await map.locator('.related', { hasText: 'idea · Draft · Read each row once?' }).waitFor();
    const address = map.url();
    await map.getByText('Trace result →').click();
    await map.locator('.coverage', { hasText: 'report · revision changed' }).waitFor();
    await map.locator('button.event', { hasText: 'Read each row once?' }).getByText('idea · Draft').waitFor();
    await map.locator('button.event', { hasText: 'Unverified claim' }).press('ArrowRight');
    await map.locator('.details', { hasText: 'Stale · revision changed' }).waitFor();
    await map.getByText('1 step set aside by the lead').click();
    const aside = map.getByRole('region', { name: 'Set aside by the lead' });
    for (const words of ['List a year of menus', 'Reason · ' + REASON, 'no recorded link']) await aside.getByText(words).waitFor();
    const report = map.locator('li', { has: map.locator('button.event', { hasText: 'Unverified claim' }) });
    await report.locator('.tried-row').getByText(seen).waitFor();
    assert.equal(map.url(), address);
    assert.ok(!JSON.stringify(await snapshot()).includes(seen));
    for (const width of [1400, 390]) {
        await map.setViewportSize({ width, height: 900 });
        await report.locator('button.event').press('ArrowLeft');
        assert.equal(await report.locator('.tried-row').count(), 0);
        await map.keyboard.press('ArrowRight');
        await report.getByText(seen).waitFor();
        if (process.env.SHOTS) await map.screenshot({ path: join(process.env.SHOTS, `path-${width}.png`), fullPage: true });
        assert.ok(await map.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    await aside.getByText('Inspect step').click();
    await map.getByRole('dialog').getByText(REASON).waitFor();
});
