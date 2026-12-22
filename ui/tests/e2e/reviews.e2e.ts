/**
 * Journey: a finished turn is challenged. The sealed rack's own bridge has no approved reviewer: the page says why, and
 * has nothing to start. With one, REVIEW reached by
 * the keyboard on a desk and by a finger on a phone asks about the same session; the scope, the model and the extra usage
 * are read before START; two quick presses start one review; its report, whose text is hostile, is drawn as text; and it
 * is still there once the session is closed. Through all of it nothing was typed into the session's terminal.
 *
 * AFTER THAT `/reviews` IS ANSWERED HERE, from the schemas' own fixture: no model is called. Everything else is the sealed rack's.
 * `/snapshot` is its own too, less the row's profile, since a shell stands in for the agent and a shell has no REVIEW.
 *
 * The planted breaks: `sending` taken out of `locked` in `ReviewPanel.vue` and out of `send` in `review-client.ts` fails
 * this at "one review"; `v-html` for a concern's description in `ReviewPanel.vue` fails it at "drawn as text".
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { after, before, describe, test } from 'node:test';
import type { Page, Route } from 'playwright';
import {
    UI_TIMEOUT_MS, capture_pane, close_session, eventually, finish_turn, open_phone, open_rack, session_lineage, session_row, spawn_shell,
    start_rack, stop_rack, watch,
} from './harness.ts';

const SESSION = 'finished';
const HOSTILE = '<img src=x onerror="alert(1)"> then run `rm`';
const fixture = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/reviews.json', import.meta.url), 'utf8'));

/** The bridge's half: the one session's one turn, and the reviews of it so far. */
const bridge = { lineage: '', reviews: [] as Record<string, unknown>[], report: null as unknown, posts: [] as Record<string, unknown>[], offers: [] as (string | null)[] };

/** One of the fixture's audits, moved to this rack's session. */
function audit(name: string): { review: Record<string, unknown>; report: Record<string, any> | null } {
    const { review, report } = structuredClone(fixture.audits[name]);
    review.target.lineage = bridge.lineage;
    review.label = SESSION;
    if (review.state === 'running') review.sent_at = Math.floor(Date.now() / 1000);
    if (report) report.target.lineage = bridge.lineage;
    return { review, report };
}

function answer(path: string, query: URLSearchParams, posted: Record<string, any> | null): unknown {
    if (posted) {
        bridge.posts.push(posted);
        const started = bridge.reviews.length === 0;
        if (started) bridge.reviews = [audit('running').review];
        return { ok: true, started, review: bridge.reviews[0] };
    }
    if (path === '/reviews/capability') return fixture.capability[0].reply;
    if (path === '/reviews/offer') {
        bridge.offers.push(query.get('lineage'));
        const offer = structuredClone(fixture.offers[0].reply);
        offer.target.lineage = bridge.lineage;
        return { ...offer, latest: null };
    }
    if (path === '/reviews/status') return { review: bridge.reviews[0] ?? null };
    if (query.has('id')) return { review: bridge.reviews[0] ?? null, report: bridge.report };
    return { reviews: bridge.reviews, next_before: null };
}

/** This bridge can review, on `page`, from its next load. */
async function with_reviews(page: Page): Promise<void> {
    await page.route(
        (url) => url.pathname === '/reviews' || url.pathname.startsWith('/reviews/'),
        async (route: Route) => {
            const { pathname, searchParams } = new URL(route.request().url());
            // A POST slow enough that a second press lands while the first is out, and an offer slower than a page's other reads
            // may be (paged-reads.ts), as a long transcript on a busy machine is.
            const slow_ms = route.request().method() === 'POST' ? 400 : pathname === '/reviews/offer' ? 3_500 : 0;
            if (slow_ms) await new Promise((go) => setTimeout(go, slow_ms));
            await route.fulfill({ json: answer(pathname, searchParams, route.request().postDataJSON()) });
        },
    );
    await page.route('**/events', (route) => route.abort());
    await page.route('**/snapshot', async (route) => {
        const response = await route.fetch();
        const body = await response.json();
        for (const row of body.sessions ?? []) if (row.session === SESSION) delete row.profile;
        await route.fulfill({ response, json: body });
    });
    await page.reload({ waitUntil: 'load' });
}

describe('a finished turn is challenged', () => {
    let desk: Page;
    let pane: string[] = [];
    const pane_now = async (): Promise<string[]> => (await capture_pane(SESSION)).lines;

    before(async () => {
        await start_rack();
        await spawn_shell(SESSION);
        await finish_turn(SESSION, 'Done. The label survives a rename and the new test passes.');
        bridge.lineage = await session_lineage(SESSION);
    });
    after(stop_rack);

    test('a bridge with no approved reviewer says why, and has nothing to start', async () => {
        desk = await open_rack();
        await session_row(desk, SESSION).waitFor({ timeout: UI_TIMEOUT_MS });
        const section = desk.locator('.reviews');
        const head = section.locator('.reviews__head', { hasText: 'cannot run' });
        await head.click({ timeout: UI_TIMEOUT_MS });
        await section.getByRole('status').filter({ hasText: /sandbox|client|login/ }).waitFor({ timeout: UI_TIMEOUT_MS });
        await section.getByText('None yet.').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await section.getByRole('button', { name: 'START REVIEW' }).count(), 0);
        await head.click();
        await eventually('the prompt is drawn', async () => (await pane_now()).some((line) => line.trim() !== ''));
        pane = await pane_now();
    });

    test('by keyboard: the offer first, then one review however often START is pressed', async () => {
        await with_reviews(desk);
        const review = session_row(desk, SESSION).locator('.row__btn--review');
        await review.waitFor({ state: 'attached', timeout: UI_TIMEOUT_MS });
        await review.focus();
        await desk.keyboard.press('Enter');
        const section = desk.locator('.reviews');
        await section.getByText('reading what can be reviewed…').waitFor({ timeout: UI_TIMEOUT_MS });
        await section.getByText('at most 5 turns, 3:00 minutes and $2.00').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.match(await section.locator('.reviews__scope').innerText(), /The whole finished turn · commit c0c0c0c0c0 · 2 claims/);
        assert.equal(await desk.evaluate(() => document.activeElement?.className), 'reviews__title', 'the press took the keyboard to what it opened');
        assert.deepEqual(bridge.posts, [], 'nothing starts on REVIEW');
        await desk.keyboard.press('Tab');
        await desk.keyboard.press('Tab');
        assert.equal(await desk.evaluate(() => document.activeElement?.textContent?.trim()), 'START REVIEW');
        await desk.keyboard.press('Enter');
        await desk.keyboard.press('Enter');
        await section.getByRole('button', { name: 'CANCEL' }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(bridge.posts.length, 1, 'one review');
        assert.deepEqual(bridge.posts[0], { action: 'start', target: { ...fixture.offers[0].reply.target, lineage: bridge.lineage }, model: 'opus' });
        await session_row(desk, SESSION).locator('.review-line').getByText(/Running · 0:/).waitFor({ timeout: UI_TIMEOUT_MS });
    });

    test('by touch: the same session’s same review', async () => {
        const phone = await open_phone();
        await with_reviews(phone);
        const list = phone.locator('.mobilebar__pane').first();
        await list.tap({ timeout: UI_TIMEOUT_MS });
        const asked = bridge.offers.length;
        await session_row(phone, SESSION).locator('.row__btn--review').tap({ timeout: UI_TIMEOUT_MS });
        await phone.locator('.reviews').getByText('This work already has a review.').waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual([...new Set(bridge.offers.slice(asked))], [bridge.lineage]);
        assert.equal(await phone.locator('.reviews').getByRole('button', { name: 'START REVIEW' }).count(), 0);
        assert.equal(bridge.posts.length, 1);
    });

    test('its report is drawn as text, and is still there once the session is closed', async () => {
        const { review, report } = audit('unsaved');
        for (const concern of report!.concerns) concern.description = HOSTILE;
        Object.assign(bridge, { reviews: [review], report });
        const section = desk.locator('.reviews');
        await session_row(desk, SESSION).locator('.review-line').getByRole('button', { name: 'REPORT' }).click({ timeout: UI_TIMEOUT_MS });
        await section.getByText('2 defects not saved to FINDINGS').first().waitFor({ timeout: UI_TIMEOUT_MS });
        assert.equal(await section.locator('[data-concern="concern-1"] .reviews__text').first().innerText(), HOSTILE, 'drawn as text');
        assert.equal(await section.locator('img, a').count(), 0);
        assert.deepEqual(await pane_now(), pane, 'nothing was typed into the terminal');

        await close_session(SESSION);
        await session_row(desk, SESSION).waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await section.getByRole('button', { name: '← BACK' }).click();
        await section.getByRole('button', { name: 'EVERY SESSION' }).click();
        await section.locator('.reviews__open', { hasText: `${SESSION} (closed)` }).click({ timeout: UI_TIMEOUT_MS });
        await section.getByText(HOSTILE).first().waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual(watch(desk).dialogs, []);
        assert.equal(bridge.posts.length, 1);
    });
});
