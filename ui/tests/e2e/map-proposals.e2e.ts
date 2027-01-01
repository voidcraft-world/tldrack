/**
 * A session suggests a follow-up, and the operator sees what would travel, edits it, approves it and takes it back. Nothing else on the
 * rack moves: no session, run, review, fix or plan step comes of it.
 *
 * Planted break: have `approve_text` take the text that is in the box instead of the one that was reviewed, and the key is refused.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { MAP_PAGE } from '../../src/config/pages.ts';
import {
    UI_TIMEOUT_MS,
    bridge_json,
    current_rack,
    open_page,
    post_from_pane,
    push_plan,
    set_feature,
    snapshot,
    start_rack,
    stop_rack,
    watch,
} from './harness.ts';
import { ask_map, enroll_project, measuring_session, serve_map } from './map-desk.ts';

const { base } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8'));
const MINE = 'Ring the bell once on the phone while three are queued.\nStop when one ring takes longer than a second.';

before(() => start_rack({ reviewer: 'double' }));
after(() => stop_rack());

test('a follow-up is previewed, edited, approved and taken back, and starts nothing', async () => {
    await serve_map();
    await set_feature('shared_memory', true);
    await set_feature('adversarial_review', true);
    const page = await open_page(MAP_PAGE, 'phone');
    page.setDefaultTimeout(UI_TIMEOUT_MS);
    await enroll_project(page);
    const project = (await ask_map(page, { op: 'projects' })).projects[0].id;
    const step = base.steps.find((each: { state: string }) => each.state === 'todo').id as string;
    const plan = await push_plan(join(current_rack().root, 'docs/plans/endings.html'), base);
    const { goals } = await ask_map(page, {
        op: 'create_goal',
        project,
        press: 'the-goal',
        state: 'active',
        reason: null,
        says: {
            title: 'Ring in time',
            owner: null,
            intent: 'One second or less',
            revisit: null,
            features: [],
            decisions: [],
            plans: [{ plan, step }],
            exclusions: [],
            cases: [{ id: 'new-1', title: 'Ring once', conditions: 'Phone, three queued' }],
        },
    });
    const goal = goals[0];
    const [suggests, other] = [await measuring_session('bells-1'), await measuring_session('bells-2')];
    async function result(measure: typeof suggests, title: string, outcome: string, verdict: string) {
        await measure(title, outcome, 'Phone, three queued');
        const ref = (await ask_map(page, { op: 'search', project, text: title, known_at: null })).records[0].id;
        await ask_map(page, {
            op: 'read_case',
            project,
            press: 'read-' + verdict,
            goal: goal.id,
            goal_rev: goal.rev,
            case: goal.cases[0].id,
            ref,
            if_read: 0,
            verdict,
            reason: outcome,
            conditions: 'Phone, three queued',
        });
        return ref;
    }
    const late = await result(suggests, 'Late bell', 'Six seconds', 'contradicts');
    await result(other, 'Prompt bell', 'Under a second', 'supports');
    const [{ idea }] = (await post_from_pane('bells-1', '/map', [
        {
            op: 'propose',
            project,
            press: 'suggest-1',
            title: 'Does a shorter queue ring in time?',
            detail: null,
            test: 'Ring it with one queued.',
            owner: null,
            scope: null,
            origin: null,
            revisit: 'Two rings in time',
            evidence: [late],
        },
    ])) as any[];
    await ask_map(page, {
        op: 'decide',
        press: 'take-the-idea',
        project,
        idea: idea.id,
        if_rev: idea.rev,
        decision: 'accept',
        reason: null,
        scope: null,
        revisit: null,
        evidence: [],
    });
    async function others() {
        const { sessions } = await snapshot();
        const [fixes, reviews, plans] = await Promise.all(['/fixes', '/reviews', '/plans'].map((path) => bridge_json<any>(path)));
        return {
            sessions: sessions.map((row) => row.session).sort(),
            fixes: fixes.jobs,
            reviews: reviews.reviews,
            plans: plans.plans.map((each: any) => each.plan),
        };
    }
    const before_it = await others();

    await page.getByLabel('Project', { exact: true }).selectOption(project);
    await page.getByRole('button', { name: /GOAL CASES/ }).tap();
    const panel = page.getByRole('region', { name: 'Roadmap' });
    await panel.getByText('Compare next checks').tap();
    const opener = panel.getByRole('button', { name: 'Prepare a handoff' });
    await opener.press('Enter');
    const preview = panel.getByRole('region', { name: 'Handoff preview' });
    await preview.getByRole('heading', { name: 'What would travel' }).waitFor();
    for (const words of ['1 other session did work that you read against this case.', 'Nobody has seen this.'])
        await preview.getByText(words).waitFor();
    assert.match(await preview.locator('[data-side="against"]').innerText(), /Late bell[\s\S]*same session as the suggestion/);
    const text = preview.getByRole('textbox', { name: 'Text' });
    const draft = await text.inputValue();
    assert.ok(draft.includes('Does a shorter queue ring in time?') && !/(idea|result|goal)-[0-9a-f]{12}/.test(draft), draft);
    await page.keyboard.press('Escape');
    await preview.waitFor({ state: 'detached' });
    assert.ok(await opener.evaluate((node) => node === document.activeElement));

    await opener.tap();
    await preview.getByRole('combobox', { name: 'For' }).selectOption(`${plan}/${step}`);
    await preview.getByText('Added to step ' + step).waitFor();
    await text.fill('Read ' + late);
    await preview.getByRole('button', { name: 'Review text' }).tap();
    await preview
        .getByRole('alert')
        .getByText(/means nothing outside this rack/)
        .waitFor();
    const approve = preview.getByRole('button', { name: 'Approve this text' });
    assert.ok(await approve.isDisabled());
    await text.fill(MINE);
    assert.ok(await approve.isDisabled());
    await preview.getByRole('button', { name: 'Review text' }).press('Enter');
    const diff = preview.getByRole('group', { name: 'Reviewed change' });
    await diff.getByText('+ Ring the bell once').first().waitFor();
    for (const colorScheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme });
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        assert.ok(await preview.evaluate((node) => node.scrollWidth <= node.clientWidth));
        for (const button of await preview.getByRole('button').all()) assert.ok((await button.boundingBox())!.height >= 44);
    }
    await approve.press('Enter');
    await preview.getByText('Approved and kept here. Nothing was sent or started.').waitFor();
    await preview.getByText(/You approved version 1/).waitFor();
    assert.deepEqual(await others(), before_it);
    await preview.getByRole('button', { name: 'Close' }).tap();

    await panel.getByRole('button', { name: 'Texts to hand on' }).tap();
    const kept = panel.locator('.texts');
    await kept.getByText('Still holds.').waitFor();
    assert.equal(await kept.locator('pre').innerText(), MINE);
    const moved = {
        ...base,
        steps: base.steps.map((each: { id: string }) => (each.id === step ? { ...each, notes: 'Do it by hand.' } : each)),
    };
    await push_plan(join(current_rack().root, 'docs/plans/endings.html'), moved);
    await panel.getByRole('button', { name: 'Hide texts to hand on' }).tap();
    await panel.getByRole('button', { name: 'Texts to hand on' }).tap();
    await kept.getByText('No longer holds: the plan step changed or is over.').waitFor();
    await kept.getByRole('button', { name: 'Take back' }).press('Enter');
    await kept.getByText('Declined').waitFor();
    assert.equal(await kept.locator('pre').count(), 0);

    const url = page.url().split('#')[0] + '#project=' + project;
    for (const reading of ['&record=' + late + '&reading=1', '&pilot=1']) {
        await page.goto(url + reading);
        await page
            .getByRole(reading === '&pilot=1' ? 'region' : 'button', {
                name: reading === '&pilot=1' ? 'Local pilot' : 'Show full map',
                exact: true,
            })
            .waitFor();
        assert.equal(await page.getByText(/handoff|hand on/i).count(), 0);
    }
    assert.deepEqual(watch(page).problems(), []);
    await page.close();
});
