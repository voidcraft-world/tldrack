/**
 * Journey: two bugs an agent noticed beside its finished work outlive that work. The agent's four tasks are done and it
 * reports both from its pane, one through an answer that is lost; its session is closed before anyone reads them; the
 * bridge restarts and another session takes the name. The rack then counts two problems, and its count opens them on the
 * findings page. The operator reads both, resolves one, defers and reopens the
 * other, and a phone still showing the older revision is refused. After a second restart both are there, with every decision.
 *
 * The bridge's half (grading, a merge, an empty review result) is `bridge/tests/test_findings_restart.py`, which can make
 * those without a model or GitHub.
 *
 * The planted break: a rack database of its own for every process (`RackDb(rack_path.with_name(f"rack-{time.time()}.sqlite"))`
 * in `bridge/tldrack/main.py`) fails this at "the rack counts both"; no revision check (`_at_rev` in
 * `bridge/tldrack/findings.py`) fails it at the phone.
 */
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import { REVIEW_COUNTS_POLL_MS } from '../../src/agent-rack/review-counts.ts';
import { FINDINGS_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, close_session, current_rack, eventually, finish_turn, lose_answers, open_page, open_phone, open_rack, read_findings,
    restart_bridge, run_in_pane, select_row, session_lineage, set_feature, spawn_shell, stall_reads, start_rack, stop_rack,
    terminal_ready, watch,
} from './harness.ts';

const SESSION = 'import';
const TASKS = '# Ship the import\n\n- [ ] Read the file\n- [ ] Map the columns\n- [ ] Write the rows\n- [ ] Say what was skipped\n';
const LABEL_BUG = 'Renaming a board drops its label';
const CLOCK_BUG = 'The clock on the export page is an hour behind';

function report(description: string): string {
    const said = { description, impact: 'It reads wrong until a reload', evidence: [{ text: 'Seen twice in the import preview' }] };
    return JSON.stringify({ ...said, next_check: 'Repeat it on a fresh board' });
}

/** A press, as the page's screen takes one: a finger on the phone, the mouse on the desk. */
async function press(target: Locator): Promise<void> {
    const touch = await target.page().evaluate(() => navigator.maxTouchPoints > 0);
    await (touch ? target.tap({ timeout: UI_TIMEOUT_MS }) : target.click({ timeout: UI_TIMEOUT_MS }));
}

/** FINDINGS on the findings page. */
const findings_page = (): Promise<Page> => open_page(`${FINDINGS_PAGE}#findings`);

/** A count of the rack's panel. One read that a busy machine let time out is made up for by the next, 15 seconds later. */
async function counted(rack: Page, text: string): Promise<Locator> {
    const count = rack.locator('.review-counts [data-count="open"]', { hasText: text });
    await count.waitFor({ timeout: 3 * REVIEW_COUNTS_POLL_MS });
    return count;
}

async function shows(section: Locator, text: string | RegExp): Promise<void> {
    await section.getByText(text).first().waitFor({ timeout: UI_TIMEOUT_MS });
}

/** Read the bug `text` names, from the list of every state. */
async function read_bug(section: Locator, text: string): Promise<void> {
    await press(section.locator('[data-view="all"]'));
    await press(section.locator('.problems__open', { hasText: text }));
    await shows(section.locator('.pane__what'), text);
    await shows(section.locator('.pane'), `in ${SESSION}, 4 of 4 done`); // its session's work is read with it
}

async function decide(section: Locator, decision: string, reason: string): Promise<void> {
    await section.locator('.pane__decide textarea').fill(reason, { timeout: UI_TIMEOUT_MS });
    await press(section.locator(`.pane__decide [data-act="${decision}"]`));
}

/** The bug on screen has exactly this history, newest first: `Open → Resolved · operator · <the reason>`. */
async function has_history(section: Locator, expected: string[]): Promise<void> {
    let seen: string[] = [];
    await eventually(
        'the whole history',
        async () => {
            const entries = await section.locator('.pane [aria-label="History"] li').allInnerTexts();
            // An entry's line ends in its age, and its reason is the paragraph under it.
            seen = entries.map((entry) => {
                const [line, ...reason] = entry.split('\n').filter(Boolean);
                return [...line.split(' · ').slice(0, -1), ...reason].join(' · ');
            });
            return JSON.stringify(seen) === JSON.stringify(expected);
        },
        { last: () => JSON.stringify(seen) },
    );
}

/** What went wrong on a findings page, without the match route: a bridge that does not have it yet answers 404, once. */
const problems = (page: Page): string[] => watch(page).problems().filter((line) => !line.includes('/findings/match'));

describe('two bugs outlive the work they were seen beside', () => {
    let original = '';
    let namesake = '';
    let rack: Page;
    let desk: Page;

    before(async () => {
        await start_rack();
        await set_feature('shared_memory', true);
    });
    after(stop_rack);

    test('an agent finishes four tasks and reports two bugs, one of them through a lost answer', async () => {
        await spawn_shell(SESSION);
        original = await session_lineage(SESSION);
        const agent = async (args: string[], options = {}): Promise<{ stdout: string; stderr: string }> => {
            const ran = await run_in_pane(SESSION, args, options);
            assert.equal(ran.status, 0, `${args.join(' ')}: ${ran.stderr}`);
            return ran;
        };
        const work = join(current_rack().root, 'work.md');
        writeFileSync(work, TASKS);
        await agent(['plan', 'sync', work]);
        for (const item of ['1', '2', '3', '4']) await agent(['plan', 'tick', item]);

        const label = await agent(['memory', 'finding'], { stdin: report(LABEL_BUG) });
        const line = await lose_answers('POST', '/findings');
        const lost = await run_in_pane(SESSION, ['memory', 'finding'], { stdin: report(CLOCK_BUG), status_port: line.port });
        line.close();
        assert.deepEqual([lost.status, lost.stdout, line.lost], [1, '', [200]], 'the bridge stored it and the agent never heard');
        assert.match(lost.stderr, /not confirmed/);
        const retry_id = /^retry id: (\S+)$/m.exec(lost.stderr)?.[1] ?? '';
        const clock = await agent(['memory', 'finding', '--retry-id', retry_id], { stdin: report(CLOCK_BUG) });
        assert.match(clock.stderr, /saved already/);
        assert.notEqual(clock.stdout, label.stdout);
        await finish_turn(SESSION, 'The import is in. I recorded two bugs outside it.');
        assert.equal((await read_findings<{ open: number }>({}, '/findings/counts')).open, 2);
    });

    test('its session closes unread, the bridge restarts and another session takes the name', async () => {
        await close_session(SESSION);
        await restart_bridge();
        await spawn_shell(SESSION);
        namesake = await session_lineage(SESSION);
        assert.notEqual(namesake, original);
    });

    test('the rack counts both, and its count opens them, each with the four finished tasks of the closed session', async () => {
        rack = await open_rack();
        const count = await counted(rack, '2 problems to review');
        [desk] = await Promise.all([rack.waitForEvent('popup', { timeout: UI_TIMEOUT_MS }), press(count)]);
        watch(desk);
        const section = desk.locator('.problems');
        await shows(section, 'WAITING · 2');
        for (const bug of [LABEL_BUG, CLOCK_BUG]) {
            await read_bug(section, bug);
            await shows(section, `${SESSION} (closed)`);
        }
    });

    test('the namesake inherits neither, and its own work, end and close move nothing', async () => {
        const held = async (): Promise<unknown> => read_findings({ lineage: namesake });
        assert.deepEqual(await held(), { findings: [], next_before: null, progress: null });
        await select_row(rack, SESSION);
        await terminal_ready(rack, SESSION);
        await finish_turn(SESSION, 'Nothing left to do here.');
        await close_session(SESSION);
        assert.deepEqual(await held(), { findings: [], next_before: null, progress: null });
        await read_bug(desk.locator('.problems'), LABEL_BUG);
        await shows(desk.locator('.problems'), 'ALL · 2');
        assert.deepEqual(watch(rack).problems(), []);
        await rack.close();
    });

    test('one is resolved, the other deferred and reopened, and a phone with the older revision is refused', async () => {
        const section = desk.locator('.problems');
        await read_bug(section, LABEL_BUG);
        await decide(section, 'resolve', 'The rename keeps it now');
        await shows(section, 'Recorded: Resolved.');
        await read_bug(section, CLOCK_BUG);
        await decide(section, 'defer', 'After the release');
        await shows(section, 'Recorded: Deferred.');

        const list = await open_phone();
        await press(list.locator('.mobilebar__pane', { hasText: 'LIST' })); // a phone opens on the terminal
        const [phone] = await Promise.all([list.waitForEvent('popup', { timeout: UI_TIMEOUT_MS }), press(list.locator('.review-counts__open'))]);
        watch(phone);
        await phone.waitForURL(`**/${FINDINGS_PAGE}`, { timeout: UI_TIMEOUT_MS }); // OPEN opens a blank window first
        const small = phone.locator('.problems');
        await read_bug(small, CLOCK_BUG);
        await shows(small, 'Deferred · 1 report');
        assert.equal(await small.evaluate((node) => node.scrollWidth <= node.clientWidth), true, 'the section fits the phone');
        await small.locator('.pane__decide textarea').fill('Looks fine from here', { timeout: UI_TIMEOUT_MS });
        await press(list.locator('.review-counts__open')); // the page is open: it comes forward with what is typed in it
        const answer_reads = await stall_reads(phone, '/findings');

        await decide(section, 'reopen', 'A customer saw it');
        await shows(section, 'Recorded: Open.');
        await press(small.locator('.pane__decide [data-act="resolve"]'));
        await shows(small, /^Not recorded:/);
        await shows(small, /It is now Open with\s+1 report/);
        assert.equal(await small.locator('.pane__decide [data-act="resolve"]').isEnabled(), false);
        assert.equal(await small.locator('.pane__decide textarea').inputValue(), 'Looks fine from here');
        await answer_reads();
        const refused = problems(phone);
        assert.ok(refused.length > 0 && refused.every((line) => /409/.test(line) && line.includes('/findings/action')), refused.join('\n'));
        await phone.close();
        await list.close();
        assert.deepEqual(problems(desk), []);
        await desk.close();
    });

    test('after another restart both are there, one resolved and one open, with every decision', async () => {
        await restart_bridge();
        rack = await open_rack();
        await counted(rack, '1 problem to review');
        desk = await findings_page();
        const section = desk.locator('.problems');
        await shows(section, 'WAITING · 1');
        await read_bug(section, LABEL_BUG);
        await shows(section.locator('.pane'), 'Resolved · 1 report');
        await has_history(section, ['Open → Resolved · operator · The rename keeps it now', `Reported · agent ${SESSION}`]);
        await read_bug(section, CLOCK_BUG);
        await shows(section.locator('.pane'), 'Open · 1 report');
        await has_history(section, [
            'Deferred → Open · operator · A customer saw it',
            'Open → Deferred · operator · After the release',
            `Reported · agent ${SESSION}`,
        ]);
        assert.deepEqual([...watch(rack).problems(), ...problems(desk)], []);
    });
});
