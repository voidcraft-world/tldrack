/** What several journeys of the map begin with: a project that is on, a request of the operator, and a turn that leaves a result. */
import type { Page } from 'playwright';
import { agent_session, current_rack, origin_repository, post_from_pane, set_feature, spawn_shell } from './harness.ts';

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

/** A session, and what has one turn of it measure something and say so. */
export async function measuring_session(name: string) {
    await spawn_shell(name);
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
