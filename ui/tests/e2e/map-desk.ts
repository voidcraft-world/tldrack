/** What several journeys of the map begin with: a project that is on, a request of the operator, and a turn that leaves a result. */
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import type { Locator, Page } from 'playwright';
import { agent_session, bridge_json, current_rack, origin_repository, post_from_pane, run_in_pane, set_feature, snapshot, spawn_shell } from './harness.ts';

/** One request of the operator to the map, as the page itself sends it. */
export function ask_map(map: Page, request: object): Promise<any> {
    return map.evaluate(async (body) => {
        const { secret } = await (await fetch('/decision-secret', { headers: { Accept: 'application/json' } })).json();
        const headers = { 'Content-Type': 'application/json', 'X-VC-Decision-Secret': secret };
        const reply = await fetch('/map', { method: 'POST', headers, body: JSON.stringify(body) });
        const value = await reply.json();
        if (!reply.ok) throw new Error(value.error);
        return value;
    }, request);
}

/** Before the page is opened. */
export async function serve_map(): Promise<void> {
    origin_repository();
    await set_feature('project_map', true);
}

/** Enrolls the only repository there is, on a narrow touch screen. */
export async function enroll_project(map: Page): Promise<void> {
    await map.setViewportSize({ width: 390, height: 844 });
    await map.getByText('Manage projects').tap();
    await map.getByLabel('Repository').selectOption({ index: 1 });
    await map.getByText('Enroll repository').tap();
    await map.getByText('Choose a project to see its indexed runs.').waitFor();
}

export async function open_map_tools(page: Page): Promise<void> {
    await page.getByRole('button', { name: 'Search, tools & 3D' }).press('Enter');
}

/** A session, and what has one turn of it measure something and say so. */
export async function measuring_session(name: string) {
    await spawn_shell(name);
    // A pane that is new to the bridge is looked for only so often: `PaneSessionCache.MISS_SECONDS` in bridge/tldrack/snapshot.py.
    await new Promise((done) => setTimeout(done, 500));
    const cwd = current_rack().root;
    const agent = agent_session(name, cwd);
    const session_id = agent.transcript.split('/').at(-1)!.replace('.jsonl', '');
    return async (title: string, outcome: string, conditions: string) => {
        await agent.ask('Measure: ' + title);
        await post_from_pane(name, '/hook?event=PreToolUse', [{
            hook_event_name: 'PreToolUse', session_id, transcript_path: agent.transcript, cwd,
            tool_name: 'Bash', tool_input: { command: 'tldrack turn result' },
        }]);
        await post_from_pane(name, '/turn/result', [{
            title, outcome, how: 'One session.', weakest: 'One machine.', next: null,
            scope: { paths: ['endings/confirm.ts'], revision: null, conditions }, pr: null, evidence: [], press: 'test-' + title.replace(/\W/g, ''),
        }]);
        await agent.say('Measured.');
    };
}

/** A follow-up with two readings, ready for the operator to review. */
export async function bell_question(page: Page, project: string, plan?: string, step?: string) {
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
            plans: plan ? [{ plan, step }] : [],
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
    return { goal, late };
}

/** What no press on the map may change: the sessions, and what the rack has of fixes, reviews and plans. */
export async function around_the_map() {
    const { sessions } = await snapshot();
    const [fixes, reviews, plans] = await Promise.all(['/fixes', '/reviews', '/plans'].map((path) => bridge_json<any>(path)));
    return {
        sessions: sessions.map((row) => row.session).sort(),
        fixes: fixes.jobs,
        reviews: reviews.reviews,
        plans: plans.plans.map((each: any) => each.plan),
    };
}

/** In both themes nothing of `part` runs out of a narrow screen, and every control is big enough for a thumb. */
export async function fits_a_phone(page: Page, part: Locator): Promise<void> {
    for (const colorScheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme });
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        assert.ok(await part.evaluate((node) => node.scrollWidth <= node.clientWidth));
        for (const button of await part.getByRole('button').all()) assert.ok((await button.boundingBox())!.height >= 44);
    }
}

const PLAN_VECTORS = new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url);
const ISLAND = /(<script type="application\/json" id="tldrack-plan">)[\s\S]*?(<\/script>)/;

/** The plan that the fixture has, in a file of its own that the rack was told of. */
export async function plan_file(session: string): Promise<{ path: string; key: string }> {
    const path = join(current_rack().root, 'docs/plans/endings.html');
    const made = await run_in_pane(session, ['plan', 'new', path, '--title', 'Endings']);
    assert.equal(made.status, 0, made.stderr);
    writeFileSync(path, readFileSync(path, 'utf8').replace(ISLAND, (_, open, close) => open + JSON.stringify(JSON.parse(readFileSync(PLAN_VECTORS, 'utf8')).base) + close));
    const told = await run_in_pane(session, ['plan', 'draw', '--plan', path]);
    assert.equal(told.status, 0, told.stderr);
    const { plans } = await bridge_json<{ plans: { key: string }[] }>('/plans');
    assert.equal(plans.length, 1);
    return { path, key: plans[0]!.key };
}
/** The steps of a plan as its file has them. */
export const steps_of = (path: string) => JSON.parse(ISLAND.exec(readFileSync(path, 'utf8'))![0].replace(/^<[^>]*>|<\/script>$/g, '')).steps as any[];
/** A step of it that nobody did yet. */
export const open_step = (path: string): string => steps_of(path).find(({ state }) => state === 'todo').id;
