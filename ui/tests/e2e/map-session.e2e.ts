/** An ordinary session leaves a card, and the operator finds it again once the session and the bridge that saw it are gone. */
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { appendFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { after, before, describe, test } from 'node:test';
import { MAP_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, agent_session, close_session, current_rack, open_page, origin_repository, post_from_pane,
    restart_bridge, set_feature, spawn_shell, start_rack, stop_rack,
} from './harness.ts';
import { open_map_tools } from './map-desk.ts';

const COMMAND = 'tldrack turn result';
const LEAK = 'The narrow hull leaks at the bow.';
const INGEST = `
import sys
from pathlib import Path
from tldrack.ledger.ingest import Root, ingest
from tldrack.ledger.store import ledger_dir
ingest(ledger_dir(), roots=[Root("claude", "a", Path(sys.argv[1]), ("projects",))], side=[], settle_seconds=0)
`;

/** What the ledger's timer does, over the one account of this rack: the sealed rack leaves it off, as it would read this machine's. */
function index_sessions(account: string): void {
    const { root } = current_rack();
    const bridge = join(import.meta.dirname, '..', '..', '..', 'bridge');
    const dirs = { TLDRACK_CONFIG_DIR: 'config', TLDRACK_STATE_DIR: 'state', TLDRACK_DATA_DIR: 'data' };
    const env = { ...process.env, ...Object.fromEntries(Object.entries(dirs).map(([name, dir]) => [name, join(root, dir)])) };
    const done = spawnSync('uv', ['run', '--frozen', '--quiet', '--project', bridge, 'python', '-c', INGEST, account], { encoding: 'utf8', timeout: 60_000, env });
    assert.equal(done.status, 0, done.stderr);
}

describe('the card of an ordinary session', () => {
    before(() => start_rack({ reviewer: 'double' }));
    after(() => stop_rack());

    test('find it by title, see what settled it, draft its next decision and pin what it left out', async () => {
        origin_repository();
        await set_feature('project_map', true);
        const map = await open_page(MAP_PAGE);
        map.setDefaultTimeout(UI_TIMEOUT_MS);
        await map.getByText('Manage projects').click();
        await map.getByLabel('Repository').selectOption({ index: 1 });
        await map.getByText('Enroll repository').click();
        await map.getByText('Choose a project to see its indexed runs.').waitFor();
        await map.close();

        await spawn_shell('hulls');
        const cwd = current_rack().root;
        const agent = agent_session('hulls', cwd);
        const conversation = agent.transcript.split('/').at(-1)!.replace('.jsonl', '');
        const leaves = async (number: number, title: string): Promise<void> => {
            await agent.ask(`Fold hull ${number}`);
            const seen = { session_id: conversation, transcript_path: agent.transcript, cwd, tool_name: 'Bash', tool_input: { command: COMMAND } };
            await post_from_pane('hulls', '/hook?event=PreToolUse', [{ hook_event_name: 'PreToolUse', ...seen }]);
            const next = { decision: 'Which fold the shop sells', changes: null, unless: 'The narrow hull floats as long' };
            const said = { title, outcome: 'It floated for nine minutes.', how: 'Three boats in one basin.', weakest: 'One kind of paper.', next };
            await post_from_pane('hulls', '/turn/result', [{ press: `card-000000000${number}`, scope: null, pr: null, evidence: [], ...said }]);
            await agent.say(LEAK);
            const over = { type: 'system', subtype: 'turn_duration', sessionId: conversation, timestamp: new Date().toISOString() };
            appendFileSync(agent.transcript, `${JSON.stringify(over)}\n`);
        };
        await leaves(1, 'Which hull floats longest');
        await leaves(2, 'Which paper holds');
        await close_session('hulls');
        await restart_bridge();

        const page = await open_page(MAP_PAGE, 'phone');
        page.setDefaultTimeout(UI_TIMEOUT_MS);
        await page.setViewportSize({ width: 390, height: 844 });
        await page.getByLabel('Project', { exact: true }).selectOption({ index: 1 });
        await open_map_tools(page);
        const open_list = page.getByRole('button', { name: /TURN CARDS/ });
        await open_list.press('Enter');
        const rows = page.locator('#map-cards .map-run');
        await rows.nth(1).waitFor();
        await page.getByLabel('Title').fill('HULL');
        await page.getByLabel('Title').press('Enter');
        await rows.nth(1).waitFor({ state: 'detached' });
        await rows.first().press('Enter');
        const card = page.getByRole('region', { name: 'Card standing and session' });
        await card.getByText('The session ledger is unavailable, so nothing shows whether its turn is over.').waitFor();

        index_sessions(dirname(dirname(dirname(agent.transcript))));
        await page.reload();
        await card.getByText('The turn that wrote it is over.').waitFor();
        await card.getByText(/Turn 1 of 2/).waitFor();
        await card.getByText('The rest of the conversation was not searched for ideas.', { exact: false }).waitFor();
        await card.getByText('Show the updated card').tap();
        await card.getByText('Turn card · settled').waitFor();
        await page.getByText('Show the updated card').waitFor({ state: 'detached' });
        await page.getByText('Unverified claim').waitFor();
        for (const colorScheme of ['light', 'dark'] as const) {
            await page.emulateMedia({ colorScheme });
            assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), colorScheme);
        }

        await page.getByText('Draft as idea').tap();
        assert.equal(await page.getByLabel('Question').inputValue(), 'Which fold the shop sells');
        await page.getByText('Cancel', { exact: true }).tap();

        await card.getByText(/^Open the turn/).tap();
        const drawer = page.getByRole('dialog');
        await drawer.getByText('Read the messages of this turn').tap();
        await drawer.getByText(LEAK).waitFor();
        await drawer.getByRole('button', { name: /^Agent · message/ }).tap();
        await page.keyboard.press('Enter');
        await drawer.getByLabel('Question').fill('Does tape stop the leak?');
        assert.match(await drawer.getByLabel('Details').inputValue(), /^From message \d+ of this turn\.$/);
        await drawer.getByText('Save', { exact: true }).tap();
        await drawer.getByRole('link', { name: /Open in IDEAS/ }).waitFor();
        await page.keyboard.press('Escape');
        await page.getByRole('button', { name: 'Pinned from this turn · Does tape stop the leak?' }).waitFor();
        assert.equal(await page.getByRole('button', { name: /^Pinned from this turn/ }).count(), 1, 'the draft that was left is no idea');

        await card.getByRole('button', { name: /^Which paper holds/ }).tap();
        await page.getByRole('heading', { name: 'Which paper holds' }).waitFor();
        await page.goBack();
        await page.getByRole('heading', { name: 'Which hull floats longest' }).waitFor();
        await page.getByText('Trace result →').tap();
        await page.locator('button.event', { hasText: 'Does tape stop the leak?' }).waitFor();
    });
});
