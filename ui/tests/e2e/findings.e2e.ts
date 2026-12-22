/**
 * Journey: two bugs an agent noticed beside its finished work outlive that work. The agent's four tasks are done and it
 * reports both from its pane, one through an answer that is lost; its session is closed before anyone reads them; the
 * bridge restarts and another session takes the name. The operator then reads both, resolves one, defers and reopens the
 * other, and a phone still showing the older revision is refused. After a second restart both are there, with every decision.
 *
 * The bridge's half (grading, a merge, an empty review result) is `bridge/tests/test_findings_restart.py`, which can make
 * those without a model or GitHub.
 *
 * The planted break: a rack database of its own for every process (`RackDb(rack_path.with_name(f"rack-{time.time()}.sqlite"))`
 * in `bridge/tldrack/main.py`) fails this at "the page counts both"; no revision check (`_at_rev` in
 * `bridge/tldrack/findings.py`) fails it at the phone.
 */
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, describe, test } from 'node:test';
import type { Locator, Page } from 'playwright';
import {
    UI_TIMEOUT_MS, close_session, current_rack, eventually, finish_turn, lose_answers, open_phone, open_rack, read_findings,
    restart_bridge, run_in_pane, select_row, session_lineage, set_feature, spawn_shell, stall_reads, start_rack, stop_rack,
    terminal_ready, watch,
} from './harness.ts';

const SESSION = 'import';
const TASKS = '# Ship the import\n\n- [ ] Read the file\n- [ ] Map the columns\n- [ ] Write the rows\n- [ ] Say what was skipped\n';
const LABEL_BUG = 'Renaming a board drops its label';
const CLOCK_BUG = 'The clock on the export page is an hour behind';
const ITS_WORK = '4 of 4 done · 2 findings open';

function report(description: string): string {
    const said = { description, impact: 'It reads wrong until a reload', evidence: [{ text: 'Seen twice in the import preview' }] };
    return JSON.stringify({ ...said, next_check: 'Repeat it on a fresh board' });
}

/** A press, as the page's screen takes one: a finger on the phone, the mouse on the desk. */
async function press(target: Locator): Promise<void> {
    const touch = await target.page().evaluate(() => navigator.maxTouchPoints > 0);
    await (touch ? target.tap({ timeout: UI_TIMEOUT_MS }) : target.click({ timeout: UI_TIMEOUT_MS }));
}

/** The section, opened if it is folded. */
async function findings(page: Page): Promise<Locator> {
    const section = page.locator('.findings');
    const head = section.locator('.findings__head');
    await head.waitFor({ timeout: UI_TIMEOUT_MS });
    if ((await head.getAttribute('aria-expanded')) === 'false') await press(head);
    return section;
}

async function shows(section: Locator, text: string | RegExp): Promise<void> {
    await section.getByText(text).first().waitFor({ timeout: UI_TIMEOUT_MS });
}

/** Read the bug `text` names, from the list of every state. */
async function read_bug(section: Locator, text: string): Promise<void> {
    const back = section.getByRole('button', { name: '← LIST' });
    if (await back.isVisible()) await press(back);
    await press(section.getByRole('button', { name: /^all$/i }));
    await press(section.locator('.findings__open', { hasText: text }));
    await section.locator('.findings__title', { hasText: /rev \d/ }).waitFor({ timeout: UI_TIMEOUT_MS });
}

async function decide(section: Locator, decision: string, reason: string): Promise<void> {
    await press(section.locator(`[data-act="${decision}"]`));
    await section.getByLabel(`Why ${decision} it?`).fill(reason);
    await press(section.getByRole('button', { name: `${decision} finding` }));
}

/** The bug on screen has exactly this history, newest first: `r2 · Open → Resolved · operator · <the reason>`. */
async function has_history(section: Locator, expected: string[]): Promise<void> {
    let seen: string[] = [];
    await eventually(
        'the whole history',
        async () => {
            const entries = await section.locator('.findings__history > li').allInnerTexts();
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

describe('two bugs outlive the work they were seen beside', () => {
    let original = '';
    let namesake = '';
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

    test('the page counts both beside the four finished tasks, on the closed session', async () => {
        desk = await open_rack();
        const section = await findings(desk);
        await shows(section, 'FINDINGS · 2 open');
        await read_bug(section, LABEL_BUG);
        await shows(section, `${SESSION} (closed)`);
        await press(section.getByRole('button', { name: 'ITS FINDINGS' }));
        await shows(section, ITS_WORK);
        assert.equal(await section.locator('.findings__open').count(), 2);
    });

    test('the namesake inherits neither, and its own work, end and close move nothing', async () => {
        const held = async (): Promise<unknown> => read_findings({ lineage: namesake });
        assert.deepEqual(await held(), { findings: [], next_before: null, progress: null });
        await select_row(desk, SESSION);
        await terminal_ready(desk, SESSION);
        await finish_turn(SESSION, 'Nothing left to do here.');
        await close_session(SESSION);
        assert.deepEqual(await held(), { findings: [], next_before: null, progress: null });
        await shows(await findings(desk), ITS_WORK);
    });

    test('one is resolved, the other deferred and reopened, and a phone with the older revision is refused', async () => {
        const section = await findings(desk);
        await read_bug(section, LABEL_BUG);
        await decide(section, 'resolve', 'The rename keeps it now');
        await shows(section, 'Recorded: Resolved.');
        await read_bug(section, CLOCK_BUG);
        await decide(section, 'defer', 'After the release');
        await shows(section, 'Recorded: Deferred.');

        const phone = await open_phone();
        await press(phone.locator('.mobilebar__pane', { hasText: 'LIST' })); // a phone opens on the terminal
        const small = await findings(phone);
        await read_bug(small, CLOCK_BUG);
        await shows(small, 'Deferred · rev 2');
        assert.equal(await small.evaluate((node) => node.scrollWidth <= node.clientWidth), true, 'the section fits the phone');
        const answer_reads = await stall_reads(phone, '/findings');

        await decide(section, 'reopen', 'A customer saw it');
        await shows(section, 'Recorded: Open.');
        await decide(small, 'resolve', 'Looks fine from here');
        await shows(small, /^Not recorded:/);
        await shows(small, /It is now Open at rev\s+3/);
        assert.equal(await small.getByRole('button', { name: 'resolve finding' }).isEnabled(), false);
        await answer_reads();
        const refused = watch(phone).problems();
        assert.ok(refused.length > 0 && refused.every((line) => /409/.test(line) && line.includes('/findings/action')), refused.join('\n'));
        await phone.close();
        assert.deepEqual(watch(desk).problems(), []);
        await desk.close();
    });

    test('after another restart both are there, one resolved and one open, with every decision', async () => {
        await restart_bridge();
        desk = await open_rack();
        const section = await findings(desk);
        await shows(section, 'FINDINGS · 1 open');
        await read_bug(section, LABEL_BUG);
        await shows(section, 'Resolved · rev 2');
        await has_history(section, ['r2 · Open → Resolved · operator · The rename keeps it now', `r1 · Reported · agent ${SESSION}`]);
        await read_bug(section, CLOCK_BUG);
        await shows(section, 'Open · rev 3');
        await has_history(section, [
            'r3 · Deferred → Open · operator · A customer saw it',
            'r2 · Open → Deferred · operator · After the release',
            `r1 · Reported · agent ${SESSION}`,
        ]);
        await press(section.getByRole('button', { name: 'ITS FINDINGS' }));
        await shows(section, '4 of 4 done · 1 finding open');
        assert.deepEqual(watch(desk).problems(), []);
    });
});
