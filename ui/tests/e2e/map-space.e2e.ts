import assert from 'node:assert/strict';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { map_tree_reply_schema } from '@tldrack/schemas/project-map.ts';
import records from '../../../schemas/tests/fixtures/project-map.json' with { type: 'json' };
import { map_hash } from '../../src/project-map/address.ts';
import { map_direction_reply_schema } from '@tldrack/schemas/map-direction.ts';
import fixture from '../../../schemas/tests/fixtures/map-direction.json' with { type: 'json' };
import { MAP_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, open_page, origin_repository, set_feature, start_rack, stop_rack } from './harness.ts';
import { open_map_tools } from './map-desk.ts';

const direction = map_direction_reply_schema.parse(fixture.exchange[1].reply);
const check = direction.entries.find((entry) => entry.kind === 'verification')!;
check.state = 'refuted';
check.records[0].state = check.state;
const chunk = /\/MapScene-[^/]+\.js$/;
before(async () => {
    await start_rack();
    origin_repository();
    await set_feature('project_map', true);
});
after(() => stop_rack());

async function open_map(read: typeof direction | null = direction) {
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    const picker = page.getByLabel('Project', { exact: true });
    await page.getByText('Manage projects').waitFor();
    if ((await picker.locator('option').count()) === 1) {
        await page.getByText('Manage projects').tap();
        await page.getByLabel('Repository').selectOption({ index: 1 });
        await page.getByText('Enroll repository').tap();
        await page.getByText('Manage projects').waitFor();
    }
    const id = (await picker.locator('option').nth(1).getAttribute('value'))!;
    const project = { id, label: 'Paper boats' };
    const features = direction.features.map(({ id, name, slot }) => ({ id, name, slot }));
    const requests: string[] = [];
    page.on('request', (request) => requests.push(new URL(request.url()).pathname));
    await page.route('**/map', async (route) => {
        const body = route.request().postDataJSON();
        if (body.op === 'runs')
            return route.fulfill({
                json: {
                    project,
                    next_before: null,
                    runs: [
                        {
                            source: 'src-078e6cdc9b50628f',
                            run: 'R0402-0a1b',
                            title: 'Folding queue',
                            started_at: 1000090,
                            ended_at: null,
                            read: true,
                            record: null,
                        },
                    ],
                },
            });
        if (body.op === 'project_direction' && read) return route.fulfill({ json: { ...read, project } });
        if (body.op === 'timeline_at') {
            const events = direction.entries
                .filter((entry) => entry.features.some((f) => f.feature === body.feature) && entry.at! <= (body.cutoff ?? Infinity))
                .map(({ records, at }) => ({
                    source: records[0],
                    record: null,
                    recorded: true,
                    observed_at: at,
                    revision: null,
                    detail: null,
                    files: [],
                    more: 0,
                }));
            return route.fulfill({
                json: {
                    selection: body,
                    events,
                    features,
                    version: direction.version,
                    read_at: direction.read_at,
                    gaps: [],
                    tree: null,
                    excerpt: null,
                },
            });
        }
        return route.continue();
    });
    await picker.selectOption(id);
    const grid = page.getByRole('region', { name: 'Direction', exact: true });
    await open_map_tools(page);
    await grid.getByText(read ? 'Edit feature rules' : 'Start a feature tree').waitFor();
    assert.equal(
        requests.some((path) => chunk.test(path)),
        false
    );
    assert.equal(
        await page.evaluate(() => performance.getEntriesByType('resource').some((e) => /\/MapScene-/.test(new URL(e.name).pathname))),
        false
    );
    return { page, grid, id, open: page.getByLabel('3D view', { exact: true }), pane: page.getByLabel('Linked 3D view') };
}

test('shared runs name their features and pick titled stops, and checks show their verdict', async () => {
    const { page, pane, open, grid } = await open_map();
    await open.tap();
    const run = pane.locator('details').filter({ has: page.locator('summary', { hasText: 'Shared run' }) });
    const summary = run.locator('summary');
    assert.match(await summary.innerText(), /Hull.*Sail/);
    await summary.press('Enter');
    await run.getByRole('button', { name: /Sail.*Cut a sail/ }).press('Enter');
    await grid.locator('.evidence-entry[open]', { hasText: 'Cut a sail' }).waitFor();
    const sail = pane.locator('.feature', { hasText: 'Sail' });
    assert.match(await sail.locator('summary').innerText(), /refuted/i);
    assert.match(await sail.getByRole('button', { name: /Task 0/ }).innerText(), /×.*refuted/i);
    assert.match(await sail.getByRole('button', { name: /Cut a sail/, pressed: true }).innerText(), /merge/);
    await page.close();
});

test('one mouse click, tap or Enter opens a linked grid entry and the next closes it', async () => {
    const { page, grid, open, pane } = await open_map();
    await grid.locator('[data-column=both]', { hasText: 'Hull' }).tap();
    await open.tap();
    await pane.locator('.feature').first().waitFor();
    for (const [i, kind] of ['click', 'tap', 'key'].entries()) {
        const entry = grid.locator('.evidence-entry').nth(i);
        const summary = entry.locator('summary');
        for (const expected of [true, false]) {
            if (kind === 'click') await summary.click();
            else if (kind === 'tap') await summary.tap();
            else await summary.press('Enter');
            assert.equal(await entry.evaluate((el) => el.hasAttribute('open')), expected, kind);
        }
    }
    await page.close();
});

test('the linked timeline opens in view and Forward restores later stops', async () => {
    const { page, grid, open, pane } = await open_map();
    await page.setViewportSize({ width: 390, height: 844 });
    await grid.locator('[data-column=both]', { hasText: 'Sail' }).tap();
    await open.tap();
    await pane.getByText('Open timeline', { exact: true }).tap();
    const slider = page.getByRole('slider');
    await slider.waitFor();
    const dialog = page.getByRole('dialog');
    const visible = await dialog.evaluate((el) => {
        const { top, bottom } = el.getBoundingClientRect();
        return top >= document.querySelector('header')!.getBoundingClientRect().bottom && bottom <= innerHeight + 1;
    });
    assert.equal(await slider.getAttribute('max'), '1');
    await slider.press('Home');
    await dialog.getByText('Fold a wide hull', { exact: true }).waitFor();
    const date = await dialog.getByLabel('Through date').inputValue();
    await grid.locator('[data-column=both]', { hasText: 'Hull' }).tap();
    await dialog.locator('option:checked', { hasText: 'Hull' }).waitFor({ state: 'attached' });
    assert.equal(await dialog.getByLabel('Through date').inputValue(), date);
    await page.goBack();
    await dialog.locator('option:checked', { hasText: 'Sail' }).waitFor({ state: 'attached' });
    assert.equal(await dialog.getByLabel('Through date').inputValue(), date);
    await page.goBack();
    await slider.waitFor({ state: 'detached' });
    const reads: (number | null)[] = [];
    page.on('request', (request) => {
        if (new URL(request.url()).pathname !== '/map') return;
        const body = request.postDataJSON();
        if (body.op === 'timeline_at') reads.push(body.cutoff);
    });
    await page.goForward();
    await slider.waitFor();
    assert.deepEqual(reads, [direction.entries[1].at]);
    assert.ok(visible);
    assert.equal(await slider.getAttribute('max'), '1');
    assert.equal(await slider.inputValue(), '0');
    assert.equal(await dialog.getByText('Cut a sail', { exact: true }).count(), 0);
    await slider.press('End');
    await page.getByRole('dialog').getByText('Cut a sail', { exact: true }).waitFor();
    await page.close();
});

test('the desktop grid reveals the linked timeline and explains a date before the loaded windows', async () => {
    const { page, grid, open, pane } = await open_map();
    await page.setViewportSize({ width: 1440, height: 900 });
    await open.click();
    await pane.locator('.feature').first().waitFor();
    await grid.locator('[data-column=both]', { hasText: 'Hull' }).click();
    await grid.getByText('Open timeline · Hull').click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('slider').waitFor();
    assert.ok(await dialog.evaluate((el) => el.getBoundingClientRect().bottom <= innerHeight + 1));
    await dialog.getByLabel('Through date').fill('1970-02-01');
    await pane.getByText(/Older work is known but not loaded/).waitFor();
    assert.equal(await pane.getByText(/0 plotted/).count(), 0);
    assert.equal(await pane.locator('.key').count(), 0);
    await page.close();
});

test('vertical touch on the canvas scrolls while horizontal touch turns and pinch zooms', async () => {
    const { page, open, pane } = await open_map();
    await page.setViewportSize({ width: 390, height: 844 });
    await open.tap();
    const canvas = pane.locator('canvas');
    await canvas.scrollIntoViewIfNeeded();
    const label = pane.locator('.stage span', { hasText: 'Hull' });
    await label.waitFor();
    const { x, y, width, height } = (await canvas.boundingBox())!;
    const session = await page.context().newCDPSession(page);
    async function swipe(dx: number, dy: number, pinch = false) {
        for (let i = 0; i <= 8; i++) {
            const offset = 30 + dx * i / 8;
            const touchPoints = (pinch ? [-1, 1] : [1]).map((sign) =>
                ({ x: x + width / 2 + sign * offset, y: y + height / 2 + dy * i / 8 }));
            await session.send('Input.dispatchTouchEvent', { type: i ? 'touchMove' : 'touchStart', touchPoints });
        }
        await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    }
    const position = () => pane.locator('.stage span').evaluateAll((els) => els.map((el) => el.getBoundingClientRect().left));
    const start = await position();
    await swipe(45, 0);
    const turned = await position();
    assert.notDeepEqual(turned, start);
    await swipe(10, 0, true);
    assert.notDeepEqual(await position(), turned);
    const scroll = await page.evaluate(() => scrollY);
    await swipe(0, -128);
    await page.waitForFunction((before) => scrollY > before, scroll);
    await page.close();
});

test('the grid, tapped stack, date and keyboard list follow one selection', async () => {
    const { page, grid, open, pane } = await open_map();
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.setViewportSize({ width: 1350, height: 910 });
    await grid.locator('[data-column=both]', { hasText: 'Hull' }).press('Enter');
    await open.press('Enter');
    const canvas = pane.locator('canvas');
    await pane.locator('.stage .selected', { hasText: 'Hull' }).waitFor();
    await pane.getByText('FIT', { exact: true }).click();
    const sail = pane.locator('.stage span', { hasText: 'Sail' });
    await sail.waitFor();
    const box = (await sail.boundingBox())!;
    await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2);
    await grid.locator('.chosen', { hasText: 'Sail' }).waitFor();
    const area = (await canvas.boundingBox())!;
    const x = area.x + area.width / 2,
        y = area.y + area.height / 2;
    await page.mouse.move(x - 60, y);
    await page.mouse.down();
    await page.mouse.move(x, y, { steps: 6 });
    await page.mouse.up();
    assert.equal(await pane.locator('details button[aria-pressed=true]').count(), 0);
    // After the drag, the selected label's leader starts on the newly rotated stack.
    await pane.locator('.stage .selected', { hasText: 'Sail' }).waitFor();
    const top = await pane.locator('.leaders line').first().evaluate((line) => ({
        x: Number(line.getAttribute('x1')),
        y: Number(line.getAttribute('y1')),
    }));
    await page.touchscreen.tap(area.x + top.x, area.y + top.y);
    await grid.locator('.evidence-entry[aria-current=true]').waitFor();
    const chosen = pane.locator('details button[aria-pressed=true]');
    await chosen.waitFor();
    const mark = await chosen.textContent();
    await pane.getByText('List only').press('Enter');
    assert.equal(await canvas.isVisible(), false);
    assert.equal(await chosen.textContent(), mark);
    await pane.getByText('Show 3D').tap();
    await pane.locator('.stage .selected').waitFor();
    for (const width of [1350, 820, 390]) {
        await page.setViewportSize({ width, height: 844 });
        for (const colorScheme of ['light', 'dark'] as const) {
            await page.emulateMedia({ colorScheme });
            assert.ok(await pane.evaluate((el) => el.scrollWidth <= el.clientWidth));
            assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        }
    }
    await pane.getByText('Open timeline', { exact: true }).tap();
    const slider = page.getByRole('slider');
    let release!: () => void;
    const held = new Promise<void>((resolve) => {
        release = resolve;
    });
    const arrived = page.waitForRequest(
        (request) => new URL(request.url()).pathname === '/map' && request.postDataJSON().cutoff === direction.entries[1].at
    );
    await page.route('**/map', async (route) => {
        const body = route.request().postDataJSON();
        if (body.op === 'timeline_at' && body.cutoff === direction.entries[1].at) {
            await held;
        }
        return route.fallback();
    });
    await slider.press('Home');
    await arrived;
    await pane.getByText(/^Loaded history through /).waitFor();
    await pane
        .locator('.feature', { hasText: 'Sail' })
        .getByText(/^2 plotted/)
        .waitFor();
    await slider.press('End');
    await pane
        .locator('.feature', { hasText: 'Sail' })
        .getByText(/^5 plotted/)
        .waitFor();
    release();
    await page.getByRole('dialog').getByText('Cut a sail', { exact: true }).waitFor();
    await page.getByLabel(/Only what the map knew/).check();
    await pane.getByText(/historical observations/).waitFor();
    assert.equal(await canvas.count(), 0);
    await page.getByLabel(/Only what the map knew/).uncheck();
    await canvas.waitFor();
    await open.tap();
    await pane.waitFor({ state: 'detached' });
    await page.keyboard.press('Escape');
    await grid.locator('.chosen', { hasText: 'Sail' }).waitFor();
    await page.close();
});

test('without WebGL a keyboard selection still opens the same evidence', async () => {
    const { page, open, pane, grid } = await open_map();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.evaluate(() => {
        const original = HTMLCanvasElement.prototype.getContext;
        let deny = true;
        HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, type: string, ...args: unknown[]) {
            if (type === 'webgl2' && deny) return null;
            return Reflect.apply(original, this, [type, ...args]);
        } as typeof original;
        document.addEventListener(
            'allow-webgl',
            () => {
                deny = false;
            },
            { once: true }
        );
    });
    await open.tap();
    await pane.getByText(/3D unavailable/).waitFor();
    const hull = pane.locator('.feature').filter({ has: page.getByRole('button', { name: 'Hull', exact: true }) });
    await hull.getByText(/^Latest/).press('Enter');
    await hull.getByRole('button', { name: /Fold a wide hull/ }).press('Enter');
    await grid.locator('.evidence-entry[aria-current=true]', { hasText: 'Fold a wide hull' }).waitFor();
    await hull.getByRole('button', { name: /Inspect merge/ }).waitFor();
    await page.evaluate(() => document.dispatchEvent(new Event('allow-webgl')));
    await pane.getByText('Retry 3D').tap();
    await pane.locator('.stage .selected', { hasText: 'Hull' }).waitFor();
    await pane.locator('canvas').dispatchEvent('webglcontextlost');
    await pane.getByText(/3D paused/).waitFor();
    await hull.getByRole('button', { name: /How wide/ }).press('Enter');
    await pane.locator('canvas').dispatchEvent('webglcontextrestored');
    await pane.locator('canvas').scrollIntoViewIfNeeded();
    await pane.locator('.stage .selected', { hasText: 'Hull' }).waitFor();
    await grid.locator('.evidence-entry[aria-current=true]', { hasText: 'How wide' }).waitFor();
    await page.close();
});

test('tree focus and a plotted source meet at the same citation', async () => {
    const { page, id, open, pane } = await open_map();
    const result = map_tree_reply_schema.parse(records.exchange[0].reply);
    const { page: card } = result;
    const project = { ...card.project, id };
    card.project = project;
    card.selection = { ...card.selection, project: id, known_at: null };
    for (const row of [...card.sources, ...card.records, ...card.edges]) row.project = id;
    const report = card.sources.find((source) => source.locator.kind === 'report')!;
    const step = card.sources.find((source) => source.locator.kind === 'step')!;
    const entries = structuredClone(direction.entries);
    entries[0].records[0].ref = report.id;
    entries[1].records[1].ref = step.id;
    await page.route('**/map', async (route) => {
        const body = route.request().postDataJSON();
        switch (body.op) {
            case 'project_direction':
                return route.fulfill({ json: { ...direction, project, entries } });
            case 'select':
                return route.fulfill({ json: card });
            case 'tree':
                return route.fulfill({ json: result });
            case 'tried':
                return route.fulfill({
                    json: {
                        project,
                        selection: card.selection,
                        rev: card.rev,
                        read_at: card.read_at,
                        rows: [],
                        cut: false,
                        coverage: ['finding', 'review', 'lesson'].map((kind) => ({ kind, state: 'covered', reason: null })),
                    },
                });
            case 'source':
                assert.equal(body.source, report.id);
                return route.fulfill({ json: { project, source: report, excerpt: null } });
        }
        return route.fallback();
    });
    await page.evaluate((hash) => {
        location.hash = hash;
    }, map_hash(card.selection));
    await page.getByText(/Trace result/).tap();
    const tree = page.getByLabel('Decision path');
    await tree.locator('.event').first().waitFor();
    await open.tap();
    await tree.locator('.event', { hasText: 'Saved report' }).focus();
    await pane.locator('button[aria-pressed=true]', { hasText: 'Does it float?' }).waitFor();
    await pane.getByRole('button', { name: /Inspect report/ }).press('Enter');
    await page.getByRole('dialog', { name: 'Source' }).waitFor();
    await page.keyboard.press('Escape');
    await pane
        .getByRole('button', { name: /Fold a wide hull/ })
        .first()
        .press('Enter');
    await tree.locator('.linked .event', { hasText: 'Batch the folds' }).waitFor();
    await page.close();
});

test('a branch folds to one stack and a shared layer still opens its own evidence', async () => {
    const { page, pane, open, grid } = await open_map(map_direction_reply_schema.parse(fixture.exchange[9].reply));
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'dark' });
    await open.tap();
    const rows = pane.getByRole('listitem').and(pane.locator('.feature'));
    const boat = grid.getByRole('treeitem', { name: /Boat/ });
    const expand = pane.getByRole('button', { name: 'Expand Boat' });
    await expand.waitFor();
    await pane.locator('.stage span').first().waitFor();
    const stage = pane.locator('.stage');
    assert.ok((await stage.boundingBox())!.height >= 400);
    assert.ok((await stage.boundingBox())!.y < (await pane.getByRole('button', { name: 'Zoom in' }).boundingBox())!.y);
    assert.equal(await boat.getAttribute('aria-expanded'), 'false');
    assert.equal(await rows.count(), 1);
    if (process.env.SHOTS) await page.screenshot({ path: join(process.env.SHOTS, 'folded-1440.png'), scale: 'css' });
    await page.setViewportSize({ width: 390, height: 844 });
    await boat.press('ArrowRight');
    await pane.getByRole('button', { name: 'Expand Sail' }).tap();
    await pane.getByRole('button', { name: 'Expand Flag', exact: true }).tap();
    await grid.getByRole('treeitem', { name: /Flags/ }).waitFor();
    await stage.locator('span', { hasText: 'Sail' }).waitFor();
    assert.ok(await pane.locator('.controls button').evaluateAll(buttons => buttons.every(button => {
        const rect = button.getBoundingClientRect();
        return rect.width >= 44 && rect.height >= 44;
    })));
    assert.deepEqual(await rows.evaluateAll(els => els.map(el => el.getAttribute('aria-level'))), ['1', '2', '2', '3', '4']);
    await boat.press('ArrowLeft');
    await expand.waitFor();
    assert.equal(await rows.count(), 1);
    await expand.tap();
    assert.equal(await boat.getAttribute('aria-expanded'), 'true');
    await pane.getByRole('button', { name: 'Collapse Boat' }).press('Enter');
    assert.equal(await boat.getAttribute('aria-expanded'), 'false');
    assert.equal(await grid.getByRole('treeitem', { name: /Sail/ }).count(), 0);
    await pane.getByText(/Including children · 6 across both periods/).waitFor();
    await pane.getByText('6 plotted').waitFor();
    assert.equal(await rows.count(), 1);
    const label = pane.locator('.stage span', {hasText: 'Boat'});
    const box = (await label.boundingBox())!;
    await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2);
    await pane.locator('.selected-place', {hasText:'Boat'}).waitFor();
    await rows.locator('summary').press('Enter');
    await rows.getByRole('button', { name: /Cut a sail/ }).press('Enter');
    await grid.locator('.chosen', { hasText: 'Sail' }).waitFor();
    await page.emulateMedia({ colorScheme: 'light' });
    assert.equal(await boat.getAttribute('aria-expanded'), 'true');
    await pane.locator('.feature .pick[aria-pressed=true]', { hasText: 'Sail' }).waitFor();
    assert.ok(await pane.evaluate(el => el.scrollWidth <= el.clientWidth));
    await page.close();
});

test('an empty scene opens the feature editor without accepting a change', async () => {
    const { page, pane, open, grid } = await open_map(null);
    await open.tap();
    await pane.getByRole('button', { name: 'Create feature tree' }).tap();
    const dialog = page.getByRole('dialog', { name: /Feature rules/ });
    await dialog.getByRole('button', { name: 'Add feature' }).waitFor();
    assert.equal(await grid.locator('dialog[open]').count(), 1);
    assert.equal(await pane.locator('dialog').count(), 0);
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'detached' });
    assert.equal(await pane.locator('canvas').count(), 0);
    await page.close();
});

test('revocation while the chunk is in flight leaves no evidence', async () => {
    const { page, open, pane } = await open_map();
    await page.route(chunk, async (route) => {
        await set_feature('project_map', false);
        await route.continue();
    });
    await open.tap();
    await page.getByText('Project map is unavailable', { exact: true }).waitFor();
    assert.equal(await pane.count(), 0);
    await page.close();
});
