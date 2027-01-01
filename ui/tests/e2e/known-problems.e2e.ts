/**
 * Journey: two agents meet the same bug, and the rack holds one problem. The second is stopped at its report, is shown the
 * first one's, and adds a repeat to it. A session claims a pull request for it, so the rack says that a fix waits; the
 * operator opens it from that count and resolves it with the claim as the reason, and SOLVED has it. Then the bug is met once
 * more: the agent is told that it was resolved and by what, its repeat moves no state, and the rack says that it came back.
 *
 * Two more reports are not stopped. One says the bug in other words, which the matcher does not call the same: it is filed as
 * new, and the operator joins the two. The other is a different bug in nearly the same words, filed with `--new`.
 *
 * Which descriptions are alike, and every case of it: `bridge/tests/test_finding_match.py`. Rows grouped by hand and a press
 * that is refused: `problems.e2e.ts`. What a restart keeps: `findings.e2e.ts`.
 *
 * The planted breaks: `return` as the first line of `stop_if_known` in `bridge/tldrack/memory_cli.py` fails this at "is shown
 * the first report"; `false &&` before `came_back` in `finding_problem` of `schemas/src/findings.ts` fails it at the page's
 * "Came back", and `False and` before the same rule in `bridge/tldrack/findings.py` fails it at the rack's count.
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import {
    UI_TIMEOUT_MS, come_back, open_from_count, open_rack, read_findings, run_in_pane, set_feature, spawn_shell, start_rack, stop_rack, waiting_count, watch,
    type PaneCommand,
} from './harness.ts';

const FIRST = 'import';
const SECOND = 'export';
const BUG = 'Renaming a board drops its label from the export page';
const SAME_BUG = 'The export page drops the label of a board after renaming it';
const OTHER_WORDS = 'A new title leaves the card blank in the download';
const NEAR_BUG = 'Renaming a board drops its label from the import page';
const PULL = 'https://github.com/example/shop/pull/12';
const FIX = 'example/shop#12';
const timeout = UI_TIMEOUT_MS;

/** `tldrack memory finding` in a session's pane. */
function reports(session: string, description: string, more: { repeats?: string; seen?: string; is_new?: boolean } = {}): Promise<PaneCommand> {
    const { repeats, seen = 'Seen in the preview', is_new = false } = more;
    const report = { description, impact: 'It reads wrong until a reload', evidence: [{ text: seen }], next_check: 'Rename any board', repeats };
    return run_in_pane(session, ['memory', 'finding', ...(is_new ? ['--new'] : [])], { stdin: JSON.stringify(report) });
}

/** The id that a command printed once it stored something. */
function stored({ status, stdout, stderr }: PaneCommand): string {
    assert.equal(status, 0, stderr);
    assert.match(stdout, /^f-[\da-f]{12}\n$/);
    return stdout.trim();
}

/** Everything the bridge holds, oldest first: each finding's words, its state and how often it was seen again. */
async function held(): Promise<[string, string, number][]> {
    const { findings } = await read_findings<{ findings: { description: string; state: string; repeats: number }[] }>({});
    return findings.map(({ description, state, repeats }): [string, string, number] => [description, state, repeats]).reverse();
}

// A page that stays open hears of a change on its own poll, and two steps wait for that on purpose: the claim, for the rack's
// counts (every 15 s), which no other journey sees change on an open rack, and the last one, for the findings page's list (every
// 5 s). Neither may come back to its page first. In the steps between, the operator does: they need not wait for the same again.
describe('two sessions meet the same bug', () => {
    let rack: Page;
    let page: Page;
    let bug: string;
    const row = (text: string) => page.locator('.problems__row', { hasText: text });
    const press = (act: string) => page.locator(`.pane [data-act="${act}"]`).first().click({ timeout });
    const view = (id: string) => page.locator(`[data-view="${id}"]`).click({ timeout });
    /** A list of the bar has this many. */
    const counts = (id: string, many: number) => page.locator(`[data-view="${id}"]`, { hasText: new RegExp(`[A-Z]\\s*${many}$`) }).waitFor({ timeout });
    /** What is folded in the open problem. */
    const unfold = (name: string) => page.locator(`.pane [data-fold="${name}"]:not([open]) > summary`).click({ timeout });
    const says = (text: string | RegExp) => page.locator('.problems').getByText(text).first().waitFor({ timeout });

    before(async () => {
        await start_rack();
        await set_feature('shared_memory', true);
        await spawn_shell(FIRST);
        await spawn_shell(SECOND);
    });
    after(stop_rack);

    test('the second is shown the first report and nothing is stored, then it adds a repeat', async () => {
        bug = stored(await reports(FIRST, BUG));
        const known = await reports(SECOND, SAME_BUG);
        assert.deepEqual([known.status, known.stdout], [4, ''], known.stderr);
        assert.match(known.stderr, /^unsaved: .*Nothing was stored/m);
        assert.ok(known.stderr.includes(`${bug}  open  "${BUG}"`), known.stderr);
        assert.deepEqual(await held(), [[BUG, 'open', 0]]);

        assert.equal(stored(await reports(SECOND, SAME_BUG, { repeats: bug })), bug, 'a repeat is on the finding that it repeats');
        assert.deepEqual(await held(), [[BUG, 'open', 1]]);
    });

    test('a session claims the fix, and the rack says that a fix waits and no longer that a problem does', async () => {
        rack = await open_rack();
        await waiting_count(rack, 'open', '1 problem to review');
        assert.equal(stored(await run_in_pane(FIRST, ['memory', 'fixed', bug, '--pr', PULL])), bug);
        const count = await waiting_count(rack, 'fix_waits', '1 fix to confirm'); // on the rack's own poll
        assert.equal(await rack.locator('.review-counts [data-count="open"]').count(), 0);
        assert.deepEqual(await held(), [[BUG, 'open', 1]], 'a claim decides nothing');
        page = await open_from_count(count);
    });

    test('the operator resolves it with that fix, and it is in SOLVED', async () => {
        await counts('waiting', 1);
        await row(BUG).getByText('Ready for you').waitFor({ timeout });
        await row(BUG).locator('.problems__open').click({ timeout });
        await says('Ready for you · 2 reports');
        await unfold('history');
        await page.locator('.pane [aria-label="History"]').getByText(SAME_BUG).waitFor({ timeout }); // the repeat's own words
        await page.locator('.pane [data-act="resolve"]', { hasText: FIX }).waitFor({ timeout });
        await press('resolve');
        await says('Recorded: Resolved.');
        await counts('waiting', 0);
        await view('solved');
        await counts('solved', 1);
        assert.equal(await row(BUG).locator('.problems__pull', { hasText: '#12' }).getAttribute('href'), PULL);
        await come_back(rack);
        await rack.locator('.review-counts').getByText('Nothing waits for you.').waitFor({ timeout: 2 * timeout });
    });

    test('a later repeat is told of the fix, and shows the problem as came back', async () => {
        const known = await reports(SECOND, SAME_BUG, { seen: 'Seen again with the fix in the tree' });
        assert.equal(known.status, 4, known.stderr);
        assert.ok(known.stderr.includes(`${bug}  resolved  "${BUG}"`) && known.stderr.includes(`its fix: "${PULL}"`), known.stderr);
        stored(await reports(SECOND, SAME_BUG, { repeats: bug, seen: 'Seen again with the fix in the tree' }));
        assert.deepEqual(await held(), [[BUG, 'resolved', 2]], 'only the operator reopens it');

        for (const open of [rack, page]) await come_back(open);
        await waiting_count(rack, 'came_back', '1 problem came back');
        await view('waiting');
        await row(BUG).getByText('Came back').waitFor({ timeout });
        await says('Came back · 3 reports');
        await says('It was reported again after it was resolved.');
        await counts('solved', 0);
        await page.locator('.pane__decide textarea').fill('The fix missed the export', { timeout });
        await press('reopen');
        await says('Recorded: Open.');
        await says('To do · 3 reports');
    });

    test('the same bug in other words is filed as new for the operator to join, and another bug with --new', async () => {
        const other = stored(await reports(SECOND, OTHER_WORDS));
        const near = await reports(FIRST, NEAR_BUG);
        assert.equal(near.status, 4, near.stderr);
        assert.match(near.stderr, /^another bug: run it again with --new/m);
        stored(await reports(FIRST, NEAR_BUG, { is_new: true }));
        assert.deepEqual(await held(), [[BUG, 'open', 2], [OTHER_WORDS, 'open', 0], [NEAR_BUG, 'open', 0]]);

        await counts('waiting', 3); // on the page's own poll
        for (const text of [BUG, OTHER_WORDS]) await row(text).locator('.problems__check').check({ timeout });
        await page.locator('.problems__under select').selectOption(bug);
        await page.locator('.problems__group [data-act="group"]').click({ timeout });
        await says('Grouped: 1 joined it.');
        await counts('waiting', 2);
        await unfold('reports');
        await page.locator(`.pane [data-report="${other}"]`).waitFor({ timeout });
        await says('To do · 4 reports');
        // The other bug is offered this one when it is opened, and stays its own.
        await row(NEAR_BUG).locator('.problems__open').click({ timeout });
        await unfold('alike');
        const alike = page.locator('.pane [aria-label="Looks alike"] li', { hasText: BUG });
        await alike.getByText('likely the same bug · Open · 4 reports').waitFor({ timeout });
        await counts('waiting', 2);
        assert.deepEqual([...watch(rack).problems(), ...watch(page).problems()], []);
    });
});
