import assert from 'node:assert/strict';
import { it } from 'node:test';

import { lead_state_schema, MAX_RUN_STEPS } from '../src/lead.ts';
import { task_group_schema } from '../src/task-groups.ts';

it('the rack reads a full LEAD run and its open group, with a bound on both', () => {
    const steps = Array.from({ length: MAX_RUN_STEPS }, (_, i) => ({
        step_id: `S${i + 1}`, title: 'Change', kind: 'change', lane: 'claude', state: 'closed',
        parked: false, worker_session: null, worker_live: false, profile: null, branch: null, pr_url: null, ci: null,
    }));
    const run = {
        id: 'R1128-a592', title: 'Plan', state: 'open', lead_session: 'lead-one', lead_live: true, profile: null,
        plan_path: null, created_at: 1764300000, steps, decisions: [],
    };
    const workers = steps.map(({ step_id }) => ({
        branch: `lead/${step_id}`, session: `wt-${step_id}`, stage: 'ready', note: '', error: null, pr_status: 'open', pr_url: null,
    }));
    const group = {
        id: '7edbee13-d719-47c1-86ad-a91af0867290', parent_id: 'fb230511-71ee-42cd-9ed5-97591b9dd572',
        parent_session: 'lead-one', label: 'Plan', auto_pr: true, sealed: false, membership: 'open', release: 'each',
        percent: 100, total: workers.length, ready: workers.length, opened: workers.length, blockers: 0, phase: 'complete', workers,
    };
    assert.equal(lead_state_schema.parse({ runs: [run] }).runs[0]?.steps.length, MAX_RUN_STEPS);
    assert.equal(task_group_schema.parse(group).workers.length, MAX_RUN_STEPS);
    assert.equal(task_group_schema.safeParse({ ...group, release: 'batch' }).success, false);
    assert.equal(task_group_schema.safeParse({ ...group, membership: 'fixed' }).success, false);
    steps.push({ ...steps[0]!, step_id: 'extra' });
    workers.push({ ...workers[0]!, branch: 'extra', session: 'extra' });
    assert.equal(lead_state_schema.safeParse({ runs: [run] }).success, false);
    assert.equal(task_group_schema.safeParse({ ...group, total: workers.length }).success, false);
});
