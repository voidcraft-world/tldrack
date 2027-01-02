import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import fixture from '../../../schemas/tests/fixtures/map-trial.json' with { type: 'json' };
import { MAP_PAGE } from '../../src/config/pages.ts';
import { UI_TIMEOUT_MS, ended_run, open_page, origin_repository, set_feature, start_rack, stop_rack } from './harness.ts';
import { open_map_tools } from './map-desk.ts';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

test('consent and withdrawal stay local to the project, on a keyboard and by touch', async (t) => {
    origin_repository();
    await set_feature('project_map', true);
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    const sent: string[] = [];
    page.on('request', (req) => {
        if (new URL(req.url()).pathname === '/map') sent.push(req.postDataJSON().op);
    });
    await page.getByText('Manage projects').tap();
    await page.getByLabel('Repository').selectOption({ index: 1 });
    await page.getByText('Enroll repository').tap();
    await page.getByText('Choose a project to see its indexed runs.').waitFor();
    await page.getByLabel('Project', { exact: true }).selectOption({ index: 1 });
    await open_map_tools(page);
    const pilot = page.getByRole('region', { name: 'Local pilot' });
    const open = pilot.getByRole('button', { name: /LOCAL PILOT/ });
    await open.waitFor();
    assert.ok(!sent.includes('trial'));
    await open.press('Enter');
    const begin = pilot.getByText('Start local pilot');
    await begin.waitFor();
    const switches = pilot.getByRole('switch');
    assert.equal(await switches.count(), 2);
    for (const item of await switches.all()) {
        assert.equal(await item.getAttribute('aria-checked'), 'false');
        assert.ok(await item.isDisabled());
    }
    assert.deepEqual(
        sent.filter((op) => /trial|briefs|replies|sample|pilot/.test(op)),
        ['trial']
    );
    await begin.press('Space');
    await pilot.getByText(/More evidence needed/).waitFor();
    await pilot.getByText(/A correction rate needs/).waitFor();
    assert.equal(await pilot.getByRole('switch', { checked: true }).count(), 0);
    assert.ok(!sent.includes('sample_followup'));
    const briefs = pilot.getByRole('switch', { name: /worker briefs/ });
    const replies = pilot.getByRole('switch', { name: /later replies/ });
    await briefs.press('Space');
    await pilot.getByText('Compare worker briefs · On').waitFor();
    assert.equal(await replies.getAttribute('aria-checked'), 'false');
    await replies.tap();
    await pilot.getByText('Sample turns').tap();
    await pilot.getByText(/Drew 0 turns/).waitFor();
    await pilot.getByText('Check evidence').press('Enter');
    await pilot.getByText('Later replies · clues only').waitFor();
    for (const width of [320, 390, 1280]) {
        await page.setViewportSize({ width, height: 820 });
        for (const colorScheme of ['light', 'dark'] as const) {
            await page.emulateMedia({ colorScheme });
            assert.ok(await pilot.evaluate((el) => el.scrollWidth <= el.clientWidth && document.documentElement.scrollWidth <= innerWidth));
        }
    }
    assert.doesNotMatch(await pilot.innerText(), /countdown|days? left|remaining|\d+:\d\d/i);
    await replies.tap();
    await pilot.getByText('Look at later replies · Off').waitFor();
    assert.equal(await briefs.getAttribute('aria-checked'), 'true');
    await pilot.getByText('Withdraw pilot').press('Enter');
    await pilot.getByText('Confirm withdrawal and erase data').press('Enter');
    await begin.waitFor();
    await open.tap();
    await open.tap();
    await pilot.getByText(/Starts so far · 1/).waitFor();
    assert.equal(await pilot.getByRole('switch', { checked: true }).count(), 0);
    assert.equal(sent.filter((op) => op === 'begin_trial').length, 1);
    assert.equal(sent.filter((op) => op === 'sample_followup').length, 1);

    await t.test('the ordinary close fits at 390 pixels without revealing the answer', async () => {
        await open.tap();
        await page.setViewportSize({ width: 390, height: 844 });
        const { run } = await ended_run('menu', 'Change the weekly menu?');
        await page.reload();
        await open_map_tools(page);
        await page.locator('.map-run', { hasText: run }).tap();
        await page.getByText('Trace result →').waitFor();
        const result = new URLSearchParams(new URL(page.url()).hash.slice(1)).get('record');
        assert.match(result!, /^result-/);
        await page.context().route('**/map', async (route) => {
            const { op, project } = route.request().postDataJSON();
            const note = new Map([
                ['trial', 'What is kept so far'],
                ['trial_batch', 'A question was answered since'],
                ['pilot_summary', 'No measured outcomes'],
            ]).get(op);
            if (!note) return route.continue();
            const { reply } = fixture.exchange.find((item) => item.note === note)!;
            // Use this rack's real result in the fixture's quiet reading.
            const data = JSON.stringify({ ...reply, project: { id: project, label: 'Paper boats' } });
            await route.fulfill({ contentType: 'application/json', body: data.replaceAll('result-0000000000c1', result!) });
        });
        await open.tap();
        await pilot.getByText('Check evidence', { exact: true }).tap();
        await pilot.getByText('Manual feedback', { exact: true }).tap();
        const cases = pilot.getByLabel('Case and view');
        await cases.selectOption({ index: 1 });
        await pilot.getByText(/Read the ordinary close in the rack for R0101-ab12 · S12/).waitFor();
        await pilot.getByText('decision-000000000003', { exact: true }).waitFor();
        // How wide the text is depends on the machine's own font, so a log has to say which one it was.
        const devtools = await page.context().newCDPSession(page);
        await devtools.send('DOM.enable');
        await devtools.send('CSS.enable');
        const { root } = await devtools.send('DOM.getDocument');
        const { nodeId } = await devtools.send('DOM.querySelector', { nodeId: root.nodeId, selector: 'select.cases' });
        const { fonts } = await devtools.send('CSS.getPlatformFontsForNode', { nodeId });
        const widths = await cases.evaluate((select: HTMLSelectElement) => {
            const canvas = document.createElement('canvas').getContext('2d')!;
            canvas.font = getComputedStyle(select).font;
            return { font: canvas.font, client: select.clientWidth, options: Array.from(select.options, ({ text }) => Math.round(canvas.measureText(text).width)) };
        });
        t.diagnostic(`the case select: ${fonts.map(({ familyName }) => familyName).join(', ')} ${JSON.stringify(widths)}`);
        await devtools.detach();
        assert.ok(
            await cases.evaluate((select: HTMLSelectElement) => {
                const canvas = document.createElement('canvas').getContext('2d')!;
                canvas.font = getComputedStyle(select).font;
                return Array.from(select.options).every((option) => canvas.measureText(option.text).width + 40 <= select.clientWidth);
            })
        );
        assert.ok(await pilot.evaluate((el) => el.scrollWidth <= el.clientWidth && document.documentElement.scrollWidth <= innerWidth));
        assert.doesNotMatch(await pilot.innerText(), /decided|contradicted|rating|outcome|check case|check the folds|who reads the column/i);
        await pilot.getByText('Open the evidence after deciding').tap();
        await pilot.getByText(/Check case ·/).waitFor();
        await pilot.getByText(/Check the folds/).waitFor();
        // Two decisions of the fixture are fresh and one is replay, so no reading can match them.
        for (const width of [1440, 390]) {
            await page.setViewportSize({ width, height: 844 });
            await pilot.getByText(/this batch cannot give a matched set/).waitFor();
            await pilot.getByText('Matched sets of decisions · 0 replay · 0 fresh').waitFor();
            await pilot.getByText('The views cannot be compared yet: 1 set mixes replay and fresh decisions.').waitFor();
            assert.ok(await pilot.evaluate((el) => el.scrollWidth <= el.clientWidth && document.documentElement.scrollWidth <= innerWidth));
        }
        await cases.selectOption({ index: 0 });
        assert.equal(await pilot.getByText(/Check case ·|Check the folds/).count(), 0);
    });

    await t.test('an assigned card stays a comparison in a new tab and on reload until the reader asks for the map', async () => {
        await pilot.getByLabel('Case and view').selectOption({ index: 0 });
        const [card] = await Promise.all([page.waitForEvent('popup'), pilot.getByRole('link', { name: /Result ·/ }).tap()]);
        card.setDefaultTimeout(UI_TIMEOUT_MS);
        for (const width of [390, 1440]) {
            await card.setViewportSize({ width, height: 844 });
            if (width === 1440) await card.reload();
            await card.getByText('Open report').waitFor();
            assert.doesNotMatch(await card.locator('body').innerText(), /The menu run|Trace result|Related records|IDEAS|weekly menu/i);
            assert.equal(await card.locator('a').count(), 0);
        }
        await card.getByText('Open report').tap();
        await card.getByRole('dialog').getByText(/The weekly menu reads it/).waitFor();
        await card.keyboard.press('Escape');
        await card.getByRole('dialog').waitFor({ state: 'hidden' });
        await card.getByText('Show full map').tap();
        await card.getByText('Trace result →').waitFor();
        await card.locator('.map-run', { hasText: 'The menu run' }).waitFor();
        await card.close();
    });

    await t.test('Manage projects leads straight to the comparison on first load, reload, Back and in a new tab', async () => {
        const picker = new URL(MAP_PAGE, page.url()).href;
        await page.goto(picker);
        await page.evaluate(() => localStorage.clear());
        await page.getByText('Manage projects').tap();
        const link = page.getByRole('link', { name: 'Open local pilot' });
        const start = sent.length;
        await link.tap();
        const cases = pilot.getByLabel('Case and view');
        const closed = async (tab: typeof page) => {
            await tab.getByText('Manual feedback').waitFor();
            assert.match(tab.url(), /&pilot=1$/);
            assert.doesNotMatch(await tab.locator('body').textContent() ?? '',
                /The menu run|weekly menu|Check the folds|who reads the column|Trace result|IDEAS|INDEXED RUNS|READING DIGEST|TURN CARDS/i);
            assert.equal(await tab.locator('.recap, .map-selection, .map-run').count(), 0);
        };
        await closed(page);
        await pilot.getByText('Manual feedback').tap();
        assert.equal(await cases.inputValue(), '0');
        const marks = (tab: typeof page) => tab.locator('.cases option', { hasText: '•' }).count();
        assert.equal(await marks(page), 0);
        await cases.selectOption({ index: 2 });
        await page.reload();
        await closed(page);
        await pilot.getByText('Manual feedback').tap();
        assert.equal(await cases.inputValue(), '2');
        const tab = await page.context().newPage();
        await tab.goto(page.url());
        await closed(tab);
        await tab.close();
        await page.goBack();
        await page.getByText('Manage projects').waitFor();
        await page.goForward();
        await closed(page);
        await pilot.getByText('Manual feedback').tap();
        assert.equal(await cases.inputValue(), '2');
        assert.equal(await marks(page), 0);

        // The full map, in a tab that the card opened for itself, may give every case away. Each pilot tab hears of it.
        await cases.selectOption({ index: 0 });
        const [card] = await Promise.all([page.waitForEvent('popup'), pilot.getByRole('link', { name: /Result ·/ }).tap()]);
        await card.getByText('Open report').waitFor();
        assert.equal(await marks(page), 0);
        await card.getByText('Show full map').tap();
        await card.locator('.map-run', { hasText: 'The menu run' }).waitFor();
        await page.locator('.cases option:nth-child(4)', { hasText: '•' }).waitFor({ state: 'attached' });
        assert.equal(await marks(page), 4);
        await card.close();
        const later = await page.context().newPage();
        await later.goto(page.url());
        for (const tab of [later, page]) {
            await tab.reload();
            await closed(tab);
            await tab.locator('.cases option:nth-child(4)', { hasText: '•' }).waitFor({ state: 'attached' });
            assert.equal(await marks(tab), 4);
        }
        await later.close();
        assert.ok(!sent.slice(start).some(op => ['runs', 'changes_since', 'next_questions', 'select'].includes(op)));
    });
});
