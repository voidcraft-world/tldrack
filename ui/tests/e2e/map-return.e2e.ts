/** Two results before review and a third during it. The third belongs to the next batch. */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { MAP_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS,
    agent_session,
    current_rack,
    open_page,
    origin_repository,
    post_from_pane,
    set_feature,
    snapshot,
    spawn_shell,
    start_rack,
    stop_rack,
    watch,
} from './harness.ts';
import { open_map_tools } from './map-desk.ts';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

test('return to the evidence without moving the review cutoff or starting work', async () => {
    origin_repository();
    await set_feature('project_map', true);
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    const sent: { op: string; rev?: number; since?: number; through?: number; after?: string }[] = [];
    // Exercise the real cursor and its bounds with a small batch.
    await page.route('**/map', async (route) => {
        const body = route.request().postDataJSON();
        sent.push(body);
        await route.continue(body.op === 'changes_since' ? { postData: JSON.stringify({ ...body, limit: 2 }) } : {});
    });
    await page.getByText('Manage projects').tap();
    await page.getByLabel('Repository').selectOption({ index: 1 });
    await page.getByText('Enroll repository').tap();
    await page.getByText('Choose a project to see its indexed runs.').waitFor();
    const picker = page.getByLabel('Project', { exact: true });
    await picker.selectOption({ index: 1 });
    const recap = page.getByRole('region', { name: 'Project recap' });
    await recap.locator('.review').tap();
    await recap.getByText(/No next question yet/).waitFor();
    assert.equal(
        sent.some(({ op }) => ['remember_focus', 'allocate_slots', 'acknowledge_through'].includes(op)),
        false
    );

    await spawn_shell('paper');
    const cwd = current_rack().root;
    const worker = agent_session('paper', cwd);
    const session_id = worker.transcript.split('/').at(-1)!.replace('.jsonl', '');
    const leave = async (title: string, question?: string) => {
        await worker.ask('Test ' + title);
        await post_from_pane('paper', '/hook?event=PreToolUse', [
            {
                hook_event_name: 'PreToolUse',
                session_id,
                transcript_path: worker.transcript,
                cwd,
                tool_name: 'Bash',
                tool_input: { command: 'tldrack turn result' },
            },
        ]);
        await post_from_pane('paper', '/turn/result', [
            {
                press: 'paper-check-' + title,
                title,
                outcome: title + ' floated.',
                how: 'One basin.',
                weakest: 'Fresh water only.',
                next: question
                    ? { decision: question, changes: 'Order ' + title + ' for the boats.', unless: 'It sinks in salt water.' }
                    : null,
                scope: null,
                pr: null,
                evidence: [],
            },
        ]);
        await worker.say('Test finished.');
    };
    await leave('Cotton', 'Buy cotton?');
    await leave('Linen', 'Stock linen?');
    const names = async () => (await snapshot()).sessions.map((row) => row.session).sort();
    const before_reading = await names();
    const refresh = recap.getByText('Refresh recap');
    await refresh.press('Enter');
    const checks = recap.locator('.check');
    const first_control = recap.locator('.newer button, .check').first();
    await checks.first().waitFor();
    const review = recap.getByRole('button', { name: /Start from here · r/ });
    const cutoff = Number((await review.innerText()).split('· r')[1]);
    assert.ok(cutoff > 0);
    assert.equal(await review.isEnabled(), true);
    await recap.locator('#review-coverage', { hasText: '2 of 4 changes loaded.' }).waitFor();
    for (const width of [1440, 720, 390]) {
        await page.setViewportSize({ width, height: 900 });
        for (const colorScheme of ['dark', 'light'] as const) {
            await page.emulateMedia({ colorScheme });
            assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        }
    }
    assert.equal(await first_control.evaluate((node) => node === document.activeElement), true);
    await page.keyboard.press('Enter');
    const card = page.getByRole('region', { name: 'Selection', exact: true });
    await card.getByText('Fresh water only.').waitFor();
    const address = page.url();
    await page.keyboard.press('Escape');
    const inspected = recap.getByRole('button', { name: /As inspected/ });
    await inspected.waitFor();
    assert.equal(await first_control.evaluate((node) => node === document.activeElement), true);
    const rev = Number((await inspected.innerText()).match(/r(\d+)/)![1]);
    await inspected.tap();
    await card.getByText(/at that time/).waitFor();
    assert.equal(sent.filter(({ op }) => op === 'select').at(-1)?.rev, rev);
    await page.keyboard.press('Escape');
    await recap.getByText('Dismiss for this visit').first().tap();
    assert.equal(await checks.count(), 1);
    await recap.getByText(/Restore dismissed/).tap();
    const idea = 'Compare both fabrics?';
    const alternative = recap.locator('article').nth(1);
    await recap.getByRole('button', {name: /Jump to alternatives/}).tap();
    assert.ok(await alternative.locator('.compare').evaluate(node => node === document.activeElement));
    await page.keyboard.press('Enter');
    await checks.nth(1).waitFor();
    await alternative.getByText('Pin idea').tap();
    await alternative.getByLabel('Question', { exact: true }).fill(idea);
    await alternative.getByLabel('How to check').fill('Float both for one hour.');
    await alternative.getByText('Save', { exact: true }).tap();
    await alternative.getByText(/Pinned · Open in IDEAS/).waitFor();

    await leave('Wax');
    await review.tap();
    await recap.getByText(/Later changes stay pending/).waitFor();
    assert.equal(sent.find(({ op }) => op === 'acknowledge_through')?.through, cutoff);
    const more = recap.getByText('Load more changes');
    await more.tap();
    await more.waitFor({ state: 'detached' });
    const pages = sent.filter(({ op, after }) => op === 'changes_since' && after);
    assert.ok(pages.length && pages.every((row) => row.rev === cutoff && row.since === 0));
    await page.reload();
    await page.getByText('Open project recap').tap();
    await recap.locator('.review').tap();
    await recap.getByText(new RegExp('Changes since review · r' + cutoff + ' →')).waitFor();
    await recap.getByText(/Wax/).first().waitFor();
    await inspected.waitFor();
    const newer = recap.locator('article').first().locator('.newer');
    assert.match(await newer.innerText(), /same session[^]*Wax\s+Wax floated\./);
    const in_sight = (node: Element) =>
        [...node.children].every((child) => {
            const { left, top, height } = child.getBoundingClientRect();
            return node.contains(document.elementFromPoint(left + 4, top + height / 2));
        });
    assert.ok(await newer.evaluate(in_sight), 'the newer result is seen at 390 pixels on opening Review');
    const saved = recap.locator('article').filter({ hasText: idea });
    await saved.locator('.compare').tap();
    await saved.getByText('Park', { exact: true }).tap();
    await saved.getByLabel('Reason').fill('Need both fabrics.');
    await saved.getByLabel('Revisit when').fill('The sample arrives.');
    await saved.getByText('Save', { exact: true }).tap();
    await recap.getByText(/1 parked/).waitFor();
    await recap.getByText('All changes', { exact: false }).first().tap();
    await open_map_tools(page);
    await recap.locator('.direction [role=treeitem]').first().tap();
    await recap.locator('.expanded-row summary').first().waitFor();
    assert.deepEqual(await names(), before_reading);
    assert.equal(sent.filter(({ op }) => op === 'mark_seen').length, 1);
    assert.equal(
        sent.some(({ op }) => op === 'allocate_slots'),
        false
    );
    const before_link = sent.length;
    await page.goto(address);
    await card.getByText('Fresh water only.').waitFor();
    assert.equal(await recap.count(), 0);
    assert.equal(
        sent.slice(before_link).some(({ op }) => ['changes_since', 'next_questions', 'remember_focus'].includes(op)),
        false
    );
    assert.deepEqual(watch(page).problems(), []);
});
