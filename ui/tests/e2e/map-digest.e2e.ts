/** The daily list has a limit. A result and the mark on its session have lives outside that list. */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import type { Page } from 'playwright';
import { MAP_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS, agent_session, come_back, current_rack, open_page, open_rack, origin_repository,
    post_from_pane, review_double, select_row, session_row, set_feature, spawn_shell, start_rack, stop_rack, watch,
} from './harness.ts';
import { open_map_tools } from './map-desk.ts';

function requests(page: Page) {
    const sent: { op: string; rev?: number }[] = [];
    page.on('request', (request) => {
        if (new URL(request.url()).pathname === '/map') sent.push(request.postDataJSON());
    });
    return sent;
}

describe('reading the results of a busy night', () => {
    before(() => start_rack({ reviewer: 'double' }));
    after(() => stop_rack());

    test('only the press takes slots, and the fourth card is still searchable', async () => {
        origin_repository();
        await set_feature('project_map', true);
        review_double.checkmark(true);
        const map = await open_page(MAP_PAGE, 'phone');
        map.setDefaultTimeout(UI_TIMEOUT_MS);
        await map.setViewportSize({ width: 390, height: 844 });
        const sent = requests(map);
        await map.getByText('Manage projects').tap();
        await map.getByLabel('Repository').selectOption({ index: 1 });
        await map.getByText('Enroll repository').tap();
        await map.getByText('Choose a project to see its indexed runs.').waitFor();

        const cwd = current_rack().root;
        for (const [name, prompt, reply] of [
            ['answer', 'Which fold held?', 'The wide fold.'],
            ['ordinary', 'Sort the paper.', 'Sorted.'],
            ['waiting', 'Order paper.', 'Which weight should I order?'],
        ] as const) {
            await spawn_shell(name);
            const session = agent_session(name, cwd);
            await session.ask(prompt);
            await session.say(reply);
        }
        await spawn_shell('testers');
        const agent = agent_session('testers', cwd);
        const session_id = agent.transcript.split('/').at(-1)!.replace('.jsonl', '');
        const titles = ['Cotton', 'Wax', 'Linen', 'Kraft'];
        for (const [i, title] of titles.entries()) {
            await agent.ask('Test ' + title);
            await post_from_pane('testers', '/hook?event=PreToolUse', [{
                hook_event_name: 'PreToolUse', session_id, transcript_path: agent.transcript, cwd,
                tool_name: 'Bash', tool_input: { command: 'tldrack turn result' },
            }]);
            await post_from_pane('testers', '/turn/result', [{
                title, outcome: title + ' lasted an hour.', how: 'Ten boats.', weakest: 'One pond.',
                next: { decision: 'Order more?', changes: 'A leak rules out ' + title, unless: 'All boats float.' },
                scope: null, pr: null, evidence: [], press: 'paper-test-00000' + i,
            }]);
            await agent.say('Finished the test.');
        }
        await map.getByLabel('Project', { exact: true }).selectOption({ index: 1 });
        await open_map_tools(map);
        const toggle = map.getByRole('button', { name: /READING DIGEST/ });
        await toggle.waitFor();
        const allocations = () => sent.filter(({ op }) => op === 'allocate_slots').length;
        assert.equal(allocations(), 0);
        await toggle.press('Enter');
        const summaries = map.locator('#map-digest .summary');
        await summaries.nth(2).waitFor();
        assert.equal(await summaries.count(), 3);
        const shown = await summaries.allTextContents();
        const fourth = titles.find((title) => !shown.some((text) => text.includes(title)))!;
        assert.ok(fourth);
        assert.match(shown[0]!, /What could change.*A leak rules out.*lasted an hour/);
        await summaries.first().tap();
        const selection = map.getByRole('region', { name: 'Selection', exact: true });
        await selection.getByText('One pond.').waitFor();
        await selection.getByText('Sources', { exact: true }).waitFor();
        await summaries.first().getByText(/Seen/).waitFor();
        const selected = map.url();
        await come_back(map);
        await map.locator('#map-digest [aria-current=true]').getByText(/Seen/).waitFor();
        assert.equal(map.url(), selected);
        assert.equal(allocations(), 1);
        assert.equal(sent.filter(({ op }) => op === 'mark_seen').length, 1);
        for (const colorScheme of ['dark', 'light'] as const) {
            await map.emulateMedia({ colorScheme });
            assert.ok(await map.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        }

        const limit = map.getByLabel(/Daily limit across all projects/);
        await limit.selectOption('0');
        await map.getByText('Save limit').tap();
        await map.getByText('The daily limit is 0. All results are under TURN CARDS.').waitFor();
        assert.equal(allocations(), 1);
        await map.getByRole('button', { name: /TURN CARDS/ }).tap();
        await map.getByLabel('Title').fill(fourth);
        await map.getByLabel('Title').press('Enter');
        await map.locator('#map-cards .map-run', { hasText: fourth }).tap();
        await selection.getByText(fourth + ' lasted an hour.').waitFor();
        await limit.selectOption('3');
        await map.getByText('Save limit').tap();
        await summaries.nth(2).waitFor();
        assert.equal(allocations(), 2);
        assert.deepEqual(watch(map).problems(), []);
        await map.close();
    });

    test('the rack preserves each mark and reads only the selected session on demand', async () => {
        const rack = await open_rack();
        rack.setDefaultTimeout(UI_TIMEOUT_MS);
        const sent = requests(rack);
        const toggle = rack.getByRole('button', { name: /Result digest/ });
        const marks = async () => {
            const complete = rack.locator('.row__complete-head .row__fold[aria-expanded="false"]');
            if (await complete.count()) await complete.click();
            // The sealed reviewer only stamps completion. rack-rows.spec.ts supplies the unread-answer verdict too.
            const done = /✅|☑️/;
            for (const [name, glyph] of [['waiting', '🙋'], ['answer', done], ['ordinary', done], ['testers', done]] as const)
                await session_row(rack, name).locator('.mark', { hasText: glyph }).waitFor();
        };
        await session_row(rack, 'waiting').waitFor();
        await select_row(rack, 'waiting');
        await marks();
        assert.equal(await toggle.count(), 0);
        await set_feature('project_map', false);
        await come_back(rack);
        await rack.locator('.canvas').getByText('PROJECT MAP').waitFor({ state: 'detached' });
        await marks();
        await select_row(rack, 'testers');
        assert.equal(await toggle.count(), 0);
        await set_feature('project_map', true);
        await come_back(rack);
        await toggle.waitFor();
        assert.deepEqual(sent, []);
        await toggle.press('Enter');
        const region = rack.getByRole('region', { name: 'Result digest' });
        await region.locator('.summary').nth(3).waitFor();
        assert.deepEqual(sent.map(({ op }) => op), ['projects', 'digest', 'select']);
        await region.locator('.summary').first().press('Enter');
        await region.getByText(/Weakest point/).waitFor();
        await come_back(rack);
        await region.getByText(/Weakest point/).waitFor();
        await select_row(rack, 'ordinary');
        await region.waitFor({ state: 'detached' });
        await toggle.click();
        await region.getByText('No matching result.').waitFor();
        assert.equal(await region.locator('.summary').count(), 0);
        assert.deepEqual(watch(rack).problems(), []);
        await set_feature('project_map', false);
        await come_back(rack);
        await toggle.waitFor({ state: 'detached' });
        assert.equal(await region.count(), 0);
        // On return the bridge can refuse the digest before the switch read unmounts it.
        const switched_off = /status of 503 .*\/map\)$|POST \S*\/map: 503$/;
        assert.deepEqual(watch(rack).problems().filter((line) => !switched_off.test(line)), []);
    });
});
