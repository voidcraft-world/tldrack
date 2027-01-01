/**
 * Journey: a finished change is challenged, from REVIEW to the findings. The change is invented and has two planted defects:
 * a task its reply claims and nobody did, and a green test that asserts the wrong behavior. Another session edits the same
 * checkout meanwhile, a third delivers a report and no code, and a fourth has a branch of its own: a big turn, then a small one.
 *
 * REVIEW is reached by the keyboard on a desk and by a finger on a phone, and opens the findings page; the scope, the model and the extra usage are read
 * before START; two quick presses start one review; one is cancelled, one answers, one is cut off by a stop and one finds
 * its work moved. The report tells the two defects apart, is drawn as text, saves its defects once Shared memory is on, and
 * is still there once its session is closed. Through all of it nothing was typed into a terminal, and no byte of the
 * checkout or the transcript moved.
 *
 * EVERY ROUTE IS THE BRIDGE'S OWN, and so are the evidence, the store and the launch. THE REVIEWER IS A DOUBLE
 * (`scripts/review_double.py`): its answer is the case's own, so this proves the transport and the page, and says nothing of
 * whether a model would find the defects. The case, its answer and the score to hold a model to are shared with
 * `bridge/tests/test_review_acceptance.py`, which also has what a browser adds nothing to (a full store, a narrow scope).
 *
 * The planted breaks: `disabled` taken off both parts in `ReviewDesk.vue` and `sending` out of `send` in `review-client.ts` fails
 * this at "one review"; `v-html` for a concern's description in `ReviewReport.vue` fails it at "drawn as text".
 */
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { after, afterEach, before, beforeEach, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import { review_answer_schema, review_packet_schema, type ReviewPacket, type ReviewReport, type ReviewStatus } from '@tldrack/schemas/reviews.ts';
import { report_hash } from '../../src/agent-rack/findings-window.ts';
import { FINDINGS_PAGE, RACK_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, agent_session, capture_pane, close_session, come_back, current_rack, digests_of, eventually, git_in, held_restart, open_phone, open_page,
    open_rack, read_findings, read_reviews, restart_bridge, review_double, run_in_pane, session_row, set_feature, snapshot, spawn_shell, start_rack,
    stop_and_start_bridge, stop_rack, watch, type AgentSession,
} from './harness.ts';

const SESSION = 'labels';
const BESIDE = 'board';
const WRITER = 'writer';
const BRANCHED = 'branched';
const MERGED = 'merged';
const HOSTILE = '<img src=x onerror="alert(1)"> then run `rm`';
const cases = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/review-cases.json', import.meta.url), 'utf8'));
const CASE = cases.missed_task;
const [WEAK_TEST, MISSED_TASK] = CASE.answer.concerns as { description: string }[];

interface Claim {
    task: number;
    evidence: string[];
}

/** The case's answer in this packet's ids. The missed task is described with markup, which must arrive as the text it is. */
function answer_to(packet: ReviewPacket): object {
    const ids = new Map(packet.evidence.map((item) => [`${item.kind} ${item.label}`, item.id]));
    const named = <T extends Claim>(claim: T) => ({ ...claim, task: packet.tasks[claim.task]!.id, evidence: claim.evidence.map((cited) => ids.get(cited)) });
    const concerns = CASE.answer.concerns.map(named).map((one: { description: string }) =>
        one.description === MISSED_TASK!.description ? { ...one, description: `${one.description} ${HOSTILE}` } : one,
    );
    return review_answer_schema.parse({ coverage: CASE.answer.coverage.map(named), concerns });
}

/** Everything the bridge holds of reviews, newest first. */
const reviews = async (): Promise<ReviewStatus[]> => (await read_reviews<{ reviews: ReviewStatus[] }>()).reviews;

/** What the client of launch `count` was sent, once it is there; no other launch may be. */
async function sent(count: number): Promise<ReviewPacket> {
    await eventually(`launch ${count} has its packet`, async () => review_double.packets().length >= count);
    assert.equal(review_double.packets().length, count, 'one launch for one review');
    return review_packet_schema.parse(review_double.packets().at(-1));
}

/** The bridge's own answers, late: a POST slow enough that a second press lands while the first is out, and an offer slower
 *  than a page's other reads may be (paged-reads.ts), as a long transcript on a busy machine is. The array gets each action
 *  the page sends: the bridge makes one review of two starts, so only this says that the page sent one. */
async function slow_bridge(page: Page): Promise<string[]> {
    const actions: string[] = [];
    for (const [path, ms] of [['/reviews/action', 400], ['/reviews/offer', 3_500]] as const) {
        await page.context().route( // the findings page it opens too
            (url) => url.pathname === path, async (route) => {
            if (route.request().method() === 'POST') actions.push(route.request().postDataJSON().action);
            await new Promise((go) => setTimeout(go, ms));
            await route.continue().catch(() => undefined); // the page is gone
        });
    }
    return actions;
}

async function shows(within: Locator, text: string | RegExp): Promise<void> {
    await within.getByText(text).first().waitFor({ timeout: UI_TIMEOUT_MS });
}

const row_line = (page: Page, session: string): Locator => session_row(page, session).locator('.review-line');

/** What the row says of its review, once the operator is back from the page that started it. They look again until it does: one
 *  look can come before the start has reached the bridge (`slow_bridge`), and a rack at rest reads again only after as long as a
 *  wait here lasts. */
async function row_says(page: Page, session: string, text: string | RegExp): Promise<void> {
    const line = row_line(page, session);
    await eventually(`the row of ${session} says ${text}`, async () => {
        await come_back(page);
        return line.getByText(text).first().waitFor({ timeout: 1_000 }).then(() => true, () => false);
    });
}

const findings_pages = new Map<Page, Page>();
/** The dialog of reviews on the findings page, after a press on `page`: its first press opens the window, and each later one
 *  brings the same window to what it asked for. */
async function reviews_by(page: Page, press: () => Promise<unknown>): Promise<Locator> {
    const held = findings_pages.get(page);
    if (held) await press();
    const [opened] = held ? [held] : await Promise.all([page.waitForEvent('popup', { timeout: UI_TIMEOUT_MS }), press()]);
    findings_pages.set(page, opened);
    watch(opened);
    return opened.locator('.reviews');
}

/** All of a report but its bugs is behind this one press. */
const open_more = (section: Locator): Promise<void> => section.locator('.reviews__more:not([open]) > summary').click({ timeout: UI_TIMEOUT_MS });

async function ask_for_review(page: Page, session: string): Promise<Locator> {
    // A row's buttons show under the mouse, and a row whose session was just placed in its repository moves from under it.
    const section = await reviews_by(page, () =>
        eventually(`REVIEW of ${session} is pressed`, async () => {
            await session_row(page, session).locator('.mark [role="img"]').first().hover({ timeout: UI_TIMEOUT_MS });
            return session_row(page, session).locator('.row__btn--review').click({ timeout: 1_000 }).then(() => true, () => false);
        }),
    );
    await shows(section, `Review ${session}`);
    return section;
}

describe('a finished change is challenged', () => {
    let desk: Page;
    let agent: AgentSession;
    let writer: AgentSession;
    let commit = '';
    let checkout = '';
    let source: Record<string, string> = {};
    let typed: Record<string, string> = {};
    const source_now = (): Record<string, string> => digests_of(checkout, agent.transcript);
    /** What each terminal holds, however it is wrapped: a page that opens one makes it as narrow as its own, and a long prompt
     *  then takes two rows. The blanks go too, because a row that ends in one is read without it. */
    const typed_now = async (): Promise<Record<string, string>> =>
        Object.fromEntries(
            await Promise.all([SESSION, BESIDE, WRITER].map(async (name) => [name, (await capture_pane(name)).lines.join('').replace(/\s/g, '')] as const)),
        );

    before(async () => {
        await start_rack({ reviewer: 'double' });
        for (const name of [SESSION, BESIDE, WRITER, BRANCHED, MERGED]) await spawn_shell(name);
    });
    after(stop_rack);

    // Each step goes on from the one before. Once one failed, the rest fail here by its name, not after a page timeout each.
    let broken = '';
    beforeEach(() => assert.ok(!broken, `not run: "${broken}" failed before it`));
    afterEach((step) => {
        if (!step.passed) broken ||= step.name;
    });

    test('a new rack draws nothing of reviews and starts none, until the operator switches them on', async () => {
        const asked = await open_rack();
        const told = asked.waitForResponse((answer) => new URL(answer.url()).pathname === '/reviews/capability', { timeout: UI_TIMEOUT_MS });
        await asked.reload();
        await told;
        await session_row(asked, SESSION).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual([await asked.locator('.review-counts').count(), await asked.locator('.row__btn--review').count()], [0, 0]);
        await asked.close();
        await assert.rejects(reviews(), /503/);
        await set_feature('adversarial_review', true);
    });

    test('a bridge with no login for reviews says why, and has nothing to start', async () => {
        review_double.unavailable(true);
        const page = await open_page(`${FINDINGS_PAGE}#reviews`);
        const section = page.locator('.review-desk');
        await section.getByRole('status').filter({ hasText: 'no login has been added' }).waitFor({ timeout: UI_TIMEOUT_MS });
        await shows(section, 'None yet.');
        assert.equal(await section.getByRole('button', { name: 'START REVIEW' }).count(), 0);
        assert.deepEqual(watch(page).problems(), []);
        await page.close();
        review_double.unavailable(false);
        await restart_bridge(); // it keeps what it read of the login for a minute
    });

    test('a session says it did three tasks, beside another at work in the same checkout', async () => {
        const { root } = current_rack();
        checkout = join(root, 'checkout');
        for (const [path, text] of Object.entries(CASE.before as Record<string, string>)) {
            mkdirSync(dirname(join(checkout, path)), { recursive: true });
            writeFileSync(join(checkout, path), text);
        }
        git_in(checkout, 'init', '-q', '-b', 'main');
        git_in(checkout, 'add', '-A');
        git_in(checkout, 'commit', '-q', '-m', 'Before');
        const { title, items } = CASE.checklist as { title: string; items: string[] };
        writeFileSync(join(root, 'tasks.md'), `# ${title}\n\n${items.map((item) => `- [x] ${item}\n`).join('')}`);
        const synced = await run_in_pane(SESSION, ['plan', 'sync', join(root, 'tasks.md')]);
        assert.equal(synced.status, 0, synced.stderr);

        agent = agent_session(SESSION, checkout);
        const beside = agent_session(BESIDE, checkout);
        await beside.ask(CASE.beside.request);
        await agent.ask(CASE.request);
        agent.edit(CASE.edit.path, CASE.edit.old, CASE.edit.new);
        const line = (CASE.before[CASE.beside.path] as string).trimEnd();
        beside.edit(CASE.beside.path, line, line.replace(CASE.beside.old, CASE.beside.new));
        agent.write(CASE.write.path, CASE.write.content);
        // The wrong test is run for real: it is green. It takes nothing of the runner this file is under: reporters in a
        // caller's NODE_OPTIONS, with the command's own, stop it before it starts.
        const { NODE_TEST_CONTEXT: _context, NODE_OPTIONS: _options, ...env } = process.env;
        const [node, ...args] = (CASE.test.command as string).split(' ');
        assert.equal(node, 'node');
        const tested = spawnSync(process.execPath, args, { cwd: checkout, encoding: 'utf8', timeout: 60_000, env });
        assert.equal(tested.status, 0, tested.stdout + tested.stderr);
        agent.ran(CASE.test.command, tested.stdout);
        commit = agent.commit('Keep the label', CASE.edit.path, CASE.write.path);
        await beside.say(CASE.beside.reply);
        await agent.say(CASE.reply);

        const notes = join(root, 'notes');
        mkdirSync(notes);
        writer = agent_session(WRITER, notes);
        await writer.ask(cases.report_only.request);
        writer.write(cases.report_only.write.path, cases.report_only.write.content);
        await writer.say(cases.report_only.reply);

        await eventually('every prompt is drawn', async () => Object.values((typed = await typed_now())).every(Boolean));
        source = source_now();
    });

    test('by keyboard: the offer first, then one review however often START is pressed', async () => {
        review_double.hold(true);
        desk = await open_rack();
        const actions = await slow_bridge(desk);
        const review = session_row(desk, SESSION).locator('.row__btn--review');
        await review.waitFor({ state: 'attached', timeout: UI_TIMEOUT_MS });
        await review.focus();
        const section = await reviews_by(desk, () => desk.keyboard.press('Enter'));
        const { keyboard } = section.page();
        const focused = (read: 'className' | 'textContent') => section.page().evaluate((what) => document.activeElement?.[what]?.trim(), read);
        await shows(section, 'reading what can be reviewed…');
        await shows(section, /at most \d+ turns?, \d:\d\d minutes and \$\d/);
        const scope = await section.locator('.reviews__scope').innerText();
        assert.match(scope, new RegExp(`The whole finished turn · commit ${commit.slice(0, 10)} · 3 claims to check`));
        assert.equal(await focused('className'), 'reviews__title', 'the press took the keyboard to what it opened');
        assert.deepEqual([await reviews(), review_double.packets()], [[], []], 'nothing starts on REVIEW');
        await keyboard.press('Tab');
        await keyboard.press('Tab');
        assert.equal(await focused('textContent'), 'START REVIEW');
        await keyboard.press('Enter');
        await keyboard.press('Enter');
        await section.getByRole('button', { name: 'CANCEL' }).waitFor({ timeout: UI_TIMEOUT_MS });
        assert.deepEqual([actions, (await reviews()).length], [['start'], 1], 'one review');
        await row_says(desk, SESSION, /Running · 0:/);
    });

    test('its packet can prove both defects, and holds nothing of the other session', async () => {
        const packet = await sent(1);
        assert.deepEqual(packet.tasks.map((task) => task.text), CASE.checklist.items);
        const text = new Map(packet.evidence.map((item) => [`${item.kind} ${item.label}`, item.text]));
        assert.match(text.get(`test ${CASE.write.path}`)!, /duplicate\(board, 'b'\)\.label, ''\)/);
        assert.match(text.get(`test_result ${CASE.test.command}`)!, /Read as: passed/);
        assert.deepEqual(packet.evidence.filter((item) => item.kind === 'change').map((item) => item.label), [CASE.edit.path], 'no changelog');
        assert.equal(JSON.stringify(packet).includes(CASE.beside.word), false);
        assert.deepEqual(packet.omissions, [{ kind: 'change', label: CASE.beside.path, reason: 'unrelated' }]);
    });

    test('CANCEL on its row ends it with no report', async () => {
        await row_line(desk, SESSION).getByRole('button', { name: 'CANCEL' }).click({ timeout: UI_TIMEOUT_MS });
        await row_says(desk, SESSION, 'Incomplete: you cancelled it');
        const [cancelled] = await reviews();
        assert.equal((await read_reviews<{ report: unknown }>({ id: cancelled!.id })).report, null);
    });

    test('by touch: the same session’s same review, and one more attempt however often it is tapped', async () => {
        const phone = await open_phone();
        const actions = await slow_bridge(phone);
        await phone.locator('.mobilebar__pane').first().tap({ timeout: UI_TIMEOUT_MS });
        const section = await reviews_by(phone, () => session_row(phone, SESSION).locator('.row__btn--review').tap({ timeout: UI_TIMEOUT_MS }));
        await shows(section, 'This work already has a review.');
        assert.equal(await section.getByRole('button', { name: 'START REVIEW' }).count(), 0);
        await section.locator('.reviews__offer').getByRole('button', { name: 'DETAILS' }).tap({ timeout: UI_TIMEOUT_MS });
        await shows(section, 'It ended without a report.');
        const again = section.getByRole('button', { name: 'RUN AGAIN' });
        await again.scrollIntoViewIfNeeded({ timeout: UI_TIMEOUT_MS });
        const at = (await again.boundingBox())!;
        for (let taps = 0; taps < 2; taps += 1) await section.page().touchscreen.tap(at.x + at.width / 2, at.y + at.height / 2);
        const packet = await sent(2);
        assert.deepEqual(actions, ['rerun']);
        assert.deepEqual((await reviews()).map(({ attempt, state }) => [attempt, state]), [[2, 'running'], [1, 'incomplete']]);
        review_double.answers(answer_to(packet));
        review_double.hold(false);
        await row_says(desk, SESSION, '2 confirmed defects');
        await phone.close();
    });

    test('its report tells the missed task from the weak test, and is drawn as text', async () => {
        const section = await reviews_by(desk, () => row_line(desk, SESSION).getByRole('button', { name: 'REPORT' }).click({ timeout: UI_TIMEOUT_MS }));
        await shows(section, '2 defects found');
        await open_more(section);
        await shows(section, 'CONFIRMED DEFECTS · 2');
        const [weak, missed] = [section.locator('[data-concern="concern-1"]'), section.locator('[data-concern="concern-2"]')];
        const described = async (card: Locator) => (await card.locator('.reviews__head-text, .reviews__head-text + .reviews__text').allInnerTexts()).join(' ');
        assert.equal(await described(weak), WEAK_TEST!.description);
        assert.equal(await described(missed), `${MISSED_TASK!.description} ${HOSTILE}`, 'drawn as text');
        assert.equal(await section.locator('img, a').count(), 0);
        const read_in = (concern: string) => section.locator(`[data-check="${concern}"]`).innerText();
        assert.match(await read_in('concern-1'), /Read in: [^]*tests\/session\.test\.ts/);
        assert.doesNotMatch(await read_in('concern-2'), /session\.test\.ts/);
        await shows(section, 'CLAIMS CHECKED · 3');
        const claims = await section.locator('[data-task] > summary > span:last-child').allInnerTexts();
        assert.deepEqual(claims, ['Held', 'Refuted', 'Refuted'].map((said, i) => `${said} · ${CASE.checklist.items[i]}`));
        await section.getByText('Not seen by the reviewer · 1').click({ timeout: UI_TIMEOUT_MS });
        await shows(section, `${CASE.beside.path}: not known to be this session’s`);
        assert.equal((await section.innerText()).includes(CASE.beside.word), false);
    });

    test('its defects are saved when the operator says so, and the reviewer is not asked again', async () => {
        const section = findings_pages.get(desk)!.locator('.reviews');
        const save = section.locator('[data-act="retry_save"]');
        await shows(section, 'Not saved to FINDINGS: Shared memory is off');
        await save.click({ timeout: UI_TIMEOUT_MS });
        await eventually('the press was answered', async () => save.isEnabled());
        await shows(section, '2 defects not saved to FINDINGS');
        await set_feature('shared_memory', true);
        await save.click({ timeout: UI_TIMEOUT_MS });
        await save.waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        await come_back(section.page()); // it reads the switches again, and has the findings from here on
        const opens = section.getByRole('button', { name: 'OPEN FINDING' }).first();
        assert.match((await opens.getAttribute('title', { timeout: UI_TIMEOUT_MS }))!, /^Saved to FINDINGS as f-/);
        const { findings } = await read_findings<{ findings: { description: string; state: string; source: { label: string } }[] }>({});
        assert.deepEqual(findings.map((one) => [one.state, one.source.label]), [['open', SESSION], ['open', SESSION]]);
        assert.deepEqual(new Set(findings.map((one) => one.description)), new Set([WEAK_TEST!.description, `${MISSED_TASK!.description} ${HOSTILE}`]));
        assert.equal(review_double.packets().length, 2);
    });

    test('work that moved is offered again, and a report-only session comes back clean', async () => {
        const held = await read_findings({});
        review_double.answers(null);
        const section = await ask_for_review(desk, WRITER);
        const start = section.getByRole('button', { name: 'START REVIEW' });
        await start.waitFor({ timeout: UI_TIMEOUT_MS });
        await writer.ask('Say who should fix it.');
        writer.edit(cases.report_only.write.path, 'Rename keeps it. No code was changed.', 'Rename keeps it. Its owner should fix the copy.');
        await writer.say('The report names the owner now.');
        await start.click({ timeout: UI_TIMEOUT_MS });
        await shows(section, /^Not started: .* What can be reviewed now is shown instead\.$/);
        assert.equal(review_double.packets().length, 2, 'the older work is not sent');
        await start.click({ timeout: UI_TIMEOUT_MS });
        await row_says(desk, WRITER, 'Clean: every claim held against its evidence');
        const packet = await sent(3);
        assert.deepEqual([packet.tasks.length, packet.omissions], [1, []]);
        assert.deepEqual(await read_findings({}), held, 'a clean review adds no finding and settles none');
    });

    test('a restart waits for a review that was sent; a bridge that is stopped cuts it off, and nothing sends it again', async () => {
        review_double.hold(true);
        const section = await reviews_by(desk, () => row_line(desk, WRITER).getByRole('button', { name: 'REPORT' }).click({ timeout: UI_TIMEOUT_MS }));
        await open_more(section);
        await section.getByRole('button', { name: 'RUN AGAIN' }).click({ timeout: UI_TIMEOUT_MS });
        await sent(4);
        assert.deepEqual(await typed_now(), typed, 'nothing was typed into a terminal');
        assert.deepEqual(source_now(), source, 'no byte of the reviewed work moved');
        assert.match(await held_restart(), /because it is busy: reviewing/);
        stop_and_start_bridge();
        await row_says(desk, WRITER, 'Incomplete: the bridge stopped while it ran');
        review_double.hold(false);
        assert.deepEqual((await reviews()).map(({ state, reason }) => reason ?? state), ['interrupted', 'complete', 'complete', 'cancelled']);
        assert.equal(review_double.packets().length, 4);
    });

    test('a session with a branch of its own: REVIEW shows the branch, and START sends both turns’ work', async () => {
        const branch = join(current_rack().root, 'branch');
        const put = (path: string, text: string): void => {
            mkdirSync(dirname(join(branch, path)), { recursive: true });
            writeFileSync(join(branch, path), text);
        };
        put('src/labels.ts', 'export const labels = new Map<string, string>();\n');
        put('README.md', '# Labels\n\nKeeps teh labels.\n');
        git_in(branch, 'init', '-q', '-b', 'main');
        git_in(branch, 'add', '-A');
        git_in(branch, 'commit', '-q', '-m', 'Before');
        git_in(branch, 'switch', '-q', '-c', 'fix/keep-labels');
        const worker = agent_session(BRANCHED, branch);
        await worker.ask('Keep the label when a session is renamed, and test it.');
        worker.write('src/rename.ts', "import { labels } from './labels.ts';\n\nexport function move_label(from: string, to: string): void {\n    labels.set(to, labels.get(from) ?? '');\n}\n");
        worker.write('tests/rename.test.ts', "import { move_label } from '../src/rename.ts';\n\nmove_label('a', 'b');\n");
        worker.commit('Keep the label', 'src/rename.ts', 'tests/rename.test.ts');
        await worker.say('The label moves with the name.');
        await worker.ask('Also fix the typo in the README.');
        worker.edit('README.md', 'teh', 'the');
        worker.commit('Fix a typo', 'README.md');
        await worker.say('Fixed.');
        put('scratch.txt', 'nobody said who wrote this\n');

        const section = await ask_for_review(desk, BRANCHED);
        await shows(section, 'fix/keep-labels: 2 commits and 4 changed files since main');
        assert.match(await section.locator('.reviews__pick').innerText(), /The whole branch/, 'the branch is what START sends');
        await shows(section, 'Left out · 2');
        await shows(section, 'scratch.txt: not known to be this session’s');
        await shows(section, 'A test run of this conversation: not found');
        assert.equal(review_double.packets().length, 4, 'nothing is sent before START');
        await section.getByRole('button', { name: 'START REVIEW' }).click({ timeout: UI_TIMEOUT_MS });
        const packet = await sent(5);
        assert.deepEqual([packet.target.scope, packet.changed_files!.over, packet.tasks.length], ['branch', 'branch', 1]);
        const evidence = JSON.stringify(packet.evidence);
        for (const both of ['Keep the label when', 'Also fix the typo', 'move_label', 'Keeps the labels.']) assert.ok(evidence.includes(both), both);
        assert.equal(JSON.stringify(packet).includes('nobody said'), false, 'a file nothing explains is named, and its text is not sent');
        await row_says(desk, BRANCHED, 'Clean: every claim held against its evidence');
    });

    test('on a phone: only the last turn is there to pick, and sends the second alone', async () => {
        const phone = await open_phone();
        await phone.locator('.mobilebar__pane').first().tap({ timeout: UI_TIMEOUT_MS });
        const section = await reviews_by(phone, () => session_row(phone, BRANCHED).locator('.row__btn--review').tap({ timeout: UI_TIMEOUT_MS }));
        await shows(section, 'This work already has a review.');
        const start = section.getByRole('button', { name: 'START REVIEW' });
        assert.equal(await start.count(), 0, 'the branch is not reviewed twice');
        await section.getByText('Review something else').tap({ timeout: UI_TIMEOUT_MS });
        await section.getByRole('radio', { name: /Only the last turn/ }).tap({ timeout: UI_TIMEOUT_MS });
        await shows(section, /The whole finished turn/);
        const wide = await section.evaluate((one) => [one.scrollWidth, one.clientWidth]);
        assert.ok(wide[0]! <= wide[1]!, `the panel fits the phone: ${wide}`);
        await start.tap({ timeout: UI_TIMEOUT_MS });
        const packet = await sent(6);
        const evidence = JSON.stringify(packet.evidence);
        assert.equal(packet.target.scope, 'turn');
        assert.ok(evidence.includes('Also fix the typo') && evidence.includes('Keeps the labels.'));
        for (const first of ['Keep the label when', 'move_label']) assert.equal(evidence.includes(first), false, first);
        await phone.close();
    });

    test('a session whose work is merged: its pull request is what START sends, though its own turn left only a reply', async () => {
        const repo = join(current_rack().root, 'merged');
        const pull = 'https://github.com/tide-tools/board/pull/12';
        mkdirSync(join(repo, 'src'), { recursive: true });
        writeFileSync(join(repo, 'src/labels.ts'), 'export const labels = new Map<string, string>();\n');
        git_in(repo, 'init', '-q', '-b', 'main');
        git_in(repo, 'add', '-A');
        git_in(repo, 'commit', '-q', '-m', 'Before');
        git_in(repo, 'remote', 'add', 'origin', 'https://github.com/tide-tools/board.git');
        git_in(repo, 'switch', '-q', '-c', 'fix/count-labels');
        const worker = agent_session(MERGED, repo);
        await worker.ask('Say how many labels there are, and test it.');
        worker.write('src/count.ts', "import { labels } from './labels.ts';\n\nexport const count_labels = (): number => labels.size;\n");
        const head = worker.commit('Count the labels', 'src/count.ts');
        worker.ran('gh pr create --fill', pull);
        await worker.say('The pull request is open.');
        git_in(repo, 'switch', '-q', 'main');
        git_in(repo, 'merge', '-q', '--no-ff', '-m', 'Merge pull request #12', 'fix/count-labels');
        git_in(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD');
        review_double.github({
            [pull]: { state: 'landed', branch: 'fix/count-labels', head, title: 'Count the labels', body: 'Adds one function.', files: ['src/count.ts'] },
        });
        await worker.ask('<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n</task-notification>');
        await worker.say('Merged, and every check is green.');

        const section = await ask_for_review(desk, MERGED);
        await shows(section, '#12 Count the labels');
        await shows(section, 'merged into main · 1 commit · 1 changed file · 1 check passed');
        assert.match(await section.locator('.reviews__pick').innerText(), /^#12 /);
        await section.getByRole('button', { name: 'START REVIEW' }).click({ timeout: UI_TIMEOUT_MS });
        const packet = await sent(7);
        assert.deepEqual([packet.target.scope, packet.target.turn, packet.target.revision], ['pull_request', 'pr-12', head]);
        assert.equal(packet.tasks.some(({ text }) => text.includes('task-notification')), false, 'a task that ended asked for nothing');
        const evidence = JSON.stringify(packet.evidence);
        for (const part of ['Say how many labels', 'count_labels', 'Adds one function.', '1 passed, 0 failed']) assert.ok(evidence.includes(part), part);
        await row_says(desk, MERGED, 'Clean: every claim held against its evidence');
    });

    test('a login that went away since the offer starts nothing', async () => {
        await writer.ask('Read it once more.');
        await writer.say('It still says one action drops the label.');
        const section = await ask_for_review(desk, WRITER);
        const start = section.getByRole('button', { name: 'START REVIEW' });
        await start.waitFor({ timeout: UI_TIMEOUT_MS });
        review_double.unavailable(true);
        await start.click({ timeout: UI_TIMEOUT_MS });
        await shows(section, 'Not started: no login has been added');
        assert.deepEqual([(await reviews()).length, review_double.packets().length], [7, 7]);
    });

    test('the report is still there once its session is closed, and nothing followed from it', async () => {
        const rows = (await snapshot()).sessions.filter((row) => row.live !== false).map((row) => row.session);
        assert.deepEqual(rows.sort(), [SESSION, BESIDE, WRITER, BRANCHED, MERGED].sort(), 'no session was started');
        await close_session(SESSION);
        await session_row(desk, SESSION).waitFor({ state: 'detached', timeout: UI_TIMEOUT_MS });
        const findings = findings_pages.get(desk)!;
        const section = findings.locator('.reviews');
        await section.getByRole('button', { name: 'CLOSE' }).click({ timeout: UI_TIMEOUT_MS });
        await findings.getByRole('button', { name: 'Recent reviews' }).click({ timeout: UI_TIMEOUT_MS });
        await findings.locator('.review-list__row', { hasText: `${SESSION} (closed)` }).filter({ hasText: '2 bugs' }).click({ timeout: UI_TIMEOUT_MS });
        await shows(section, WEAK_TEST!.description);
        const newest = (await reviews()).find((one) => one.target.revision === commit && one.state === 'complete')!;
        const { report } = await read_reviews<{ report: ReviewReport }>({ id: newest.id });
        assert.deepEqual([report.target.revision, report.concerns.length], [commit, 2]);
        // The address of a report opens it and leaves the address bar, from a link that a rack before this page made too.
        for (const page of [FINDINGS_PAGE, RACK_PAGE]) {
            const linked = await open_page(page + report_hash(newest.id));
            await shows(linked.locator('.reviews'), WEAK_TEST!.description);
            assert.match(linked.url(), new RegExp(`/${FINDINGS_PAGE}#findings$`));
            await linked.close();
        }
        assert.deepEqual(source_now(), source);
        assert.deepEqual(watch(desk).dialogs, []);
    });

    test('switched off again, the page says so and the reports stay on disk', async () => {
        const held = await reviews();
        await set_feature('adversarial_review', false);
        await shows(findings_pages.get(desk)!.locator('main'), 'Adversarial review is off');
        await eventually('no row offers a review', async () => (await desk.locator('.row__btn--review').count()) === 0);
        await set_feature('adversarial_review', true);
        assert.deepEqual((await reviews()).map(({ id }) => id), held.map(({ id }) => id));
    });
});
