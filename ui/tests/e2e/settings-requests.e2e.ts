/**
 * An agent asks for changes to the settings, and the operator decides with one press: on the rack, in the browser that keeps one
 * of them, and on a phone. What the bridge refuses: `bridge/tests/test_settings_routes.py`.
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { bridge_json, eventually, open_page, open_phone, open_rack, run_in_pane, session_row, spawn_shell, start_rack, stop_rack, UI_TIMEOUT_MS, watch } from './harness.ts';

interface Listed {
    key: string;
    value: string | number | boolean | null;
}
const values = async (...keys: string[]): Promise<Listed['value'][]> => {
    const { settings } = await bridge_json<{ settings: Listed[] }>('/settings');
    return keys.map((key) => settings.find((row) => row.key === key)!.value);
};
/** File a request from the agent's own pane, and return its id: the first word that the command prints. */
async function ask(session: string, why: string, ...changes: string[]): Promise<string> {
    const { status, stdout, stderr } = await run_in_pane(session, ['settings', 'request', ...changes, '--why', why]);
    assert.equal(status, 0, stderr);
    return stdout.split('\n')[0]!.trim();
}
const card_of = (page: Page, id: string) => page.locator(`[data-request="${id}"]`);
/** Its buttons take a press: for a moment after it appears or moves they do not (`SettingsRequestCard.vue`). */
const ready = (page: Page, id: string): Promise<void> => card_of(page, id).locator('.asks__btn[aria-disabled="false"]').first().waitFor();
async function shot(page: Page, name: string): Promise<void> {
    if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}/${name}.png` });
}
const fits = (page: Page): Promise<boolean> => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);

describe('an agent’s request to change settings', () => {
    before(async () => {
        await start_rack();
        await spawn_shell('asker');
    });
    after(async () => {
        await stop_rack();
    });

    test('three of the bridge and one of the browser: one is unticked, the rest applied in one press', async () => {
        const rack = await open_rack();
        const settings = await open_page('settings.html#layout');
        await eventually('the browser said its settings', async () => (await bridge_json<{ browsers: object[] }>('/settings')).browsers.length > 0);
        const keys = ['session_inspector', 'rack_metrics', 'incident_capture', 'browser.density'];
        const before = await values(...keys);
        assert.equal(before[3], 'dense');
        const wanted = before.slice(0, 3).map((value) => (value ? 'off' : 'on'));
        const id = await ask('asker', 'to see why a session waits', ...wanted.map((value, at) => `${keys[at]}=${value}`), 'browser.density=compact');

        const card = card_of(rack, id);
        await card.waitFor({ timeout: UI_TIMEOUT_MS });
        await card.getByText('to see why a session waits').waitFor();
        await card.getByText('THIS BROWSER').waitFor();
        await session_row(rack, 'asker').getByTitle(/asks to change settings/).first().waitFor();
        assert.deepEqual(await values(...keys), before, 'nothing changed by asking');
        await ready(rack, id);
        await card.getByRole('checkbox').nth(2).uncheck();
        await shot(rack, 'card-desktop');
        await card.getByRole('button', { name: 'Apply 3' }).click();
        await card.getByText('LEFT AS IT WAS').waitFor();
        await eventually('three rows say applied', async () => (await card.getByText('APPLIED', { exact: true }).count()) === 3);
        await ready(rack, id);
        await shot(rack, 'card-desktop-applied');

        const now = [!before[0], !before[1], before[2], 'compact'];
        await eventually('the list agrees', async () => JSON.stringify(await values(...keys)) === JSON.stringify(now));
        await settings.waitForFunction(() => (document.querySelector('[data-setting="browser.density"]') as HTMLSelectElement | null)?.value === 'compact');
        const { stdout } = await run_in_pane('asker', ['settings', 'status', id, '--json']);
        const said = JSON.parse(stdout) as { state: string; settled: boolean; lines: { key: string; outcome: string }[] };
        assert.deepEqual([said.state, said.settled], ['decided', true]);
        assert.deepEqual(said.lines.map(({ key, outcome }) => [key, outcome]), keys.map((key, at) => [key, at === 2 ? 'declined' : 'applied']));

        await card.getByRole('button', { name: 'Close' }).click();
        await card.waitFor({ state: 'detached' });
        await session_row(rack, 'asker').getByTitle(/asks to change settings/).first().waitFor({ state: 'detached' });
        assert.deepEqual([...watch(rack).problems(), ...watch(settings).problems()], []);
        await settings.close();
        await rack.close();
    });

    test('to move the canvas: the card goes along with the pane it stands in', async () => {
        const rack = await open_rack();
        for (const [placement, pane] of [['under', '.canvas--under'], ['column', '.canvas--column']] as const) {
            const id = await ask('asker', 'for a wider look', `browser.canvas_placement=${placement}`);
            const card = card_of(rack, id);
            await card.waitFor({ timeout: UI_TIMEOUT_MS });
            await ready(rack, id);
            await card.getByRole('button', { name: /^Set / }).press('Enter');
            await rack.locator(pane).locator(`[data-request="${id}"]`).getByText('APPLIED', { exact: true }).waitFor();
            await rack.waitForFunction(() => document.activeElement?.hasAttribute('data-close')); // the keyboard went along
            await card.getByRole('button', { name: 'Close' }).click();
            await card.waitFor({ state: 'detached' });
        }
        assert.deepEqual(watch(rack).problems(), []);
        await rack.close();
    });

    test('on a phone and in Settings: a marked change waits for its own tick, and a request that was asked again is another card', async () => {
        const phone = await open_phone();
        await phone.getByRole('group', { name: 'Pane' }).getByRole('button', { name: 'LIST' }).click(); // a phone opens on the terminal
        const settings = await open_page('settings.html#features', 'phone');
        const [quiet = null, watching = null] = await values('quiet_turns', 'code_watch');
        const flipped = (value: Listed['value']): string => (value ? 'off' : 'on');
        const first = await ask('asker', 'the first way', 'auto_cleanup=on', `quiet_turns=${flipped(quiet)}`);
        await card_of(phone, first).waitFor({ timeout: UI_TIMEOUT_MS });
        const id = await ask('asker', 'finished worktrees pile up', 'auto_cleanup=on', `code_watch=${flipped(watching)}`);
        const card = card_of(phone, id);
        await card.waitFor({ timeout: UI_TIMEOUT_MS });
        await card_of(phone, first).waitFor({ state: 'detached' });
        assert.equal(await card.getByRole('checkbox', { name: 'Automatic cleanup' }).isChecked(), false);
        await card.getByText('ACTS ALONE').waitFor();
        await ready(phone, id);
        await shot(phone, 'card-390');
        assert.equal(await fits(phone), true);

        const there = card_of(settings, id);
        await there.waitFor({ timeout: 2 * UI_TIMEOUT_MS });
        await ready(settings, id);
        await shot(settings, 'settings-390');
        assert.equal(await fits(settings), true);
        // By keyboard alone: the tick, then the button after it.
        await there.getByRole('checkbox', { name: 'Automatic cleanup' }).press('Space');
        await there.getByRole('button', { name: 'Apply 2' }).press('Enter');
        await eventually('two rows say applied', async () => (await there.getByText('APPLIED', { exact: true }).count()) === 2);
        assert.deepEqual(await values('auto_cleanup', 'code_watch'), [true, !watching]);
        await card.waitFor({ state: 'detached' });

        const last = await ask('asker', 'one more', 'auto_cleanup=off');
        await card_of(phone, last).getByRole('button', { name: 'Dismiss' }).click();
        await card_of(phone, last).waitFor({ state: 'detached' });
        assert.deepEqual(await values('auto_cleanup'), [true]);
        assert.deepEqual([...watch(phone).problems(), ...watch(settings).problems()], []);
    });
});
