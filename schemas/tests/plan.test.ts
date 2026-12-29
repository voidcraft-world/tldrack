import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import { lead_run_schema, lead_step_schema } from '../src/lead.ts';
import { lead_launch_request_schema } from '../src/lead.ts';
import {
  CHECKLIST_STATES,
  PLAN_ASK_ABOUT_MAX,
  PLAN_STEP_STATES,
  checklist_sync_schema,
  checklist_view_schema,
  plan_ask_request_schema,
  plan_detail_schema,
  plan_list_schema,
  plan_schema,
  plans_unchanged_schema,
  plans_state_schema,
} from '../src/plan.ts';

/**
 * The plan contract against the vectors the bridge's checker reads too (`bridge/tests/test_plan_doc.py`).
 * A `shape: false` case is one only the checker's rules refuse: this schema must still accept it, or the
 * page would lose a plan the bridge is about to explain.
 */

type Path = (string | number)[];
interface Case {
  name: string;
  set?: [Path, unknown][];
  plan?: unknown;
  problem?: string;
  shape?: boolean;
}
interface Vectors {
  base: unknown;
  mirror_max: number;
  /** The bridge's own answers, as `bridge/tests/test_plans.py` holds it to them. */
  answers: { list: { plans: object[] }; list_unchanged: object; detail: { plan: object }; detail_unchanged: object; detail_missing: object };
  valid: Case[];
  invalid: Case[];
}

const vectors = JSON.parse(readFileSync(new URL('./fixtures/plan-vectors.json', import.meta.url), 'utf8')) as Vectors;

/** The case's plan: its own, or the base with each `set` pair applied. */
function plan_of(item: Case): unknown {
  if (item.plan !== undefined) return item.plan;
  const plan = structuredClone(vectors.base) as Record<string | number, unknown>;
  for (const [path, value] of item.set ?? []) {
    let at = plan;
    for (const key of path.slice(0, -1)) at = at[key] as Record<string | number, unknown>;
    at[path.at(-1)!] = value;
  }
  return plan;
}

describe('the plan contract', () => {
  for (const item of vectors.valid) {
    it(`accepts ${item.name}`, () => {
      const parsed = plan_schema.safeParse(plan_of(item));
      assert.ok(parsed.success, parsed.success ? '' : JSON.stringify(parsed.error.issues));
    });
  }

  for (const item of vectors.invalid) {
    it(`${item.shape ? 'refuses' : 'leaves to the checker'}: ${item.name}`, () => {
      assert.equal(plan_schema.safeParse(plan_of(item)).success, !item.shape);
    });
  }

  it('drops a key it does not know instead of refusing the plan', () => {
    const plan = plan_of({ name: 'extra', set: [[['next_format_key'], 1]] });
    const parsed = plan_schema.parse(plan);
    assert.equal('next_format_key' in parsed, false);
  });

  it('names the four states a step can be in', () => {
    assert.deepEqual([...PLAN_STEP_STATES], ['todo', 'doing', 'done', 'dropped']);
  });

  it('reads GET /plans', () => {
    const body = {
      plans: [{
        key: '0123456789abcdef', path: '/work/app/docs/plan.html', synced_at: 1764300000, followers: ['L-1'], has_page: true, plan: vectors.base,
        view: {
          wave: { '1.1': 1, '1.2': 2, '2.1': 2, '2.2': 3 },
          status: { '1.1': 'done', '1.2': 'doing', '2.1': 'ready', '2.2': 'waiting' },
          progress: { done: 1, doing: 1, ready: 1, waiting: 1, dropped: 0, owed: 4 },
        },
      }],
    };
    const parsed = plans_state_schema.parse(body).plans[0]!;
    assert.equal(parsed.plan.steps.length, 4);
    assert.equal(parsed.view.status['2.1'], 'ready');
    assert.equal(plans_state_schema.safeParse({ plans: [{ ...body.plans[0], key: 'not-a-key' }] }).success, false);
    // The directory it belongs to: absent on an older bridge.
    assert.equal('directory' in parsed, false);
    assert.equal(plans_state_schema.parse({ plans: [{ ...body.plans[0], directory: '/work/app' }] }).plans[0]!.directory, '/work/app');
    // The operator's mark: absent on an older bridge, null while unmarked, else when.
    assert.equal('completed_at' in parsed, false);
    for (const completed_at of [null, 1764300001.5]) {
      assert.equal(plans_state_schema.parse({ plans: [{ ...body.plans[0], completed_at }] }).plans[0]!.completed_at, completed_at);
    }
    // Every plan a full mirror holds, and no more.
    const mirror = (count: number) => ({ plans: Array.from({ length: count }, () => body.plans[0]) });
    assert.equal(plans_state_schema.safeParse(mirror(vectors.mirror_max)).success, true);
    assert.equal(plans_state_schema.safeParse(mirror(vectors.mirror_max + 1)).success, false);
  });
});

describe('the smaller answers of GET /plans', () => {
  const { list, list_unchanged, detail, detail_unchanged, detail_missing } = vectors.answers;
  const whole = { ...detail, plan: { ...detail.plan, plan: vectors.base } };

  it('reads the list, one plan, and a plan that is not there, and loses no key of them', () => {
    assert.deepEqual(plan_list_schema.parse(list), list);
    assert.deepEqual(plan_detail_schema.parse(whole), whole);
    assert.deepEqual(plan_detail_schema.parse(detail_missing), detail_missing);
  });

  it('an unchanged answer is one of its own, never a list or a plan', () => {
    for (const body of [list_unchanged, detail_unchanged]) {
      assert.equal(plans_unchanged_schema.safeParse(body).success, true);
      assert.equal(plan_list_schema.safeParse(body).success || plan_detail_schema.safeParse(body).success, false);
    }
    assert.equal(plans_unchanged_schema.safeParse(list).success, false);
  });

  it('neither shape passes for the other, for every plan whole, or for a version this page does not know', () => {
    assert.equal(plans_state_schema.safeParse(list).success, false);
    assert.equal(plan_list_schema.safeParse({ plans: [whole.plan] }).success, false);
    assert.equal(plan_list_schema.safeParse({ ...list, format: 'tldrack-plan-list/2' }).success, false);
    assert.equal(plan_detail_schema.safeParse({ ...whole, format: 'tldrack-plan-detail/2' }).success, false);
  });

  it('a row needs every field a list draws, and may say one more', () => {
    const row = list.plans[0]!;
    for (const name of Object.keys(row)) {
      const less = Object.fromEntries(Object.entries(row).filter(([key]) => key !== name));
      assert.equal(plan_list_schema.safeParse({ ...list, plans: [less] }).success, false, name);
    }
    assert.deepEqual(plan_list_schema.parse({ ...list, plans: [{ ...row, next_key: 1 }] }), list);
  });
});

describe('getting at plans from the rack', () => {
  it('a plan request is one of two kinds, each with its own field', () => {
    assert.ok(plan_ask_request_schema.safeParse({ kind: 'new', session: 'vc-3', about: 'a faster first load' }).success);
    assert.ok(plan_ask_request_schema.safeParse({ kind: 'import', session: 'vc-3', path: 'docs/old.md' }).success);
    assert.equal(plan_ask_request_schema.safeParse({ kind: 'new', session: 'vc-3', path: 'docs/old.md' }).success, false);
    assert.equal(plan_ask_request_schema.safeParse({ kind: 'run', session: 'vc-3', about: 'x' }).success, false);
    assert.equal(plan_ask_request_schema.safeParse({ kind: 'new', session: 'vc-3', about: '' }).success, false);
    const paragraphs = 'Move parsing off the main thread.\n\nIt blocks the first paint.';
    assert.ok(plan_ask_request_schema.safeParse({ kind: 'new', session: 'vc-3', about: paragraphs }).success);
    assert.ok(plan_ask_request_schema.safeParse({ kind: 'new', session: 'vc-3', about: 'x'.repeat(PLAN_ASK_ABOUT_MAX) }).success);
    assert.equal(plan_ask_request_schema.safeParse({ kind: 'new', session: 'vc-3', about: 'x'.repeat(PLAN_ASK_ABOUT_MAX + 1) }).success, false);
  });

  it('a request names a session or asks for a new one, never both and never neither', () => {
    assert.ok(plan_ask_request_schema.safeParse({ kind: 'new', about: 'x', new_session: {} }).success);
    assert.ok(plan_ask_request_schema.safeParse({ kind: 'import', path: 'docs/old.md', new_session: { cwd: '/work/app' } }).success);
    assert.equal(plan_ask_request_schema.safeParse({ kind: 'new', about: 'x' }).success, false);
    assert.equal(plan_ask_request_schema.safeParse({ kind: 'new', about: 'x', session: 'vc-3', new_session: {} }).success, false);
    assert.equal(plan_ask_request_schema.safeParse({ kind: 'new', about: 'x', new_session: { profile: 'claude-a' } }).success, false);
  });

  it('a launch names a plan by its key, never by a path', () => {
    assert.equal(lead_launch_request_schema.parse({ profile: 'auto', plan: '0123456789abcdef' }).plan, '0123456789abcdef');
    assert.equal(lead_launch_request_schema.safeParse({ profile: 'auto', plan: '/work/app/docs/plan.html' }).success, false);
    assert.equal(lead_launch_request_schema.parse({ profile: 'auto' }).plan, undefined);
  });
});

describe('a LEAD run that follows a plan', () => {
  const step = {
    step_id: 'S1', title: '1.2 A budget per stage', kind: 'change', lane: 'claude', state: 'working', parked: false,
    worker_session: 'wt-budget', worker_live: true, profile: null, branch: 'lead/r1-s1', pr_url: null, ci: null,
  };
  const run = {
    id: 'R1128-a592', title: 'Wave 2', state: 'open', lead_session: 'lead-one', lead_live: true, profile: null,
    plan_path: '/work/app/docs/plan.html', created_at: 1764300000, steps: [], decisions: [],
  };

  it('carries the plan step and the plan key', () => {
    assert.equal(lead_step_schema.parse({ ...step, plan_step: '1.2' }).plan_step, '1.2');
    assert.equal(lead_run_schema.parse({ ...run, plan_key: '0123456789abcdef' }).plan_key, '0123456789abcdef');
  });

  it('still reads a bridge that sends neither', () => {
    assert.equal(lead_step_schema.parse(step).plan_step, undefined);
    assert.equal(lead_run_schema.parse(run).plan_key, undefined);
  });
});

interface ChecklistCase {
  name: string;
  body: unknown;
}
const checklist_vectors = JSON.parse(
  readFileSync(new URL('./fixtures/checklist-vectors.json', import.meta.url), 'utf8'),
) as { valid: ChecklistCase[]; invalid: ChecklistCase[] };

describe('the checklist contract', () => {
  for (const item of checklist_vectors.valid) {
    it(`accepts ${item.name}`, () => {
      const parsed = checklist_sync_schema.safeParse(item.body);
      assert.ok(parsed.success, parsed.success ? '' : JSON.stringify(parsed.error.issues));
    });
  }

  for (const item of checklist_vectors.invalid) {
    it(`refuses ${item.name}`, () => {
      assert.equal(checklist_sync_schema.safeParse(item.body).success, false);
    });
  }

  it('names the three states an item can be in', () => {
    assert.deepEqual([...CHECKLIST_STATES], ['todo', 'working', 'done']);
  });

  it('reads a /checklist answer with its row progress', () => {
    const view = checklist_view_schema.parse({
      owner: '11111111-1111-4111-8111-111111111111', session: 'rs-dev-a', title: 'Ship the import', source: '/work/app/TODO.md',
      synced_at: 1764300000, updated_at: 1764300001,
      items: [
        { id: 'c0a1b2c3', text: 'Read the old format', state: 'done', updated_by: null },
        { id: 'c1b2c3d4', text: 'Write the parser', state: 'working', updated_by: '11111111-1111-4111-8111-111111111111' },
      ],
      progress: { done: 1, total: 2, current: 'Write the parser', title: 'Ship the import' },
    });
    assert.equal(view.progress.current, 'Write the parser');
  });
});
