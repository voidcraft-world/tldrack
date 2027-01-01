/**
 * The morning after a run: one press on the row of the session that led it opens that run, on the desk and on a phone.
 * The bridge has restarted since and no run is open, so the row knows its run from the store alone.
 *
 * The planted break: `meet` in `bridge/tldrack/lead/service.py` does nothing, and the first press opens the picker with no
 * run to place.
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import {
    UI_TIMEOUT_MS, agent_session, close_session, come_back, current_rack, ended_run, eventually, open_phone, open_rack, origin_repository,
    restart_bridge, review_double, second_repository, select_row, session_row, set_feature, snapshot, spawn_shell, start_rack, stop_rack, watch,
} from './harness.ts';

const LEAD = 'menu';
const timeout = UI_TIMEOUT_MS;

/** `session` ends a turn that is judged done, with no worktree to its name: once seen, its row is in COMPLETE. */
async function finishes(session: string): Promise<void> {
    const agent = agent_session(session, current_rack().root);
    await agent.ask('Is the menu done?');
    await agent.say('It is done.');
}

/** The finished sessions are behind their band's head until it is pressed. */
const show_finished = (rack: Page) => rack.locator('.row__complete-head .row__fold[aria-expanded="false"]').click({ timeout });

const launcher = (rack: Page, session: string) => session_row(rack, session).getByRole('button', { name: `Open PROJECT MAP for ${session}` });

/** A row draws its actions under the pointer. */
async function press(rack: Page, session: string): Promise<void> {
    await session_row(rack, session).hover({ timeout });
    await launcher(rack, session).click({ timeout });
}

async function open_map(rack: Page, session: string): Promise<Page> {
    const [map] = await Promise.all([rack.waitForEvent('popup', { timeout }), press(rack, session)]);
    watch(map);
    return map;
}

describe('an ended run opens from its row', () => {
    let page: Page;
    let run: string;
    let address: string;
    let map: Page;
    const shown = (at: Page) => at.locator('.map-run[aria-current="true"]', { hasText: run });
    const question = (at: Page) => at.getByText('Choose the project for this run.');

    before(async () => {
        await start_rack({ reviewer: 'double' });
        origin_repository();
        second_repository('bakery');
        review_double.checkmark(true);
        await set_feature('project_map', true);
        ({ run } = await ended_run(LEAD, 'Should the weekly menu change too?'));
        await spawn_shell('plain');
        await restart_bridge();
        await finishes(LEAD);
        await finishes('plain');
        page = await open_rack();
        await show_finished(page);
    });
    after(() => stop_rack());

    test('the row names its run and reads as no live one', async () => {
        const row = (await snapshot()).sessions.find(({ session }) => session === LEAD)!;
        const lead = row.lead as Record<string, unknown>;
        assert.equal(lead.run, null);
        assert.equal(lead.last_run, run);
        assert.ok(!JSON.stringify(row).includes(`The ${LEAD} run`), 'an id, and no word of the run');
    });

    test('with two projects the first press asks for one, and the run is there', async () => {
        map = await open_map(page, 'plain');
        for (const index of [1, 2]) {
            await map.getByRole('button', { name: 'Manage projects' }).click({ timeout });
            await map.getByRole('combobox', { name: 'Repository' }).selectOption({ index }, { timeout });
            await map.getByRole('button', { name: 'Enroll repository' }).click({ timeout });
            await map.getByRole('button', { name: 'Manage projects' }).waitFor({ timeout });
        }
        assert.equal(await question(map).count(), 0, 'a session that never led names no run');
        await press(page, LEAD);
        await question(map).waitFor({ timeout });
        const picker = map.getByLabel('Project', { exact: true });
        const names = await picker.locator('option').allTextContents();
        assert.equal(names.length, 3);
        await picker.selectOption({ index: names.findIndex((name) => name && !/^Choose|bakery/.test(name.trim())) }, { timeout });
        await shown(map).waitFor({ timeout });
        address = map.url();
    });

    test('a second press for the run that is open keeps it', async () => {
        const loaded = map.waitForEvent('load', { timeout });
        await press(page, LEAD);
        await loaded;
        await shown(map).waitFor({ timeout });
        assert.equal(map.url(), address);
        assert.equal(await question(map).count(), 0);
    });

    test('the same press on a phone, from the completed row', async () => {
        const phone = await open_phone();
        await phone.locator('.mobilebar__pane', { hasText: 'LIST' }).tap({ timeout });
        await show_finished(phone);
        const button = launcher(phone, LEAD);
        await button.waitFor({ timeout });
        assert.equal(phone.viewportSize()!.width, 390);
        assert.equal(await phone.locator('.plan__map').count(), 0, 'the PLAN card needs the canvas, which a phone does not draw');
        const [touch] = await Promise.all([phone.waitForEvent('popup', { timeout }), button.tap({ timeout })]);
        await question(touch).waitFor({ timeout });
        await touch.getByLabel('Project', { exact: true }).selectOption(new URLSearchParams(new URL(address).hash.slice(1)).get('project')!, { timeout });
        await shown(touch).waitFor({ timeout });
        assert.equal(touch.url(), address);
        for (const colorScheme of ['dark', 'light'] as const) {
            await touch.emulateMedia({ colorScheme });
            await shown(touch).waitFor({ timeout });
            assert.ok(await touch.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        }
        await touch.close();
        await phone.close();
    });

    test('a session that takes the name does not open the run of the one before it', async () => {
        await close_session(LEAD);
        await spawn_shell(LEAD);
        await finishes(LEAD);
        await eventually('the new session is on the rack', async () => {
            const row = (await snapshot()).sessions.find(({ session }) => session === LEAD);
            return row?.live === true && !row.lead;
        });
        await come_back(page);
        await select_row(page, LEAD);
        const loaded = map.waitForEvent('load', { timeout });
        await press(page, LEAD);
        await loaded;
        await map.getByText('Choose a project to see its indexed runs.').waitFor({ timeout });
        assert.equal(new URL(map.url()).hash, '');
    });

    test('with the switch off no row offers it', async () => {
        await set_feature('project_map', false);
        await come_back(page);
        await launcher(page, LEAD).waitFor({ state: 'detached', timeout });
        assert.equal(await page.getByRole('button', { name: /PROJECT MAP/ }).count(), 0);
        assert.deepEqual(watch(page).problems(), []);
    });
});
