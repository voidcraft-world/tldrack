/** Run alone on the sealed rack. Compare the printed costs across runs, gate on work rather than the runner's clock. */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { setTimeout as pause } from 'node:timers/promises';
import type { Page } from 'playwright';
import { MAP_PAGE_MAX } from '@tldrack/schemas/project-map.ts';
import { MAP_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS,
    agent_session,
    bridge_json,
    current_rack,
    lead_double,
    open_blank,
    origin_repository,
    restart_bridge,
    second_repository,
    session_row,
    set_feature,
    spawn_shell,
    start_rack,
    stop_rack,
} from './harness.ts';
import { ask_map } from './map-desk.ts';
import { page_counters } from './speed-browser.ts';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

async function meter(page: Page) {
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    const session = await page.context().newCDPSession(page);
    await session.send('Performance.enable', { timeDomain: 'timeTicks' });
    await session.send('Network.setCacheDisabled', { cacheDisabled: true });
    const reads: string[] = [];
    const chunks: string[] = [];
    page.on('request', (request) => {
        const path = new URL(request.url()).pathname;
        if (path === '/map') reads.push(request.postDataJSON().op);
        if (/\/(MapScene|office-render-quality|three)-.*\.js$/.test(path)) chunks.push(path);
    });
    // One color clear per render, independent of the number of meshes in the frame.
    await page.addInitScript(() => {
        const gl = WebGL2RenderingContext.prototype;
        const clear = gl.clear;
        gl.clear = function (mask) {
            if (mask & this.COLOR_BUFFER_BIT) performance.mark('scene-frame');
            clear.call(this, mask);
        };
    });
    let last = 0;
    let frames = 0;
    async function sample(stage: string) {
        const current = await page_counters(session);
        const counts = await page.evaluate(() => ({
            frames: performance.getEntriesByName('scene-frame').length,
            bytes: (
                performance.getEntriesByType('navigation').concat(performance.getEntriesByType('resource')) as PerformanceResourceTiming[]
            )
                .filter((entry) => ['navigation', 'script', 'link', 'css'].includes(entry.initiatorType))
                .reduce((sum, entry) => sum + entry.encodedBodySize, 0),
        }));
        const drawn = counts.frames - frames;
        const result = {
            stage,
            bytes: counts.bytes,
            frames: drawn,
            reads: reads.splice(0),
            task_ms: Math.round(1000 * (current.TaskDuration! - last)),
            heap_mb: Math.round(current.JSHeapUsedSize! / 1048576),
        };
        console.log(JSON.stringify(result));
        frames = counts.frames;
        last = current.TaskDuration!;
        return result;
    }
    return { sample, chunks };
}

// Headless shells can keep both tabs visible. Drive the page's signal while leaving timers and frames free to run.
function visibility(hidden: boolean) {
    Object.defineProperties(document, {
        hidden: { configurable: true, value: hidden },
        visibilityState: { configurable: true, value: hidden ? 'hidden' : 'visible' },
    });
    document.dispatchEvent(new Event('visibilitychange'));
}

test('a busy map rests between inputs and leaves the terminal alone', async () => {
    origin_repository();
    second_repository('kites');
    await restart_bridge();
    const { repos } = await bridge_json<{ repos: { key: string }[] }>('/plugin/worktree/repos');
    assert.equal(repos.length, 2);
    const repo = repos[0]!.key;
    lead_double('map-history', repo, 'Boats', '48');
    lead_double('map-history', repos[1]!.key, 'Kites', '48');
    const session = 'folding';
    await spawn_shell(session);
    const worker = agent_session(session, current_rack().root);
    async function cold_rack(on: boolean) {
        await set_feature('project_map', on);
        const rack = await open_blank();
        const terminal = await meter(rack);
        const row = session_row(rack, session);

        await rack.goto(current_rack().url);
        await row.waitFor();
        await worker.ask('Fold the sail');
        await row.getByRole('img', { name: /working/i }).waitFor();
        await row.evaluate((el) => {
            const observer = new MutationObserver(() => {
                if (!/idle|reply ready/i.test(el.querySelector('.mark [role=img]')?.getAttribute('aria-label') ?? '')) return;
                observer.disconnect();
                performance.mark('finished');
            });
            observer.observe(el, { attributes: true, subtree: true, attributeFilter: ['aria-label'] });
            performance.mark('stop');
        });
        await worker.say('Folded');
        await row.getByRole('img', { name: /idle|reply ready/i }).waitFor();
        console.log(
            'stop_to_row_ms',
            await rack.evaluate(() => Math.round(performance.measure('stop to row', 'stop', 'finished').duration))
        );
        await rack.waitForResponse('**/snapshot');
        assert.deepEqual((await terminal.sample(on ? 'closed' : 'off')).reads, []);
        assert.deepEqual(terminal.chunks, []);
        return { rack, terminal };
    }
    await (await cold_rack(false)).rack.close();
    const { rack, terminal } = await cold_rack(true);

    const setup = await open_blank();
    await setup.goto(new URL(MAP_PAGE, current_rack().url).href);
    for (const [index, { key }] of repos.entries()) {
        await ask_map(setup, { op: 'enroll', repository: key, label: index ? 'Kites' : 'Boats', anew: false });
    }
    const { projects } = await ask_map(setup, { op: 'projects' });
    const project = projects.find((p: { label: string }) => p.label === 'Boats').id;
    const changes = { op: 'changes_since', project, limit: MAP_PAGE_MAX };
    const start = performance.now();
    const first = await ask_map(setup, changes);
    console.log('first_batch_ms', Math.round(performance.now() - start), 'changes', first.total);
    assert.ok(first.next_after && first.total > MAP_PAGE_MAX);
    const { records } = await ask_map(setup, { op: 'select', project, ref: null, known_at: null, limit: MAP_PAGE_MAX });
    assert.equal(records.length, 96);
    const features = Array.from({ length: 12 }, (_, i) => ({ id: 'new-' + (i + 1), name: 'Fold ' + i, globs: [] }));
    const overrides = records.map(({ id }: { id: string }, i: number) => ({
        record: id,
        path: null,
        features: [features[i % features.length]!.id, features[(i + 1) % features.length]!.id],
    }));
    await ask_map(setup, { op: 'commit_features', project, press: 'fold-rules', if_version: 0, features, overrides });
    lead_double('map-history', repo, 'Later', '1');
    const more = await ask_map(setup, { ...changes, since: first.since, rev: first.rev, after: first.next_after });
    assert.equal(more.total, first.total);
    assert.doesNotMatch(JSON.stringify([first, more, records]), /Kites|Later/);
    await ask_map(setup, { op: 'acknowledge_through', project, through: first.rev, if_rev: first.reviewed_rev });
    const later = await ask_map(setup, changes);
    assert.equal(later.since, first.rev);
    assert.match(JSON.stringify(later.changes), /Later 0 S2/);
    // Real writes from another tab must never detach a split from the snapshot already on the grid.
    async function write_idea(press: string) {
        const { idea } = await ask_map(setup, {
            op: 'pin',
            project,
            press,
            title: 'Check the folds',
            detail: null,
            test: null,
            owner: null,
            origin: null,
            scope: null,
            revisit: null,
            evidence: [records[0].id],
        });
        return idea.rev as number;
    }

    const map = await open_blank();
    const { sample, chunks } = await meter(map);
    await map.goto(new URL(MAP_PAGE, current_rack().url).href);
    const picker = map.getByLabel('Project', { exact: true });
    await picker.waitFor();
    await map.evaluate(visibility, true);
    await picker.waitFor({ state: 'detached' });
    await pause(250);
    assert.equal(chunks.length, 0);
    await map.evaluate(visibility, false);
    await picker.selectOption(project);
    const grid = map.getByRole('region', { name: 'Direction', exact: true });
    await map.getByText('Search, tools & 3D').press('Enter');
    await grid.getByText('Edit feature rules').waitFor();
    await map.locator('button:enabled', { hasText: 'Refresh recap' }).waitFor({ state: 'attached' });
    assert.equal(chunks.length, 0);
    const opened = await sample('open');
    assert.equal(opened.reads.filter((op) => op === 'project_direction').length, 1);
    const before_split = await write_idea('fold-before');
    const split = map.getByLabel('3D view', { exact: true });
    await split.press('Enter');
    const pane = map.getByLabel('Linked 3D view');
    const canvas = pane.locator('canvas');
    await canvas.scrollIntoViewIfNeeded();
    await pane.locator('.stage span').first().waitFor();
    const names = await pane.locator('.stage span').allInnerTexts();
    assert.ok(names.length && names.every(name => name.includes('Fold ')));
    const drawn = await sample('split');
    assert.ok(drawn.frames > 0);
    assert.deepEqual(drawn.reads, []);
    assert.ok((await write_idea('fold-after')) > before_split);
    await setup.close();
    assert.ok(chunks.some((path) => path.includes('/MapScene-')));
    assert.equal(await pane.locator('.feature').count(), features.length);
    assert.equal(await pane.locator('.feature details button').count(), 2 * records.length);
    const cell = grid.locator('[data-column=both]').first();
    await cell.focus();
    await map.evaluate(() =>
        addEventListener(
            'keydown',
            (event) => {
                function painted() {
                    if (document.querySelector('.direction-grid .chosen')) {
                        requestAnimationFrame(() => performance.measure('key to paint', { start: event.timeStamp }));
                    } else requestAnimationFrame(painted);
                }
                requestAnimationFrame(painted);
            },
            { once: true }
        )
    );
    await map.keyboard.press('Enter');
    await grid.locator('.chosen').waitFor();
    await map.waitForFunction(() => performance.getEntriesByName('key to paint').length > 0);
    console.log('key_to_paint_ms', await map.evaluate(() => Math.round(performance.getEntriesByName('key to paint')[0]!.duration)));
    await pause(300);
    const active = await sample('active');
    assert.ok(active.frames > 0);
    assert.deepEqual(active.reads, []);
    await pause(600);
    const still = await sample('settled');
    assert.equal(still.frames, 0);
    assert.deepEqual(still.reads, []);
    const history_reads: number[] = [];
    map.on('request', (request) => {
        if (new URL(request.url()).pathname !== '/map') return;
        const body = request.postDataJSON();
        if (body.op === 'feature_history' || body.op === 'project_direction') history_reads.push(body.cutoff);
    });
    await grid.getByText('Include earlier and excluded work', { exact: true }).click();
    await grid.getByText('Refresh direction and load history', { exact: true }).click();
    await grid.getByText(/entries loaded/).waitFor();
    await canvas.scrollIntoViewIfNeeded();
    await pane.locator('.stage span').first().waitFor();
    assert.ok(Number.isInteger(history_reads[0]));
    assert.deepEqual(history_reads, Array(3).fill(history_reads[0]));
    assert.deepEqual((await sample('history')).reads, ['feature_history', 'project_direction', 'feature_history']);
    await map.evaluate(visibility, true);
    await canvas.waitFor({ state: 'detached' });
    await pause(600);
    const hidden = await sample('hidden');
    assert.equal(hidden.frames, 0);
    assert.deepEqual(hidden.reads, []);
    await map.evaluate(visibility, false);
    await canvas.scrollIntoViewIfNeeded();
    await pane.locator('.stage span').first().waitFor();
    await grid.getByRole('tree', { name: 'Feature activity' }).waitFor();
    assert.equal(await cell.getAttribute('aria-current'), 'true');
    const recovery = await sample('return');
    assert.equal(recovery.reads.filter((op) => op === 'project_direction').length, 1);
    assert.equal(recovery.reads.filter((op) => op === 'runs').length, 1);
    assert.deepEqual(recovery.reads.filter((op) => ['changes_since', 'next_questions', 'remember_focus'].includes(op)), []);
    await map.getByRole('button', { name: 'Open project recap' }).press('Enter');
    await map.locator('button:enabled', { hasText: 'Refresh recap' }).waitFor({ state: 'attached' });
    assert.equal((await sample('recap')).reads.filter((op) => op === 'changes_since').length, 1);
    for (const colorScheme of ['dark', 'light'] as const) {
        await map.emulateMedia({ colorScheme });
        await pane.locator('.stage .selected').waitFor();
    }
    // The same features under three parents. Folding is drawn from the read that is on the page, and rests after it.
    const { latest, features: flat, overrides: placed } = await ask_map(map, { op: 'features', project });
    const nested = flat.map(({ id, name, globs }: { id: string; name: string; globs: string[] }, i: number) => ({
        id,
        name,
        globs,
        parent: i < 3 ? null : flat[i % 3].id,
    }));
    await ask_map(map, { op: 'commit_features', project, press: 'fold-nested', if_version: latest, features: nested, overrides: placed });
    await map.getByText(/Periods & filters/).click();
    await map.getByText('Refresh direction', { exact: true }).click();
    const branches = grid.locator('[role=treeitem][aria-expanded=false]');
    await branches.nth(2).waitFor();
    await canvas.scrollIntoViewIfNeeded();
    await pane.locator('.stage span').first().waitFor();
    await sample('nested');
    assert.equal(await pane.locator('.feature').count(), 3);
    await branches.first().press('ArrowRight');
    await pane.locator('.feature').nth(5).waitFor();
    await pause(300);
    assert.deepEqual((await sample('branch opened')).reads, []);
    await pause(600);
    const folded = await sample('settled again');
    assert.equal(folded.frames, 0);
    assert.deepEqual(folded.reads, []);
    assert.deepEqual((await terminal.sample('alongside map')).reads, []);
    await map.close();
    await rack.waitForResponse('**/snapshot');
    assert.deepEqual((await terminal.sample('closed again')).reads, []);
});
