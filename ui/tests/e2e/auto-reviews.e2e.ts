/**
 * Journey: reviews that nobody starts. The operator switches them on with one press on FINDINGS, which also switches on what they
 * need. A session then opens a pull request, as an agent does with `gh pr create`, and with no further press it is reviewed once,
 * its bug is a row of FINDINGS, and the line on top says what that used. A pull request of documents is skipped. Paused, and one
 * opened meanwhile is sent nowhere, also after they run again. FIX on a bug of a pull request that is still open waits for it. And
 * Settings has the same switch and the same numbers.
 *
 * EVERY PART OF THE WAY IS THE BRIDGE'S OWN, from the hook to the row. THE REVIEWER AND GITHUB ARE DOUBLES: owned by
 * `scripts/review_double.py` — see the note there. `bridge/tests/test_auto_reviews.py` has the cases that a browser adds nothing to.
 *
 * The planted break: `self._arm(session, called=True)` taken out of `note_tool` in `bridge/tldrack/auto_reviews.py` fails this at
 * "its review starts with no press". A pause is held in more than one place, so each has its own case in the bridge's tests.
 */
import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, afterEach, before, beforeEach, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import { REVIEWS_AUTO_ROUTE, review_answer_schema, review_auto_schema, review_packet_schema, type ReviewAuto } from '@tldrack/schemas/reviews.ts';
import { FINDINGS_PAGE, SETTINGS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, agent_session, bridge_json, current_rack, eventually, git_in, open_page, review_double, set_feature, spawn_shell, start_rack,
    stop_rack, watch, type AgentSession, type MergeablePull,
} from './harness.ts';

const SESSION = 'labels';
const SLUG = 'tide-tools/board';
const BUG = 'An empty label is counted as a label.';
/** A pass of the bridge comes every 20 seconds where nothing wakes it. */
const PASS_MS = 60_000;

const auto_view = async (): Promise<ReviewAuto> => review_auto_schema.parse(await bridge_json(REVIEWS_AUTO_ROUTE));
const link = (number: number): string => `https://github.com/${SLUG}/pull/${number}`;

describe('a pull request is reviewed by itself', () => {
    let page: Page;
    let strip: Locator;
    let agent: AgentSession;
    let repo = '';
    const pulls: Record<string, MergeablePull> = {};

    /** What an agent does from a branch to its pull request. */
    async function open_pull(number: number, title: string, path: string, content: string): Promise<void> {
        const branch = `fix/change-${number}`;
        git_in(repo, 'switch', '-q', '-c', branch, 'main');
        await agent.ask(`${title}.`);
        agent.write(path, content);
        const head = agent.commit(title, path);
        await agent.runs('gh pr create --fill');
        pulls[link(number)] = { state: 'open', branch, head, title, body: 'One change.', files: [path], opened: new Date().toISOString() };
        review_double.github(pulls);
        agent.ran('gh pr create --fill', link(number));
        await agent.say('The pull request is open.');
    }
    const row_of = async (number: number) => (await auto_view()).recent.find((one) => one.number === number);

    before(async () => {
        await start_rack({ reviewer: 'double' });
        await spawn_shell(SESSION);
        repo = join(current_rack().root, 'board');
        mkdirSync(join(repo, 'src'), { recursive: true });
        writeFileSync(join(repo, 'src/labels.ts'), 'export const labels = new Map<string, string>();\n');
        git_in(repo, 'init', '-q', '-b', 'main');
        git_in(repo, 'add', '-A');
        git_in(repo, 'commit', '-q', '-m', 'Before');
        git_in(repo, 'remote', 'add', 'origin', `https://github.com/${SLUG}.git`);
        git_in(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD');
        agent = agent_session(SESSION, repo);
        review_double.hold(true);
    });
    after(stop_rack);

    let broken = '';
    beforeEach(() => assert.ok(!broken, `not run: "${broken}" failed before it`));
    afterEach((step) => {
        if (!step.passed) broken ||= step.name;
    });

    test('they are off on a new rack, and one press runs them with what they need', async () => {
        assert.deepEqual([(await auto_view()).on, (await auto_view()).needs], [false, ['adversarial_review', 'shared_memory']]);
        await open_pull(20, 'Say what a label is', 'src/what.ts', 'export const what = 1;\n');
        await set_feature('shared_memory', true); // FINDINGS is a page once it has something to show
        page = await open_page(`${FINDINGS_PAGE}#findings`);
        watch(page);
        strip = page.getByRole('region', { name: 'Automatic reviews' });
        const toggle = strip.getByRole('switch', { name: 'Auto-reviews' });
        await strip.getByText('PAUSED').waitFor({ timeout: UI_TIMEOUT_MS });
        await strip.getByText(/Adversarial review/).waitFor({ timeout: UI_TIMEOUT_MS }); // what else the press switches on
        await toggle.click({ timeout: UI_TIMEOUT_MS });
        await strip.getByText('RUNNING', { exact: true }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual([(await auto_view()).on, (await auto_view()).needs], [true, []]);
    });

    test('a pull request is opened, and its review starts with no press', async () => {
        await open_pull(21, 'Count the labels', 'src/count.ts', "import { labels } from './labels.ts';\n\nexport const count_labels = (): number => labels.size;\n");
        await eventually('its packet was sent', async () => review_double.packets().length === 1, { timeout_ms: PASS_MS });
        const packet = review_packet_schema.parse(review_double.packets()[0]);
        assert.deepEqual([packet.target.scope, packet.target.turn, packet.target.revision], ['pull_request', 'pr-21', pulls[link(21)]!.head]);
        await strip.getByText('#21 Count the labels').first().waitFor({ timeout: PASS_MS });
        const read = packet.evidence[0]!.id;
        const claim = { task: packet.tasks[0]!.id, evidence: [read] };
        review_double.answers(review_answer_schema.parse({
            coverage: packet.tasks.map(({ id }) => ({ task: id, verdict: id === claim.task ? 'refuted' : 'held', checked: 'Read the change.', evidence: [read] })),
            concerns: [{
                ...claim, kind: 'defect', location: 'src/count.ts, its only function', description: BUG, impact: 'The number on the board is wrong.',
                example: 'A board with one empty label says 1.', next_check: 'Count an empty label.',
            }],
        }));
        review_double.hold(false);
    });

    test('its bug is a row of FINDINGS, and the line says what it used', async () => {
        const row = page.locator('.problems__row', { hasText: BUG });
        await row.waitFor({ timeout: PASS_MS });
        await row.getByText('#21').waitFor({ timeout: UI_TIMEOUT_MS });
        const { today } = await auto_view();
        assert.deepEqual([today.reviews, today.bugs, today.unknown], [1, 1, 0]);
        await eventually('the line has the review and its bug', async () => /1\s*\/\s*40\s*today[\s\S]*1\s*bug/.test(await strip.innerText()), { timeout_ms: PASS_MS });
        assert.equal(await row_of(20), undefined, 'opened before they ran: no business of theirs');
    });

    test('FIX on it waits for the pull request, and says so', async () => {
        const row = page.locator('.problems__row', { hasText: BUG });
        await row.getByRole('button', { name: /^FIX/ }).click({ timeout: UI_TIMEOUT_MS });
        const start = page.locator('[data-act="start-fixes"]');
        await page.locator('.start').getByText(`Starts once ${SLUG}#21 is merged`).waitFor({ timeout: UI_TIMEOUT_MS });
        // That pull request is of no repository this rack serves, so where the agent works is the operator's to say.
        await page.locator('.start [data-start] select').selectOption({ index: 1 });
        await eventually('START can be pressed', async () => start.isEnabled());
        await start.click({ timeout: UI_TIMEOUT_MS });
        await page.locator('[data-view="fixing"]').click({ timeout: UI_TIMEOUT_MS });
        await row.getByText('starts once the pull request it was found in is merged').waitFor({ timeout: PASS_MS });
        const { jobs } = await bridge_json<{ jobs: { state: string; held: string | null; session: unknown }[] }>('/fixes');
        assert.deepEqual(jobs.map(({ state, held, session }) => [state, held, session]), [['queued', 'pull_open', null]]);
    });

    test('a pull request of documents is skipped', async () => {
        await open_pull(22, 'Explain the labels', 'labels.md', '# Labels\n');
        await eventually('it is skipped', async () => (await row_of(22))?.reason === 'docs_only', { timeout_ms: PASS_MS });
        assert.equal(review_double.packets().length, 1);
    });

    test('paused, nothing is sent, also for what was opened meanwhile once they run again', async () => {
        await strip.getByRole('switch', { name: 'Auto-reviews' }).click({ timeout: UI_TIMEOUT_MS });
        await strip.getByText('PAUSED').waitFor({ timeout: UI_TIMEOUT_MS });
        await open_pull(23, 'Name the labels', 'src/name.ts', 'export const name = 1;\n');
        await new Promise((later) => setTimeout(later, 8_000)); // a pass that follows a call comes every 3 seconds
        await strip.getByRole('switch', { name: 'Auto-reviews' }).click({ timeout: UI_TIMEOUT_MS });
        await strip.getByText('RUNNING', { exact: true }).waitFor({ timeout: UI_TIMEOUT_MS });
        await open_pull(24, 'Sort the labels', 'src/sort.ts', 'export const sort = 1;\n');
        review_double.answers(null);
        await eventually('the next one is reviewed', async () => (await row_of(24))?.state === 'sent', { timeout_ms: PASS_MS });
        assert.equal(await row_of(23), undefined);
        // The row says `sent` once the launch is under way; the double's packet comes a moment later.
        await eventually('its packet is there', async () => review_double.packets().length >= 2, { timeout_ms: PASS_MS });
        assert.equal(review_double.packets().length, 2, 'one launch for each of the two that were opened while they ran');
    });

    test('START NOW ends the wait, and the button goes with it', async () => {
        const row = page.locator('.problems__row', { hasText: BUG });
        await row.getByRole('button', { name: 'START NOW' }).click({ timeout: UI_TIMEOUT_MS });
        await row.getByText('starts once the pull request it was found in is merged').waitFor({ state: 'detached', timeout: PASS_MS });
        assert.equal(await row.getByRole('button', { name: 'START NOW' }).count(), 0);
        const { jobs } = await bridge_json<{ jobs: { state: string; held: string | null }[] }>('/fixes');
        assert.equal(jobs.length, 1);
        assert.ok(!jobs[0]!.held?.startsWith('pull_'), `held: ${jobs[0]!.held}`);
    });

    test('Settings has the same switch and the same numbers', async () => {
        const settings = await open_page(`${SETTINGS_PAGE}#features`);
        const cell = settings.locator('.auto-setting');
        await eventually('two of forty today', async () => /2\s*\/\s*40\s*today/.test(await cell.innerText()), { timeout_ms: PASS_MS });
        const toggle = settings.locator('[data-setting="auto_reviews"]');
        await toggle.click({ timeout: UI_TIMEOUT_MS });
        await eventually('paused from there', async () => !(await auto_view()).on);
        await strip.getByText('PAUSED').waitFor({ timeout: PASS_MS });
        await settings.close();
        assert.deepEqual(watch(page).dialogs, []);
    });
});
