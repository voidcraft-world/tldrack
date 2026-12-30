/**
 * Journey: the operator types an answer to a coordinator's question while its run goes on around it. A second question, a new
 * step, a worker that exits, a review setting and a withdrawal each show on the rack and on the PLANS page, and the words, the
 * cursor and the question they answer stay as they were.
 *
 * NO POLL CAN SHOW IT. The pages open with every timer of `LEAD_POLL_MS` swallowed, the one that both of them read the runs on,
 * so what shows was told of by the bridge (`bridge/tldrack/lead/shown.py`). A bridge that restarted is found by the stream.
 *
 * Planted break: leave `decisions` out of `SHOWN` in `bridge/tldrack/lead/shown.py`, and the first question never shows.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { LEAD_POLL_MS } from '../../src/agent-rack/lead-client.ts';
import { PLANS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, bridge_json, close_session, eventually, launched_lead, open_page, open_rack, push_plan, restart_bridge, select_row, spawned_worker,
    start_rack, stop_rack, type RunSession,
} from './harness.ts';

const { base } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8'));
const PATH = '/work/app/docs/plans/hinted.html';

/** Load `page` again with no timer of the LEAD poll's period. */
async function without_polls(page: Page): Promise<void> {
    await page.addInitScript((period) => {
        const real = window.setInterval.bind(window) as (...args: unknown[]) => number;
        Object.assign(window, { setInterval: (run: unknown, ms?: number, ...rest: unknown[]) => (ms === period ? 0 : real(run, ms, ...rest)) });
    }, LEAD_POLL_MS);
    await page.reload({ waitUntil: 'load' });
}

describe('a run that changes while the operator answers it', () => {
    let lead: RunSession;
    let rack: Page;
    let plans: Page;

    before(async () => {
        await start_rack();
        await push_plan(PATH, base);
        lead = await launched_lead('boss');
        [rack, plans] = [await open_rack(), await open_page(PLANS_PAGE)];
        await Promise.all([without_polls(rack), without_polls(plans)]);
        await select_row(rack, 'boss');
    });
    after(stop_rack);

    const tile = () => plans.locator('.plans__tile', { hasText: 'hinted.html' });
    const question = (title: string) => rack.locator('.lead__item', { hasText: title });
    const field = () => rack.locator('.lead__answer input');
    const ask = async (title: string): Promise<string> => (await lead.lead<{ key: string }>('escalate', { title, detail: '', blocking: true })).key;

    test('everything around the draft moves and the draft does not, and SEND answers the question it was typed for', async () => {
        const { run } = await lead.lead<{ run: string }>('start', { title: 'Load', plan_path: PATH, plan_text: JSON.stringify(base), whole_plan: true });
        await tile().getByRole('button', { name: /^COORDINATOR R/ }).waitFor({ timeout: UI_TIMEOUT_MS });
        const first = await ask('Which store?');
        await question('Which store?').getByRole('button', { name: 'ANSWER' }).click({ timeout: UI_TIMEOUT_MS });
        await field().pressSequentially('Use the');

        const second = await ask('Which queue?');
        await question('Which queue?').waitFor({ timeout: UI_TIMEOUT_MS });
        await rack.keyboard.type(' small');
        await lead.lead('step', { steps: [{ id: 'S1', title: 'Moving the parsing', brief: 'Say what it takes.', plan_step: '2.1', kind: 'report' }] });
        const worker = await spawned_worker('boss-s1', lead, run, 'S1');
        // The double writes the step from another process, whose commit no bridge hears: the bridge's own next one tells of both.
        await worker.lead('ask', { text: 'Which file?', blocking: true });
        await tile().getByText('on it: boss, boss-s1').waitFor({ timeout: UI_TIMEOUT_MS });
        await close_session(worker.session);
        await tile().getByText(/^on it: boss$/).waitFor({ timeout: UI_TIMEOUT_MS });
        await rack.keyboard.type(' one');
        await lead.lead('escalate', { withdraw: second, reason: 'settled' });
        await question('Which queue?').waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });

        assert.equal(await field().inputValue(), 'Use the small one');
        assert.ok(await field().evaluate((input) => input === document.activeElement), 'the cursor stayed in the answer');
        const [sent] = await Promise.all([
            rack.waitForRequest((request) => new URL(request.url()).pathname === '/inbox/answer'),
            field().press('Enter'),
        ]);
        assert.deepEqual(sent.postDataJSON(), { key: first, kind: 'text', answer: 'Use the small one' });
        await question('Which store?').waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
    });

    test('a bridge that restarted is read again, the draft is still there, and the next question shows', async () => {
        await ask('Which cache?');
        await question('Which cache?').getByRole('button', { name: 'ANSWER' }).click({ timeout: UI_TIMEOUT_MS });
        await field().fill('Keep it');
        await restart_bridge();
        await eventually('the bridge serves the run', async () => (await bridge_json<{ runs: unknown[] }>('/lead/state')).runs.length === 1);
        await ask('Which log?');
        await question('Which log?').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await field().inputValue(), 'Keep it');
    });
});
