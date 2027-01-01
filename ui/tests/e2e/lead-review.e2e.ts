/**
 * Journey: a coordinator's reviews, from its run's start to its end, on the PLANS page. Its launch chose one step and the final
 * review. The bridge is stopped while the step's review runs: the step closes as it would have, that call stays used, and nobody
 * asks for it again. The run ends, and its plan still shows both reviews, the report and what each one used.
 *
 * Beside it: a run whose launch chose nothing, on a plan that asks for a review in its own text, starts none and its plan says
 * nothing of any. And reviews that were chosen for another plan are said to be not bound, and why.
 *
 * THE REVIEWER IS A DOUBLE, and so are the launch and the spawn (`lead_double.py` says what they leave out). Every route and
 * store is the bridge's own. It says nothing of whether a model finds a defect. Each mode, each moment a bridge can die, and
 * the merges: `bridge/tests/test_lead_review_restart.py`.
 *
 * And a page that stays open follows a run by its own polls: `/lead/state` shares its reads inside one answer and keeps none for
 * the next (`bridge/tldrack/lead/state_reuse.py`), so a run, a worker's death, a hold and its release each show with no reload.
 *
 * Planted break: serve no `ended_runs` in `bridge/tldrack/lead/service.py` `state_view`, and the test of the final review fails.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { after, before, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import { DECISIONS_PAGE, PLANS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, close_session, close_step, eventually, held_restart, launched_lead, open_page, push_plan, restart_bridge, review_double, set_feature, spawned_worker, start_rack,
    stop_and_start_bridge, stop_rack, watch, type RunSession,
} from './harness.ts';

const { base } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8'));
const STEP = '2.1';
const said = { change: 'Parse the timeline off the main thread.', done_when: 'The report says what the move takes.' };
const steps = base.steps.map((step: { id: string }) => (step.id === STEP ? { ...step, ...said } : step));
const PLAN = { ...base, rules: 'Review every step and run a final audit.', steps };
const CHOICE = { plan_version: 1766400000, steps: [STEP], final: true, model: 'opus', calls_max: 2, list_usd_max: 2, wait_seconds: 60 };

const tile = (page: Page, file: string): Locator => page.locator('.plans__tile', { hasText: file });
const shows = (within: Locator, text: string | RegExp): Promise<void> => within.getByText(text).first().waitFor({ timeout: UI_TIMEOUT_MS });

/** A run on the plan at `path`, its one step a report on the plan's step, with a worker on it. */
async function run_on(lead: RunSession, path: string): Promise<{ worker: Worker }> {
    const { run } = await lead.lead<{ run: string }>('start', { title: 'Load', plan_path: path, plan_text: JSON.stringify(PLAN), whole_plan: true });
    await lead.lead('step', { steps: [{ id: 'S1', title: 'Moving the parsing', brief: 'Say what it takes.', plan_step: STEP, kind: 'report' }] });
    return { worker: await spawned_worker(`${lead.session}-s1`, lead, run, 'S1') };
}

const report = (worker: RunSession): Promise<unknown> => worker.lead('report', { text: '# Found\n\nParsing takes 80 ms of the load.\n' });

type Worker = Awaited<ReturnType<typeof spawned_worker>>;

describe('a coordinator’s reviews', () => {
    let page: Page;
    let chosen: RunSession;

    before(async () => {
        await start_rack({ reviewer: 'double' });
        await set_feature('adversarial_review', true);
        page = await open_page(PLANS_PAGE);
    });
    after(stop_rack);

    /** What the plan in `file` says of its run's reviews, as a page opened now reads it: its poll is a wait of seconds. */
    async function reviews_on(file: string): Promise<Locator> {
        await page.reload({ waitUntil: 'load' });
        await tile(page, file).waitFor({ timeout: UI_TIMEOUT_MS });
        return tile(page, file).locator('.plan-reviews');
    }

    test('a run that chose none starts none, and reviews not bound to a run say so', async () => {
        const plain = await launched_lead('plain');
        const key = await push_plan('/work/app/plans/plain.html', PLAN);
        const { worker } = await run_on(plain, '/work/app/plans/plain.html');
        await report(worker);
        await close_step(plain, worker, 'S1');
        await shows(await reviews_on('plain.html'), /Manual only/);
        await plain.lead('end');

        const other = await launched_lead('other', { plan_key: key, choice: CHOICE });
        await push_plan('/work/app/plans/other.html', PLAN);
        await other.lead('start', { title: 'Other', plan_path: '/work/app/plans/other.html', plan_text: JSON.stringify(PLAN), whole_plan: true });
        const unbound = await reviews_on('other.html');
        await shows(unbound.locator('.plan-reviews__unbound'), /do not apply to this run: they were chosen for another plan/);
        assert.equal(await tile(page, 'plain.html').locator('.plan-reviews').count(), 0, 'and once it has ended there is nothing to say');
        assert.deepEqual(review_double.packets(), []);
    });

    test('a restart waits for a step’s review; a bridge that is stopped cuts it off: it stays used, and the step closes', async () => {
        const path = '/work/app/plans/chosen.html';
        chosen = await launched_lead('chosen', { plan_key: await push_plan(path, PLAN), choice: CHOICE });
        const { worker } = await run_on(chosen, path);
        await shows(await reviews_on('chosen.html'), /0 of 2 used/);
        review_double.hold(true);
        await report(worker);
        await eventually('the step’s review was sent', async () => review_double.packets().length === 1);
        await shows((await reviews_on('chosen.html')).locator(`[data-target="${STEP}"]`), 'Running');
        assert.match(await held_restart(), /because it is busy: reviewing/);
        stop_and_start_bridge();
        review_double.hold(false);
        const reviews = await reviews_on('chosen.html');
        await shows(reviews.locator(`[data-target="${STEP}"]`), 'Incomplete: the bridge stopped while it ran · cost not known');
        await shows(reviews, /1 of 2 used/);
        await close_step(chosen, worker, 'S1');
        assert.equal(review_double.packets().length, 1, 'not asked for again');
    });

    test('the final review runs once, and its plan keeps the report and the usage after the end and a restart', async () => {
        const said = await chosen.lead<{ state: string; final_review: { state: string } }>('end');
        assert.deepEqual([said.state, said.final_review.state], ['ended', 'finished']);
        await assert.rejects(chosen.lead('end'), /40[39]/);
        await restart_bridge();
        const reviews = await reviews_on('chosen.html');
        await shows(reviews, /2 of 2 used/);
        const final = reviews.locator('[data-target="final"]');
        await shows(final, /Clean: every claim held.* · \$0(\.00)? at list price/);
        assert.equal(review_double.packets().length, 2);
        const [opened] = await Promise.all([page.waitForEvent('popup', { timeout: 3_000 }).catch(() => page), final.getByRole('link').click()]);
        await opened.locator('.reviews__more > summary').click({ timeout: UI_TIMEOUT_MS });
        await shows(opened.locator('.reviews'), /CLAIMS CHECKED/);
        assert.deepEqual(watch(page).dialogs, []);
    });

    test('an open page follows a run with no reload: its plan, a worker that dies, a hold and its release', async () => {
        const path = '/work/app/plans/open.html';
        await push_plan(path, PLAN);
        await page.reload({ waitUntil: 'load' });
        const card = tile(page, 'open.html');
        await shows(card, 'START COORDINATOR');
        const lead = await launched_lead('open');
        const { worker } = await run_on(lead, path);
        await shows(card, /^COORDINATOR R/);
        await shows(card, 'on it: open, open-s1');
        await close_session(worker.session);
        await shows(card, /^on it: open$/);

        const inbox = await open_page(DECISIONS_PAGE);
        await lead.lead('hold', { reason: 'the operator said stop here' });
        const held = inbox.locator('.decisions__group', { hasText: lead.session }).locator('.fui-tag', { hasText: /^HELD/ });
        await held.waitFor({ timeout: UI_TIMEOUT_MS });
        await lead.lead('resume', { operator_said: 'go on' });
        await held.waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await lead.lead('abandon', { step: 'S1', reason: 'its worker is gone' });
        await lead.lead('end');
        await shows(card, 'START COORDINATOR');
    });
});
