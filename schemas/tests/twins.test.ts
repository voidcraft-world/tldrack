import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import {
  DECIDE_SURFACE_NAME,
  LAYA_FINE_TUNE_PREFIX,
  LAYA_LEGACY_FINE_TUNE_PREFIX,
  LAYA_LANDING_SURFACES,
  LAYA_LEDGER_KEEP_TEXT,
  LAYA_LEDGER_RACK_SURFACES,
} from '../src/decide.ts';
import { CLOUD_ERROR_MAX, CLOUD_LABEL_MAX, CLOUD_MACHINES_MAX, CLOUD_ROUTES, CLOUD_STATES, CLOUD_VERBS, CloudMachineSchema } from '../src/cloud-host.ts';
import * as findings from '../src/findings.ts';
import * as laya from '../src/laya-review.ts';
import { DEFAULT_CARD_REPO, GITHUB_REPO, KEV_FINALIST_NAME, KEV_FINGERPRINT, KEV_LIVE_STATES, KEV_WHY_MAX } from '../src/laya-review.ts';
import * as lead from '../src/lead.ts';
import * as fixes from '../src/fixes.ts';
import * as lessons from '../src/lessons.ts';
import * as catch_up from '../src/map-catch-up.ts';
import * as map_cards from '../src/map-cards.ts';
import { NEXT_STEP_ACTIONS } from '../src/next-step.ts';
import { PLAN_ASK_ABOUT_MAX, PLAN_ID, PLAN_KEY } from '../src/plan.ts';
import { ENV_PREFIX, LEASE_SCHEDULED_ENV, LEGACY_ENV_PREFIX } from '../src/resource-lease.ts';
import * as playbooks from '../src/playbooks.ts';
import * as map_digest from '../src/map-digest.ts';
import * as map_timeline from '../src/map-timeline.ts';
import * as map_direction from '../src/map-direction.ts';
import * as map_features from '../src/map-features.ts';
import * as map_cases from '../src/map-cases.ts';
import * as map_goals from '../src/map-goals.ts';
import * as idea_links from '../src/map-idea-links.ts';
import * as map_links from '../src/map-links.ts';
import * as map_erase from '../src/map-erase.ts';
import * as map_older from '../src/map-older.ts';
import * as map_near from '../src/map-near.ts';
import * as map_followup from '../src/map-followup.ts';
import * as map_handoff from '../src/map-handoff.ts';
import * as handoff from '../src/map-playbook.ts';
import * as map_proposals from '../src/map-proposals.ts';
import * as map_questions from '../src/map-questions.ts';
import * as map_return from '../src/map-return.ts';
import * as map_revisit from '../src/map-revisit.ts';
import * as map_trial from '../src/map-trial.ts';
import * as map_tried from '../src/map-tried.ts';
import * as project_map from '../src/project-map.ts';
import { CHANGE_DOMAINS } from '../src/rack-events.ts';
import * as reviews from '../src/reviews.ts';
import * as tells from '../src/session-tells.ts';
import * as settings from '../src/settings.ts';
import * as memory from '../src/shared-memory.ts';

/**
 * A constant this package shares with a Python writer is a twin, and a twin drifts silently unless something reads
 * both. These read the Python source as text (no interpreter, no import), so the pin runs wherever `node --test` does.
 */

const ROOT = new URL('../../', import.meta.url);
const python = (path: string) => readFileSync(new URL(path, ROOT), 'utf8');

/** `NAME = ("a", "b")` or `NAME: tuple[str, ...] = ("a", "b")` → ['a', 'b']. */
function tuple(source: string, name: string): string[] {
  const match = new RegExp(`^${name}(?::[^=\\n]+)?\\s*=\\s*\\(([^)]*)\\)`, 'm').exec(source);
  assert.ok(match, `${name} is not a tuple literal any more: update this pin`);
  return [...match[1]!.matchAll(/"([^"]*)"/g)].map((m) => m[1]!);
}

/** `NAME = "value"` → 'value'. */
function string(source: string, name: string): string {
  const match = new RegExp(`^${name}(?::[^=\\n]+)?\\s*=\\s*"([^"]*)"`, 'm').exec(source);
  assert.ok(match, `${name} is not a string literal any more: update this pin`);
  return match[1]!;
}

/** `NAME = 16 * 1024` or `NAME = 9007199254740991`: a product of integer literals, evaluated. */
function integer(source: string, name: string): number {
  const match = new RegExp(`^${name}(?::[^=\\n]+)?\\s*=\\s*([\\d_]+(?:\\s*\\*\\s*[\\d_]+)*)\\s*$`, 'm').exec(source);
  assert.ok(match, `${name} is not a product of integer literals any more: update this pin`);
  return match[1]!.split('*').reduce((product, factor) => product * Number(factor.trim().replaceAll('_', '')), 1);
}

/** `NAME = re.compile(r"…")` → the pattern, anchored the way the TypeScript twin is (Python uses `fullmatch`). */
function pattern(source: string, name: string): string {
  const match = new RegExp(`^${name}\\s*=\\s*re\\.compile\\(\\s*r"([^"]+)"\\s*\\)`, 'm').exec(source);
  assert.ok(match, `${name} is not a re.compile literal any more: update this pin`);
  return `^${match[1]}$`;
}

/** `NAME = MappingProxyType({"code": 400, …})`, wrapped or not → { code: 400, … }. */
function numbers(source: string, name: string): Record<string, number> {
  const match = new RegExp(`^${name}(?::[^=\\n]+)?\\s*=\\s*(?:MappingProxyType\\(\\s*)?\\{([^}]*)\\}`, 'm').exec(source);
  assert.ok(match, `${name} is not a dict literal any more: update this pin`);
  return Object.fromEntries([...match[1]!.matchAll(/"(\w+)":\s*(\d+)/g)].map((m) => [m[1]!, Number(m[2])]));
}

/** `NAME = MappingProxyType({…})` of strings, tuples and dicts → the same as an object, a tuple as a list. */
function table(source: string, name: string): unknown {
  const match = new RegExp(`^${name}(?::[^=\\n]+)?\\s*=\\s*MappingProxyType\\(\\s*(\\{[\\s\\S]*?\\})\\s*\\)`, 'm').exec(source);
  assert.ok(match, `${name} is not a MappingProxyType literal any more: update this pin`);
  return JSON.parse(match[1]!.replaceAll('(', '[').replaceAll(')', ']').replace(/,(\s*[\]}])/g, '$1'));
}

/** `class Name(TypedDict):` → the names of its fields, in order. Of `class Name(Base):`, those of `Base` first. */
function fields(source: string, name: string): string[] {
  const match = new RegExp(`^class ${name}\\((\\w+)[^)]*\\):\\n((?:(?: {4}.*)?\\n)*)`, 'm').exec(source);
  assert.ok(match, `${name} is not a TypedDict any more: update this pin`);
  const own = [...match[2]!.matchAll(/^ {4}(\w+): /gm)].map((m) => m[1]!);
  return match[1] === 'TypedDict' ? own : [...fields(source, match[1]!), ...own];
}

describe('the Python twins', () => {
  it('one open group can hold every change in the largest LEAD run', () => {
    const runs = python('bridge/tldrack/lead/runs.py');
    const plan_steps = integer(python('bridge/tldrack/plan_doc.py'), 'MAX_PLAN_STEPS');
    assert.equal(lead.MAX_RUN_STEPS, Math.max(integer(runs, 'BASE_STEP_LIMIT'), plan_steps * integer(runs, 'STEPS_PER_PLAN_STEP')));
    assert.equal(integer(python('plugins/worktree/worktree/task_groups.py'), 'EACH_MAX_WORKERS'), lead.MAX_RUN_STEPS);
  });

  it('next-step actions: bridge/tldrack/next_step.py ACTIONS', () => {
    assert.deepEqual(tuple(python('bridge/tldrack/next_step.py'), 'ACTIONS'), [...NEXT_STEP_ACTIONS]);
  });

  it('cloud machines: plugins/devices/devices_plugin/cloud_view.py states, verbs, bounds and fields', () => {
    const view = python('plugins/devices/devices_plugin/cloud_view.py');
    assert.deepEqual(tuple(view, 'CLOUD_STATES'), [...CLOUD_STATES]);
    assert.deepEqual(tuple(view, 'CLOUD_VERBS'), [...CLOUD_VERBS]);
    assert.deepEqual(Object.keys(CLOUD_ROUTES), [...CLOUD_VERBS]);
    assert.equal(integer(view, 'MACHINES_MAX'), CLOUD_MACHINES_MAX);
    const command = python('plugins/devices/devices_plugin/operator_command.py');
    assert.equal(integer(command, 'ERROR_MAX'), CLOUD_ERROR_MAX);
    assert.equal(integer(command, 'LABEL_MAX'), CLOUD_LABEL_MAX);
    const machine = /^def _machine\([\s\S]*?\n {4}return \{\n([\s\S]*?)\n {4}\}/m.exec(view);
    assert.ok(machine, '_machine does not return a dict literal any more: update this pin');
    assert.deepEqual([...machine[1]!.matchAll(/^ {8}"(\w+)":/gm)].map((m) => m[1]!), Object.keys(CloudMachineSchema.shape));
  });

  it('change domains: bridge/tldrack/events.py CHANGE_DOMAINS', () => {
    assert.deepEqual(tuple(python('bridge/tldrack/events.py'), 'CHANGE_DOMAINS'), [...CHANGE_DOMAINS]);
  });

  it('ledger surface sets: plugins/laya/laya_bridge/ledger.py KEEP_TEXT and RACK_SURFACES', () => {
    const ledger = python('plugins/laya/laya_bridge/ledger.py');
    assert.deepEqual(tuple(ledger, 'KEEP_TEXT'), [...LAYA_LEDGER_KEEP_TEXT]);
    assert.deepEqual(tuple(ledger, 'RACK_SURFACES'), [...LAYA_LEDGER_RACK_SURFACES]);
  });

  it('landing surfaces: plugins/laya/laya_bridge/landing.py SURFACES', () => {
    assert.deepEqual(tuple(python('plugins/laya/laya_bridge/landing.py'), 'SURFACES'), [...LAYA_LANDING_SURFACES]);
  });

  it('surface names and the fine-tune prefix: plugins/laya/laya_bridge/paths.py', () => {
    const paths = python('plugins/laya/laya_bridge/paths.py');
    const surface = /^SURFACE_NAME\s*=\s*re\.compile\(r"([^"]+)"\)/m.exec(paths);
    assert.ok(surface, 'SURFACE_NAME is not a re.compile literal any more: update this pin');
    assert.equal(`^${surface[1]}$`, DECIDE_SURFACE_NAME.source);
    assert.equal(string(paths, 'FINE_TUNE_PREFIX'), LAYA_FINE_TUNE_PREFIX);
    assert.equal(string(paths, 'LEGACY_FINE_TUNE_PREFIX'), LAYA_LEGACY_FINE_TUNE_PREFIX);
  });

  it('the verifier card repository: plugins/laya/laya_bridge/card_files.py', () => {
    const card = python('plugins/laya/laya_bridge/card_files.py');
    assert.equal(string(card, 'DEFAULT_REPO'), DEFAULT_CARD_REPO);
    const shape = /^REPO_SHAPE\s*=\s*re\.compile\(r"([^"]+)"\)/m.exec(card);
    assert.ok(shape, 'REPO_SHAPE is not a re.compile literal any more: update this pin');
    assert.equal(`^${shape[1]}$`, GITHUB_REPO.source.replace('\\/', '/'));
  });

  it('Kev beside Laya: plugins/laya/laya_bridge/lab_files.py and kev_votes.py', () => {
    const lab = python('plugins/laya/laya_bridge/lab_files.py');
    const reader = tuple(lab, 'KEV_READER_STATES');
    assert.match(python('plugins/laya/laya_bridge/kev_votes.py'), /^STATES = \("unavailable", "off", \*lab_files\.KEV_READER_STATES\)$/m);
    assert.deepEqual(['unavailable', 'off', ...reader], [...KEV_LIVE_STATES]);
    assert.equal(integer(lab, 'KEV_WHY_MAX'), KEV_WHY_MAX);
    assert.equal(pattern(lab, 'FINALIST_NAME'), KEV_FINALIST_NAME.source.replace('\\/', '/'));
    assert.equal(pattern(lab, 'FINGERPRINT'), KEV_FINGERPRINT.source);
  });

  it('the votes beside Laya: plugins/laya/laya_bridge/lab_files.py, votes.py and review_log.py', () => {
    const lab = python('plugins/laya/laya_bridge/lab_files.py');
    const votes = python('plugins/laya/laya_bridge/votes.py');
    assert.deepEqual(tuple(lab, 'VOTERS'), [...laya.VOTERS]);
    assert.deepEqual(tuple(lab, 'VOTER_STATES'), [...laya.VOTER_STATES]);
    assert.deepEqual(tuple(lab, 'KEV_SAYS'), [...laya.KEV_SAYS]);
    assert.deepEqual(tuple(lab, 'OPUS_SAYS'), [...laya.OPUS_SAYS]);
    assert.equal(pattern(lab, 'CLAUDE_MODEL'), laya.CLAUDE_MODEL.source);
    assert.equal(pattern(lab, 'PROMPT_DIGEST'), laya.PROMPT_DIGEST.source);
    assert.deepEqual(tuple(votes, 'GROUPS'), [...laya.VOTE_GROUPS]);
    assert.equal(string(votes, 'OPUS_MODEL'), laya.OPUS_MODEL);
    assert.match(votes, new RegExp(`^OPUS_CUT = ${laya.OPUS_CUT}$`, 'm'));
    assert.deepEqual(tuple(python('plugins/laya/laya_bridge/review_log.py'), 'VIAS'), [...laya.REVIEW_VIAS]);
  });

  it('a scheduler\'s names: plugins/laya/laya_bridge/env_names.py and lab/laya_lab/lease.py', () => {
    const names = python('plugins/laya/laya_bridge/env_names.py');
    assert.equal(string(names, 'PREFIX'), ENV_PREFIX);
    assert.equal(string(names, 'LEGACY_PREFIX'), LEGACY_ENV_PREFIX);
    assert.equal(string(python('lab/laya_lab/lease.py'), 'LEASE_SCHEDULED_ENV'), LEASE_SCHEDULED_ENV);
  });

  it('shared memory: bridge/tldrack/shared_memory.py bounds, scopes, keys and refusals', () => {
    const store = python('bridge/tldrack/shared_memory.py');
    assert.equal(string(store, 'MEMORY_ROUTE'), memory.MEMORY_ROUTE);
    assert.deepEqual(tuple(store, 'MEMORY_SCOPES'), [...memory.MEMORY_SCOPES]);
    const bounds = {
      MEMORY_KEY_MAX: memory.MEMORY_KEY_MAX,
      MEMORY_VALUE_MAX_BYTES: memory.MEMORY_VALUE_MAX_BYTES,
      MEMORY_VALUE_MAX_DEPTH: memory.MEMORY_VALUE_MAX_DEPTH,
      MEMORY_BODY_MAX_BYTES: memory.MEMORY_BODY_MAX_BYTES,
      MEMORY_SCOPE_MAX_KEYS: memory.MEMORY_SCOPE_MAX_KEYS,
      MEMORY_SCOPE_MAX_BYTES: memory.MEMORY_SCOPE_MAX_BYTES,
      MEMORY_STORE_MAX_BYTES: memory.MEMORY_STORE_MAX_BYTES,
      MEMORY_LIST_DEFAULT: memory.MEMORY_LIST_DEFAULT,
      MEMORY_LIST_MAX: memory.MEMORY_LIST_MAX,
      MEMORY_REV_MAX: memory.MEMORY_REV_MAX,
    };
    for (const [name, value] of Object.entries(bounds)) assert.equal(integer(store, name), value, name);
    assert.equal(pattern(store, 'MEMORY_KEY_RE'), memory.MEMORY_KEY_RE.source.replaceAll('\\/', '/'));
    assert.equal(pattern(store, 'MEMORY_PREFIX_RE'), memory.MEMORY_PREFIX_RE.source.replaceAll('\\/', '/'));
    assert.deepEqual(numbers(store, 'MEMORY_REFUSALS'), { ...memory.MEMORY_REFUSALS });
  });

  it('review limits: bridge/tldrack/claude_cli.py models, time and price, and headless.py turns', () => {
    const cli = python('bridge/tldrack/claude_cli.py');
    assert.deepEqual(tuple(cli, 'MODEL_ALIASES'), [...reviews.REVIEW_MODELS]);
    assert.equal(integer(cli, 'CALL_TIMEOUT_SECONDS'), reviews.REVIEW_TIMEOUT_SECONDS);
    const price = /^MAX_TURN_BUDGET_USD\s*=\s*([\d.]+)$/m.exec(cli);
    assert.ok(price, 'MAX_TURN_BUDGET_USD is not a number literal any more: update this pin');
    assert.equal(Number(price[1]), reviews.REVIEW_LIST_USD_MAX);
    assert.ok(reviews.REVIEW_TURNS_MAX <= integer(python('bridge/tldrack/headless.py'), 'AGENT_MAX_TURNS'));
  });

  it('reviews: bridge/tldrack/review_wire.py routes, shared bounds, patterns and refusals', () => {
    const wire = python('bridge/tldrack/review_wire.py');
    for (const [name, value] of Object.entries(reviews).filter(([name]) => /^REVIEWS_[A-Z]*_?ROUTE$/.test(name))) assert.equal(string(wire, name), value, name);
    const bounds = {
      REVIEW_BODY_MAX_BYTES: reviews.REVIEW_BODY_MAX_BYTES,
      REVIEW_PACKET_MAX_BYTES: reviews.REVIEW_PACKET_MAX_BYTES,
      REVIEW_REPORT_MAX_BYTES: reviews.REVIEW_REPORT_MAX_BYTES,
      REVIEW_EXCERPT_MAX_BYTES: reviews.REVIEW_EXCERPT_MAX_BYTES,
      REVIEW_TASKS_MAX: reviews.REVIEW_TASKS_MAX,
      REVIEW_CONCERNS_MAX: reviews.REVIEW_CONCERNS_MAX,
      REVIEWS_PAGE_DEFAULT: reviews.REVIEWS_PAGE_DEFAULT,
      REVIEWS_PAGE_MAX: reviews.REVIEWS_PAGE_MAX,
    };
    for (const [name, value] of Object.entries(bounds)) assert.equal(integer(wire, name), value, name);
    assert.equal(pattern(wire, 'REVIEW_ID_RE'), reviews.REVIEW_ID_RE.source);
    assert.equal(pattern(wire, 'REVIEW_DIGEST_RE'), reviews.REVIEW_DIGEST_RE.source);
    assert.equal(pattern(wire, 'REVIEW_PULL_TURN_RE'), reviews.REVIEW_PULL_TURN_RE.source);
    assert.deepEqual(tuple(wire, 'TARGET_FIELDS'), Object.keys(reviews.review_target_schema.shape));
    assert.deepEqual(numbers(wire, 'REVIEW_REFUSALS'), { ...reviews.REVIEW_REFUSALS });
    // Every constant of the automatic reviews is pinned by its kind, so a new one fails here until its twin is written.
    for (const [name, value] of Object.entries(reviews).filter(([name]) => /^REVIEW_AUTO_[A-Z_]+$/.test(name))) {
      if (typeof value === 'number') assert.equal(integer(wire, name), value, name);
      else if (typeof value === 'string') assert.equal(string(wire, name), value, name);
      else if (value instanceof RegExp) assert.equal(pattern(wire, name), value.source.replaceAll('\\/', '/'), name);
      else assert.deepEqual(tuple(wire, name), [...(value as readonly string[])], name);
    }
    const view = reviews.review_auto_schema.shape;
    assert.deepEqual(fields(wire, 'AutoView'), Object.keys(view));
    assert.deepEqual(fields(wire, 'AutoNow'), Object.keys(view.now.unwrap().shape));
    assert.deepEqual(fields(wire, 'AutoDay'), Object.keys(reviews.review_auto_day_schema.shape));
    assert.deepEqual(fields(wire, 'AutoRow'), Object.keys(reviews.review_auto_row_schema.shape));
    const features = python('bridge/tldrack/features.py');
    for (const key of [reviews.REVIEW_AUTO_FEATURE, ...reviews.REVIEW_AUTO_NEEDS]) assert.match(features, new RegExp(`^[A-Z_]+ = "${key}"$`, 'm'), key);
    // Every reason a start can be refused with has its words.
    const said = /^UNAVAILABLE = \{([^}]*)\}/m.exec(python('bridge/tldrack/review_service.py'));
    assert.deepEqual([...said![1]!.matchAll(/"(\w+)": "/g)].map((m) => m[1]!), [...reviews.REVIEW_UNAVAILABLE_REASONS]);
  });

  it('review evidence: bridge/tldrack/review_evidence.py bounds, patterns, scopes, kinds and reasons', () => {
    const evidence = python('bridge/tldrack/review_evidence.py');
    const bounds = {
      REVIEW_EVIDENCE_MAX: reviews.REVIEW_EVIDENCE_MAX,
      REVIEW_OMISSIONS_MAX: reviews.REVIEW_OMISSIONS_MAX,
      REVIEW_CHOICES_MAX: reviews.REVIEW_CHOICES_MAX,
    };
    for (const [name, value] of Object.entries(bounds)) assert.equal(integer(evidence, name), value, name);
    assert.equal(pattern(evidence, 'REVIEW_EVIDENCE_ID_RE'), reviews.REVIEW_EVIDENCE_ID_RE.source);
    assert.deepEqual(tuple(evidence, 'REVIEW_SCOPES'), [...reviews.REVIEW_SCOPES]);
    assert.deepEqual(tuple(evidence, 'REVIEW_EVIDENCE_KINDS'), [...reviews.REVIEW_EVIDENCE_KINDS]);
    assert.deepEqual(tuple(evidence, 'REVIEW_OMISSION_REASONS'), reviews.review_omission_schema.shape.reason.options);
    assert.deepEqual(tuple(evidence, 'REVIEW_CHANGED_OVER'), [...reviews.REVIEW_CHANGED_OVER]);
    assert.deepEqual(tuple(evidence, 'REVIEW_CHANGED_FIELDS'), Object.keys(reviews.review_changed_files_schema.shape));
    for (const reason of tuple(evidence, 'REVIEW_NO_OFFER_REASONS')) assert.ok(reviews.review_offer_schema.safeParse({ state: 'none', reason }).success, reason);
  });

  it('findings: bridge/tldrack/findings.py routes, bounds, patterns, transitions and refusals', () => {
    const store = python('bridge/tldrack/findings.py');
    // Every constant the wire exports is pinned by its kind, so a new one fails here until its twin is written.
    const constants = Object.entries(findings).filter(([name]) => /^FINDINGS?_[A-Z_]+$/.test(name));
    const { FINDING_TRANSITIONS, FINDING_REFUSALS } = findings;
    for (const [name, value] of constants) {
      if (typeof value === 'number') assert.equal(integer(store, name), value, name);
      else if (typeof value === 'string') assert.equal(string(store, name), value, name);
      else if (value instanceof RegExp) assert.equal(pattern(store, name), value.source.replaceAll('\\/', '/'), name);
      else if (Array.isArray(value)) assert.deepEqual(tuple(store, name), [...value], name);
      else assert.ok(value === FINDING_TRANSITIONS || value === FINDING_REFUSALS, `${name} has no pin: add one`);
    }
    assert.deepEqual(numbers(store, 'FINDING_REFUSALS'), { ...FINDING_REFUSALS });
    const table = /^FINDING_TRANSITIONS\b[^{]*\{([^}]*)\}/m.exec(store);
    assert.ok(table, 'FINDING_TRANSITIONS is not a dict literal any more: update this pin');
    const transitions = [...table[1]!.matchAll(/"(\w+)":\s*\(\(([^)]*)\),\s*"(\w+)"\)/g)].map(([, decision, from, to]) => [
      decision!,
      { from: [...from!.matchAll(/"(\w+)"/g)].map((m) => m[1]!), to: to! },
    ]);
    assert.deepEqual(Object.fromEntries(transitions), FINDING_TRANSITIONS);
  });

  it('reviews of pull requests: bridge/tldrack/review_pulls.py bound, states and reasons', () => {
    const pulls = python('bridge/tldrack/review_pulls.py');
    assert.equal(integer(pulls, 'REVIEW_PULLS_MAX'), reviews.REVIEW_PULLS_MAX);
    assert.deepEqual(tuple(pulls, 'REVIEW_PULL_STATES'), [...reviews.REVIEW_PULL_STATES]);
    assert.deepEqual(tuple(pulls, 'REVIEW_PULL_UNREAD'), [...reviews.REVIEW_PULL_UNREAD]);
  });

  it('a review\'s answer and report: bridge/tldrack/reviewer.py bounds, names and fields', () => {
    const reviewer = python('bridge/tldrack/reviewer.py');
    const bounds = {
      REVIEW_TURNS_MAX: reviews.REVIEW_TURNS_MAX,
      REVIEW_STDOUT_MAX_BYTES: reviews.REVIEW_STDOUT_MAX_BYTES,
      REVIEW_STDERR_MAX_BYTES: reviews.REVIEW_STDERR_MAX_BYTES,
      REVIEW_ANSWER_MAX_BYTES: reviews.REVIEW_ANSWER_MAX_BYTES,
      REVIEW_CITED_MAX: reviews.REVIEW_CITED_MAX,
      REVIEW_TEXT_MAX_BYTES: reviews.REVIEW_TEXT_MAX_BYTES,
      REVIEW_LOCATION_MAX_BYTES: reviews.REVIEW_LOCATION_MAX_BYTES,
      REVIEW_CONCERN_MAX_BYTES: reviews.REVIEW_CONCERN_MAX_BYTES,
    };
    for (const [name, value] of Object.entries(bounds)) assert.equal(integer(reviewer, name), value, name);
    assert.deepEqual(tuple(reviewer, 'REVIEW_VERDICTS'), [...reviews.REVIEW_VERDICTS]);
    assert.deepEqual(tuple(reviewer, 'REVIEW_CONCERN_KINDS'), [...reviews.REVIEW_CONCERN_KINDS]);
    assert.equal(pattern(python('bridge/tldrack/claude_cli.py'), 'MODEL_ID_RE'), reviews.REVIEW_MODEL_ID_RE.source);
    const { coverage, concerns } = reviews.review_answer_schema.shape;
    assert.deepEqual(tuple(reviewer, '_COVERAGE_FIELDS'), Object.keys(coverage.element.shape));
    assert.deepEqual(tuple(reviewer, '_CONCERN_FIELDS'), Object.keys(concerns.element.shape));
    const proven = tuple(python('bridge/tldrack/sandboxed_call.py'), 'PROVEN_CLIENTS');
    assert.ok(proven.length > 0 && proven.every((version) => reviews.REVIEW_CLIENT_VERSION_RE.test(version)));
    assert.equal(pattern(python('bridge/tldrack/review_clients.py'), 'CLIENT_VERSION_RE'), reviews.REVIEW_CLIENT_VERSION_RE.source);
  });

  it('stored reviews: bridge/tldrack/review_store.py bounds, states and reasons', () => {
    const store = python('bridge/tldrack/review_store.py');
    const bounds = {
      REVIEW_STORE_MAX: reviews.REVIEW_STORE_MAX,
      REVIEW_STORE_MAX_BYTES: reviews.REVIEW_STORE_MAX_BYTES,
    };
    for (const [name, value] of Object.entries(bounds)) assert.equal(integer(store, name), value, name);
    assert.deepEqual(tuple(store, 'REVIEW_STATES'), [...reviews.REVIEW_STATES]);
    const reasons = /^REVIEW_INCOMPLETE_REASONS\b[^{]*\{([^}]*)\}/m.exec(store);
    assert.ok(reasons, 'REVIEW_INCOMPLETE_REASONS is not a dict literal any more: update this pin');
    assert.deepEqual(Object.fromEntries([...reasons[1]!.matchAll(/"(\w+)": "(\w+)"/g)].map((m) => [m[1]!, m[2]!])), { ...reviews.REVIEW_INCOMPLETE_REASONS });
    const [, unsaved] = reviews.review_save_schema.options;
    assert.deepEqual(tuple(store, 'REVIEW_UNSAVED_REASONS'), [...unsaved.shape.reason.options]);
  });

  it('a LEAD run\'s reviews: bridge/tldrack/lead/review_choice.py limits, models and fields, and lead/reviews.py reasons', () => {
    const choice = python('bridge/tldrack/lead/review_choice.py');
    assert.equal(integer(choice, 'LEAD_REVIEWS_MAX'), lead.LEAD_REVIEWS_MAX);
    assert.equal(integer(choice, 'LEAD_REVIEW_WAIT_SECONDS'), lead.LEAD_REVIEW_WAIT_SECONDS);
    assert.deepEqual(tuple(choice, 'LEAD_REVIEW_MODELS'), [...lead.lead_review_model_schema.options]);
    assert.deepEqual(tuple(choice, 'CHOICE_FIELDS'), Object.keys(lead.lead_review_choice_schema.shape));
    const own = tuple(python('bridge/tldrack/lead/reviews.py'), 'LEAD_REVIEW_SKIP_REASONS');
    assert.deepEqual([...reviews.REVIEW_UNAVAILABLE_REASONS, ...own], [...lead.LEAD_REVIEW_SKIP_REASONS]);
  });

  it('lessons: bridge/tldrack/lessons/wire.py bounds, patterns, words and fields', () => {
    const wire = python('bridge/tldrack/lessons/wire.py');
    // The ids a run gives itself and its steps are the bridge's own patterns, read from where it makes them.
    const runs = python('bridge/tldrack/lead/runs.py');
    const { LESSON_RUN_RE, LESSON_STEP_RE, ...own } = lessons;
    assert.equal(pattern(runs, 'RUN_ID_RE'), LESSON_RUN_RE.source);
    assert.equal(pattern(runs, 'STEP_ID_RE'), LESSON_STEP_RE.source);
    assert.deepEqual(tuple(runs, 'KINDS'), [...lead.LEAD_STEP_KINDS]);
    assert.deepEqual(tuple(runs, 'STATES'), [...lead.LEAD_STEP_STATES]);
    // Every other constant the wire exports is pinned by its kind, so a new one fails here until its twin is written.
    for (const [name, value] of Object.entries(own).filter(([name]) => /^LESSONS?_[A-Z_]+$/.test(name))) {
      if (typeof value === 'number') assert.equal(integer(wire, name), value, name);
      else if (typeof value === 'string') assert.equal(string(wire, name), value, name);
      else if (value instanceof RegExp) assert.equal(pattern(wire, name), value.source.replaceAll('\\/', '/'), name);
      else if (Array.isArray(value)) assert.deepEqual(tuple(wire, name), [...value], name);
      else if (name === 'LESSON_REFUSALS') assert.deepEqual(numbers(wire, name), value, name);
      else assert.deepEqual(table(wire, name), value, name);
    }
    // A run the reflector never sees fails for the reason `evidence.py` gives, or is no run to press on at all.
    const no_packet = tuple(python('bridge/tldrack/lessons/evidence.py'), 'NO_PACKET_REASONS');
    assert.deepEqual(no_packet.filter((reason) => !['no_run', 'not_ended', 'no_repository'].includes(reason)), [...lessons.LESSON_NO_PACKET_REASONS]);
    const shapes = {
      Step: lessons.lesson_step_schema,
      Evidence: lessons.lesson_evidence_schema,
      Omission: lessons.lesson_omission_schema,
      Known: lessons.lesson_known_schema,
      Packet: lessons.lesson_packet_schema,
      ProblemFacts: lessons.lesson_problem_facts_schema,
      ProblemPacket: lessons.lesson_problem_packet_schema,
      Tried: lessons.lesson_tried_schema,
      Scope: lessons.lesson_scope_schema,
      Lesson: lessons.lesson_draft_schema,
      NoLesson: lessons.lesson_answer_schema.shape.none.unwrap(),
      Answer: lessons.lesson_answer_schema,
      Words: lessons.lesson_words_schema,
      Reflection: lessons.lesson_reflection_schema,
      Run: lessons.lesson_run_schema,
      RunContext: lessons.lesson_run_schema.shape.context.unwrap(),
      Problem: lessons.lesson_problem_schema,
      OfProblems: lessons.lesson_record_schema.shape.again_problems.unwrap().unwrap(),
      WrongReport: lessons.lesson_record_schema.shape.wrong.unwrap(),
      NamedChange: lessons.lesson_record_schema.shape.applied.unwrap().unwrap(),
      CameBack: lessons.lesson_record_schema.shape.came_back.unwrap().unwrap(),
      Stored: lessons.lesson_record_schema,
      Cited: lessons.lesson_cited_schema,
      Source: lessons.lesson_source_schema,
      MatchedPath: lessons.lesson_match_schema.shape.paths.element,
      Matched: lessons.lesson_match_schema,
      AssignedLesson: lessons.lesson_assignment_schema.shape.lessons.element,
      Assignment: lessons.lesson_assignment_schema,
      Counts: lessons.lesson_counts_reply_schema,
      ReflectAction: lessons.lesson_reflect_schema,
      ReflectProblemAction: lessons.lesson_reflect_problem_schema,
      KeepAction: lessons.lesson_keep_schema,
      DecideAction: lessons.lesson_decide_schema,
      AppliedAction: lessons.lesson_applied_schema,
      Wrong: lessons.lesson_wrong_schema,
      PageRead: lessons.lesson_page_request_schema,
      RunsRead: lessons.lesson_runs_request_schema,
      DetailRead: lessons.lesson_detail_request_schema,
      PreviewRead: lessons.lesson_preview_request_schema,
      ProblemRead: lessons.lesson_problem_request_schema,
      ComparisonRead: lessons.lesson_comparison_request_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
    // The comparison's own shapes are where its protocol is.
    const compare = python('bridge/tldrack/lessons/compare.py');
    const compared = {
      Arm: lessons.lesson_compared_arm_schema,
      Target: lessons.lesson_comparison_target_schema,
      ByRuns: lessons.lesson_comparison_result_schema.shape.by_runs,
      Result: lessons.lesson_comparison_result_schema,
      Report: lessons.lesson_comparison_schema,
    };
    for (const [name, { shape }] of Object.entries(compared)) assert.deepEqual(fields(compare, name), Object.keys(shape), name);
  });

  it('fixes: bridge/tldrack/fixes/wire.py routes, bounds, patterns, words and tables', () => {
    const wire = python('bridge/tldrack/fixes/wire.py');
    // Every constant the wire exports is pinned by its kind, so a new one fails here until its twin is written.
    for (const [name, value] of Object.entries(fixes).filter(([name]) => /^FIX(?:ES)?_[A-Z_]+$/.test(name))) {
      if (typeof value === 'number') assert.equal(integer(wire, name), value, name);
      else if (typeof value === 'string') assert.equal(string(wire, name), value, name);
      else if (value instanceof RegExp) assert.equal(pattern(wire, name), value.source.replaceAll('\\/', '/'), name);
      else if (Array.isArray(value)) assert.deepEqual(tuple(wire, name), [...value], name);
      else if (name === 'FIX_REFUSALS') assert.deepEqual(numbers(wire, name), value, name);
      else assert.deepEqual(table(wire, name), value, name);
    }
  });

  it('project map: bridge/tldrack/project_map/wire.py bounds, patterns, words, tables and fields', () => {
    const wire = python('bridge/tldrack/project_map/wire.py');
    // The ids a run gives itself and its steps, and a plan its own, are the bridge's own patterns, read from where it makes them.
    const { MAP_RUN_RE, MAP_STEP_RE, ...own } = project_map;
    const runs = python('bridge/tldrack/lead/runs.py');
    assert.equal(pattern(runs, 'RUN_ID_RE'), MAP_RUN_RE.source);
    assert.equal(pattern(runs, 'STEP_ID_RE'), MAP_STEP_RE.source);
    assert.equal(pattern(python('bridge/tldrack/plan_doc.py'), 'PLAN_ID'), PLAN_ID.source);
    assert.equal(pattern(wire, '_PLAN_KEY_RE'), PLAN_KEY.source);
    assert.equal(pattern(python('bridge/tldrack/inbox.py'), 'KEY_RE'), project_map.MAP_DECISION_KEY_RE.source);
    assert.equal(project_map.MAP_REPOSITORY_RE.source, lessons.LESSON_REPOSITORY_RE.source);
    // Every other constant the wire exports is pinned by its kind, so a new one fails here until its twin is written.
    for (const [name, value] of Object.entries(own).filter(([name]) => /^MAP_[A-Z_]+$/.test(name))) {
      if (typeof value === 'number') assert.equal(integer(wire, name), value, name);
      else if (typeof value === 'string') assert.equal(string(wire, name), value, name);
      else if (value instanceof RegExp) assert.equal(pattern(wire, name), value.source.replaceAll('\\/', '/'), name);
      else if (Array.isArray(value)) assert.deepEqual(tuple(wire, name), [...value], name);
      else if (name === 'MAP_REFUSALS') assert.deepEqual(numbers(wire, name), value, name);
      else assert.deepEqual(table(wire, name), value, name);
    }
    const shapes = {
      ProjectRef: project_map.map_project_schema,
      Enrolled: project_map.map_enrolled_schema,
      Repository: project_map.map_repository_schema,
      Scope: project_map.map_scope_schema,
      SessionActor: project_map.map_session_actor_schema,
      Coverage: project_map.map_coverage_schema,
      Abandoned: project_map.map_abandoned_schema,
      SourceRef: project_map.map_source_schema,
      ReportProof: project_map.map_report_proof_schema,
      MergeProof: project_map.map_merge_proof_schema,
      ClaimProof: project_map.map_claim_proof_schema,
      CardNext: project_map.map_card_next_schema,
      Card: project_map.map_card_schema,
      Result: project_map.map_result_schema,
      Decision: project_map.map_decision_schema,
      Idea: project_map.map_idea_schema,
      Edge: project_map.map_edge_schema,
      Selection: project_map.map_selection_schema,
      ProjectsRequest: project_map.map_projects_request_schema,
      EnrolledRequest: project_map.map_enrolled_request_schema,
      EnrollRequest: project_map.map_enroll_request_schema,
      ConfigureRequest: project_map.map_configure_request_schema,
      ReconcileRequest: project_map.map_reconcile_request_schema,
      RunsRequest: project_map.map_runs_request_schema,
      SelectRequest: project_map.map_select_request_schema,
      TreeRequest: project_map.map_tree_request_schema,
      TreeBranch: project_map.map_tree_branch_schema,
      TreeReply: project_map.map_tree_reply_schema,
      SourceRequest: project_map.map_source_request_schema,
      HistoryRequest: project_map.map_history_request_schema,
      SearchRequest: project_map.map_search_request_schema,
      KeepRequest: project_map.map_keep_request_schema,
      DecideRequest: project_map.map_decide_request_schema,
      Absent: project_map.map_absent_schema,
      Area: project_map.map_area_schema,
      ProjectsReply: project_map.map_projects_reply_schema,
      EnrolledReply: project_map.map_enrolled_reply_schema,
      SettingsReply: project_map.map_settings_reply_schema,
      RunRecord: project_map.map_run_schema.shape.record.unwrap(),
      Run: project_map.map_run_schema,
      RunsReply: project_map.map_runs_reply_schema,
      SelectReply: project_map.map_select_reply_schema,
      Excerpt: project_map.map_source_reply_schema.shape.excerpt.unwrap(),
      SourceReply: project_map.map_source_reply_schema,
      HistoryReply: project_map.map_history_reply_schema,
      SearchReply: project_map.map_search_reply_schema,
      IdeaReply: project_map.map_idea_reply_schema,
      ErrorReply: project_map.map_error_reply_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
    // A locator's fields are a table, which `map_source_key` writes an id from.
    for (const { shape } of project_map.map_locator_schema.options) {
      const { kind, ...rest } = shape;
      assert.deepEqual(Object.keys(rest), [...project_map.MAP_LOCATOR_FIELDS[kind.value]], kind.value);
    }
    assert.deepEqual(project_map.map_locator_schema.options.map(({ shape }) => shape.kind.value), [...project_map.MAP_SOURCE_KINDS]);
    assert.deepEqual(project_map.map_actor_schema.options.map(({ shape }) => shape.kind.value), [...project_map.MAP_ACTOR_KINDS]);
    assert.deepEqual(project_map.map_proof_schema.options.map(({ shape }) => shape.kind.value), [...project_map.MAP_PROOF_KINDS]);
  });

  it('what is worth reading today: bridge/tldrack/project_map/digest_routes.py and digest.py bounds, words, ops and fields', () => {
    const wire = python('bridge/tldrack/project_map/digest_routes.py');
    const rules = python('bridge/tldrack/project_map/digest.py');
    assert.equal(integer(rules, 'MAP_DIGEST_DEFAULT'), map_digest.MAP_DIGEST_DEFAULT);
    assert.equal(integer(wire, 'MAP_DIGEST_MAX'), map_digest.MAP_DIGEST_MAX);
    assert.deepEqual(tuple(rules, 'MAP_WORTH_KINDS'), [...map_digest.MAP_WORTH_KINDS]);
    assert.deepEqual(table(wire, 'MAP_DIGEST_OPS'), map_digest.MAP_DIGEST_OPS);
    const shapes = {
      DigestRequest: map_digest.map_digest_request_schema,
      SeenRequest: map_digest.map_seen_request_schema,
      LimitRequest: map_digest.map_digest_limit_request_schema,
      WorthReason: map_digest.map_worth_schema,
      DigestEntry: map_digest.map_digest_entry_schema,
      DigestReply: map_digest.map_digest_reply_schema,
      SeenReply: map_digest.map_seen_reply_schema,
      LimitReply: map_digest.map_digest_limit_reply_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('the trial of a project: bridge/tldrack/project_map/trial_routes.py, trial.py and metrics.py bounds, words, ops and fields', () => {
    const wire = python('bridge/tldrack/project_map/trial_routes.py');
    assert.deepEqual(tuple(python('bridge/tldrack/project_map/trial.py'), 'VIEWS'), [...map_trial.MAP_TRIAL_VIEWS]);
    assert.deepEqual(tuple(python('bridge/tldrack/project_map/metrics.py'), 'RATINGS'), [...map_trial.MAP_TRIAL_RATINGS]);
    assert.deepEqual(tuple(wire, 'MAP_TRIAL_CHOICES'), [...map_trial.MAP_TRIAL_CHOICES]);
    assert.deepEqual(tuple(wire, 'MAP_TRIAL_LACKS'), [...map_trial.MAP_TRIAL_LACKS]);
    assert.deepEqual(tuple(wire, 'MAP_TRIAL_SINCE'), [...map_trial.MAP_TRIAL_SINCE]);
    assert.equal(integer(wire, 'MAP_TRIAL_SECONDS_MAX'), map_trial.MAP_TRIAL_SECONDS_MAX);
    assert.equal(integer(wire, 'MAP_TRIAL_OPENS_MAX'), map_trial.MAP_TRIAL_OPENS_MAX);
    assert.deepEqual(table(wire, 'MAP_TRIAL_OPS'), map_trial.MAP_TRIAL_OPS);
    const { shape: inventory } = map_trial.map_trial_inventory_schema;
    const shapes = {
      CompareReply: map_trial.map_compare_reply_schema,
      ViewTotals: map_trial.map_view_totals_schema,
      RatingTotals: map_trial.map_rating_totals_schema,
      ReplyTotals: map_trial.map_reply_totals_schema,
      ExposureTotals: map_trial.map_exposure_totals_schema,
      ArmTotals: map_trial.map_arm_totals_schema,
      Difference: map_trial.map_difference_schema,
      SummaryReply: map_trial.map_summary_reply_schema,
      SettingsRequest: map_trial.map_trial_settings_request_schema,
      CompareRequest: map_trial.map_trial_compare_request_schema,
      TrialRequest: map_trial.map_trial_request_schema,
      AllowRequest: map_trial.map_trial_allow_request_schema,
      ExposureRequest: map_trial.map_trial_exposure_request_schema,
      RatingRequest: map_trial.map_trial_rating_request_schema,
      SampleRequest: map_trial.map_trial_sample_request_schema,
      Rules: map_trial.map_trial_rules_schema,
      Found: inventory.found,
      Lack: inventory.missing.element,
      Workers: inventory.workers,
      Case: map_trial.map_trial_case_schema,
      Place: map_trial.map_trial_place_schema,
      Turn: inventory.reading.element,
      Inventory: map_trial.map_trial_inventory_schema,
      Since: map_trial.map_trial_batch_reply_schema.shape.later.element,
      Kept: map_trial.map_trial_kept_schema,
      TrialReply: map_trial.map_trial_reply_schema,
      BatchReply: map_trial.map_trial_batch_reply_schema,
      WithdrawnReply: map_trial.map_trial_withdrawn_reply_schema,
      AllowReply: map_trial.map_trial_allow_reply_schema,
      ExposureReply: map_trial.map_trial_exposure_reply_schema,
      RatingReply: map_trial.map_trial_rating_reply_schema,
      SampleReply: map_trial.map_trial_sample_reply_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('project changes through a fixed revision', () => {
    const wire = python('bridge/tldrack/project_map/catch_up_routes.py');
    assert.deepEqual(table(wire, 'MAP_CATCH_UP_OPS'), catch_up.MAP_CATCH_UP_OPS);
    assert.deepEqual(tuple(wire, 'MAP_CHANGE_KINDS'), [...catch_up.MAP_CHANGE_KINDS]);
    assert.deepEqual(tuple(python('bridge/tldrack/lead/runs.py'), 'STATES'), [...lead.LEAD_STEP_STATES]);
    assert.equal(pattern(wire, 'MAP_CHANGE_ID_RE'), catch_up.MAP_CHANGE_ID_RE.source);
    assert.equal(integer(python('bridge/tldrack/project_map/catch_up.py'), 'DIGEST_LIMIT'), catch_up.DIGEST_LIMIT);
    const shapes = {
      ChangesRequest: catch_up.map_changes_request_schema,
      Change: catch_up.map_change_schema,
      ChangesReply: catch_up.map_changes_reply_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('the features of a project: bridge/tldrack/project_map/feature_routes.py and features.py bounds, patterns, words, ops and fields', () => {
    const wire = python('bridge/tldrack/project_map/feature_routes.py');
    const rules = python('bridge/tldrack/project_map/features.py');
    for (const name of ['MAP_FEATURES_MAX', 'MAP_FEATURE_GLOBS_MAX', 'MAP_FEATURE_OVERRIDES_MAX', 'MAP_DRAFT_MAX'] as const) {
      assert.equal(integer(rules, name), map_features[name], name);
    }
    assert.equal(integer(wire, 'MAP_FEATURE_PATTERNS_MAX'), map_features.MAP_FEATURE_PATTERNS_MAX);
    assert.equal(integer(python('bridge/tldrack/path_globs.py'), 'ALTERNATIVES_MAX'), map_features.MAP_GLOB_ALTERNATIVES_MAX);
    assert.equal(pattern(wire, 'MAP_FEATURE_ID_RE'), map_features.MAP_FEATURE_ID_RE.source);
    assert.equal(pattern(wire, 'MAP_NEW_FEATURE_RE'), map_features.MAP_NEW_FEATURE_RE.source);
    assert.deepEqual(tuple(wire, 'MAP_FEATURE_CHANGES'), [...map_features.MAP_FEATURE_CHANGES]);
    assert.deepEqual(table(wire, 'MAP_FEATURE_OPS'), map_features.MAP_FEATURE_OPS);
    assert.deepEqual(fields(rules, 'Proposed'), Object.keys(map_features.map_proposed_feature_schema.shape));
    assert.deepEqual(fields(rules, 'Override'), Object.keys(map_features.map_feature_override_schema.shape));
    assert.deepEqual(fields(rules, 'Tally'), Object.keys(map_features.map_feature_tally_schema.shape));
    const { shape: previewed } = map_features.map_previewed_feature_schema;
    const shapes = {
      FeaturesRequest: map_features.map_features_request_schema,
      PreviewRequest: map_features.map_preview_features_request_schema,
      CommitRequest: map_features.map_commit_features_request_schema,
      Accepted: map_features.map_accepted_feature_schema,
      Feature: map_features.map_feature_schema,
      FeaturesReply: map_features.map_features_reply_schema,
      Before: previewed.before.unwrap(),
      Previewed: map_features.map_previewed_feature_schema,
      AffectedRecord: map_features.map_affected_schema,
      Unassigned: map_features.map_preview_features_reply_schema.shape.unassigned,
      PreviewReply: map_features.map_preview_features_reply_schema,
      CommitReply: map_features.map_commit_features_reply_schema,
      Current: map_features.map_features_current_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('the operator links an idea to goals and existing findings', () => {
    const routes = python('bridge/tldrack/project_map/idea_routes.py');
    const rules = python('bridge/tldrack/project_map/ideas.py');
    assert.deepEqual(table(routes, 'MAP_IDEA_LINK_OPS'), idea_links.MAP_IDEA_LINK_OPS);
    const requests = { LinksRequest: idea_links.map_idea_links_request_schema, LinkRequest: idea_links.map_link_idea_schema, AttachRequest: idea_links.map_attach_finding_schema, RemoveRequest: idea_links.map_remove_idea_link_schema };
    const replies = { LinkedFinding: idea_links.map_linked_finding_schema, FindingLink: idea_links.map_finding_link_schema, Question: idea_links.map_goal_question_schema, IdeaLinks: idea_links.map_idea_links_schema, LinkReceipt: idea_links.map_link_receipt_schema };
    for (const [name, { shape }] of Object.entries(requests)) assert.deepEqual(fields(routes, name), Object.keys(shape), name);
    for (const [name, { shape }] of Object.entries(replies)) assert.deepEqual(fields(rules, name), Object.keys(shape), name);
  });

  it('the goals of a project: bridge/tldrack/project_map/goal_routes.py and goals.py bounds, patterns, words, ops and fields', () => {
    const wire = python('bridge/tldrack/project_map/goal_routes.py');
    const rules = python('bridge/tldrack/project_map/goals.py');
    assert.equal(integer(rules, 'MAP_GOALS_MAX'), map_goals.MAP_GOALS_MAX);
    for (const name of ['MAP_GOAL_CASES_MAX', 'MAP_GOAL_EXCLUSIONS_MAX', 'MAP_GOAL_LINKS_MAX', 'MAP_GOAL_PARTS_MAX'] as const) assert.equal(integer(wire, name), map_goals[name], name);
    for (const name of ['MAP_GOAL_ID_RE', 'MAP_CASE_ID_RE', 'MAP_NEW_CASE_RE'] as const) assert.equal(pattern(wire, name), map_goals[name].source, name);
    assert.deepEqual(tuple(rules, 'MAP_GOALS_OPEN'), [...map_goals.MAP_GOALS_OPEN]);
    for (const name of ['MAP_GOAL_STATES', 'MAP_GOALS_REASONED', 'MAP_GOAL_ACTS'] as const) assert.deepEqual(tuple(wire, name), [...map_goals[name]], name);
    assert.deepEqual(table(wire, 'MAP_GOAL_OPS'), map_goals.MAP_GOAL_OPS);
    const in_rules = {
      Case: map_goals.map_goal_case_schema,
      Exclusion: map_goals.map_goal_exclusion_schema,
      PlanLink: map_goals.map_goal_plan_schema,
      Says: map_goals.map_goal_says_schema,
      Part: map_goals.map_goal_part_schema,
      Goal: map_goals.map_goal_schema,
      Conflict: map_goals.map_goal_conflict_schema,
    };
    for (const [name, { shape }] of Object.entries(in_rules)) assert.deepEqual(fields(rules, name), Object.keys(shape), name);
    const shapes = {
      GoalsRequest: map_goals.map_goals_request_schema,
      HistoryRequest: map_goals.map_goal_history_request_schema,
      CreateRequest: map_goals.map_create_goal_request_schema,
      ReviseRequest: map_goals.map_revise_goal_request_schema,
      SplitRequest: map_goals.map_split_goal_request_schema,
      OrderRequest: map_goals.map_order_goals_request_schema,
      UndoRequest: map_goals.map_undo_goals_request_schema,
      Order: map_goals.map_goal_order_schema,
      Change: map_goals.map_goal_change_schema,
      GoalsReply: map_goals.map_goals_reply_schema,
      HistoryReply: map_goals.map_goal_history_reply_schema,
      Receipt: map_goals.map_goal_receipt_schema,
      Current: map_goals.map_goals_current_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('what shows the cases of a goal: bridge/tldrack/project_map/case_routes.py and coverage.py bounds, words, ops and fields', () => {
    const wire = python('bridge/tldrack/project_map/case_routes.py');
    const rules = python('bridge/tldrack/project_map/coverage.py');
    assert.equal(integer(rules, 'MAP_CASE_READ_MAX'), map_cases.MAP_CASE_READ_MAX);
    assert.equal(integer(wire, 'MAP_CASE_NEAR_MAX'), map_cases.MAP_CASE_NEAR_MAX);
    assert.equal(pattern(wire, 'MAP_REVIEWED_RE'), map_cases.MAP_REVIEWED_RE.source);
    for (const name of ['MAP_CASE_KINDS', 'MAP_CASE_STATES', 'MAP_CASE_VERDICTS', 'MAP_CASE_GROUPS', 'MAP_CASE_STALE', 'MAP_CASE_NEAR'] as const) assert.deepEqual(tuple(rules, name), [...map_cases[name]], name);
    assert.deepEqual(table(wire, 'MAP_CASE_OPS'), map_cases.MAP_CASE_OPS);
    const in_rules = { CaseWords: map_cases.map_case_words_schema, Reading: map_cases.map_case_reading_schema, CaseRow: map_cases.map_case_row_schema };
    for (const [name, { shape }] of Object.entries(in_rules)) assert.deepEqual(fields(rules, name), Object.keys(shape), name);
    const shapes = {
      CasesRequest: map_cases.map_cases_request_schema,
      EvidenceRequest: map_cases.map_case_evidence_request_schema,
      ReadRequest: map_cases.map_read_case_request_schema,
      CaseArea: map_cases.map_case_area_schema,
      GoalRow: map_cases.map_case_goal_schema,
      CaseEvidence: map_cases.map_case_evidence_schema,
      CasesReply: map_cases.map_cases_reply_schema,
      EvidenceReply: map_cases.map_case_evidence_reply_schema,
      Receipt: map_cases.map_case_receipt_schema,
      Current: map_cases.map_cases_current_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('operator link inspection and correction agree with the bridge', () => {
    const rules = python('bridge/tldrack/project_map/hints.py');
    const wire = python('bridge/tldrack/project_map/hint_routes.py');
    assert.deepEqual(table(wire, 'MAP_LINK_OPS'), map_links.MAP_LINK_OPS);
    assert.equal(pattern(wire, 'MAP_LINK_RE'), map_links.MAP_LINK_RE.source);
    assert.equal(integer(rules, 'MAP_LINK_TERMS_MAX'), map_links.MAP_LINK_TERMS_MAX);
    for (const name of ['MAP_LINK_ACTIONS', 'MAP_LINK_STATES'] as const) assert.deepEqual(tuple(rules, name), map_links[name]);
    assert.deepEqual(fields(rules, 'Link'), Object.keys(map_links.map_link_schema.shape));
    assert.deepEqual(fields(rules, 'Correction'), Object.keys(map_links.map_correction_schema.shape));
    assert.deepEqual(fields(wire, 'LinksRequest'), Object.keys(map_links.map_links_request_schema.shape));
    assert.deepEqual(fields(wire, 'LinksReply'), Object.keys(map_links.map_links_reply_schema.shape));
    assert.deepEqual(fields(wire, 'Receipt'), Object.keys(map_links.map_correction_reply_schema.shape));
  });

  it('a path on the worker map has the same bounds, op and fields', () => {
    const rules = python('bridge/tldrack/project_map/near.py');
    const wire = python('bridge/tldrack/project_map/near_routes.py');
    for (const name of ['MAP_NEAR_TEXT_BYTES', 'MAP_NEAR_WHY_BYTES', 'MAP_NEAR_MAX_BYTES'] as const) {
      assert.equal(integer(rules, name), map_near[name]);
    }
    assert.deepEqual(table(rules, 'MAP_NEAR_LIMITS'), map_near.MAP_NEAR_LIMITS);
    assert.deepEqual(table(wire, 'MAP_NEAR_OPS'), map_near.MAP_NEAR_OPS);
    assert.deepEqual(fields(wire, 'NearRequest'), Object.keys(map_near.map_near_request_schema.shape));
    assert.deepEqual(fields(wire, 'NearReply'), Object.keys(map_near.map_near_reply_schema.shape));
    assert.deepEqual(fields(rules, 'NearRow'), Object.keys(map_near.map_near_row_schema.shape));
  });

  it('an erase names a text, its places and what it does not reach in the same words', () => {
    const rules = python('bridge/tldrack/project_map/erase.py');
    const wire = python('bridge/tldrack/project_map/erase_routes.py');
    assert.deepEqual(table(wire, 'MAP_ERASE_OPS'), map_erase.MAP_ERASE_OPS);
    assert.equal(string(python('bridge/tldrack/project_map/erased.py'), 'MAP_ERASED_SHORT'), map_erase.MAP_ERASED_SHORT);
    for (const name of ['MAP_ERASE_PLACES_MAX', 'MAP_ERASE_THINGS_MAX'] as const) assert.equal(integer(rules, name), map_erase[name], name);
    assert.deepEqual(tuple(rules, 'MAP_ERASE_LEFT'), [...map_erase.MAP_ERASE_LEFT]);
    for (const name of ['MAP_ERASE_FIELDS', 'MAP_ERASE_FILE'] as const) assert.deepEqual(tuple(wire, name), [...map_erase[name]], name);
    for (const name of ['MAP_ERASE_REF_RE', 'MAP_ERASE_PART_RE'] as const) assert.equal(pattern(wire, name), map_erase[name].source, name);
    assert.deepEqual(fields(rules, 'Place'), Object.keys(map_erase.map_erase_place_schema.shape));
    assert.deepEqual(fields(rules, 'Thing'), Object.keys(map_erase.map_erase_thing_schema.shape));
    assert.deepEqual(fields(rules, 'Left'), Object.keys(map_erase.map_erase_left_schema.shape));
    const shapes = {
      PreviewRequest: map_erase.map_preview_erase_request_schema,
      EraseRequest: map_erase.map_erase_text_request_schema,
      PreviewReply: map_erase.map_preview_erase_reply_schema,
      Receipt: map_erase.map_erase_receipt_schema,
      StaleErase: map_erase.map_erase_current_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('the older texts agree on the op, the limits and the fields', () => {
    const wire = python('bridge/tldrack/project_map/older.py');
    assert.deepEqual(table(wire, 'MAP_OLDER_OPS'), map_older.MAP_OLDER_OPS);
    for (const name of ['MAP_OLDER_REFS_MAX', 'MAP_OLDER_TEXTS_MAX'] as const) assert.equal(integer(wire, name), map_older[name], name);
    assert.deepEqual(fields(wire, 'Request'), Object.keys(map_older.map_older_request_schema.shape));
    assert.deepEqual(fields(wire, 'OlderText'), Object.keys(map_older.map_older_text_schema.shape));
    assert.deepEqual(fields(wire, 'Reply'), Object.keys(map_older.map_older_reply_schema.shape));
  });

  it('the worker text lookup agrees on its op and fields', () => {
    const wire = python('bridge/tldrack/project_map/recall.py');
    assert.deepEqual(table(wire, 'MAP_RECALL_OPS'), map_near.MAP_RECALL_OPS);
    assert.deepEqual(fields(wire, 'Request'), Object.keys(map_near.map_recall_request_schema.shape));
    assert.deepEqual(fields(wire, 'Reply'), Object.keys(map_near.map_recall_reply_schema.shape));
  });

  it('the worker review agrees on its op, fields and limits', () => {
    const wire = python('bridge/tldrack/project_map/review.py');
    assert.deepEqual(table(wire, 'MAP_REVIEW_OPS'), map_near.MAP_REVIEW_OPS);
    assert.deepEqual(table(wire, 'LIMITS'), map_near.MAP_REVIEW_LIMITS);
    assert.deepEqual(fields(wire, 'Request'), Object.keys(map_near.map_review_request_schema.shape));
    assert.deepEqual(fields(wire, 'Reply'), Object.keys(map_near.map_review_reply_schema.shape));
    assert.deepEqual(fields(wire, 'Row'), Object.keys(map_near.map_review_row_schema.shape));
  });

  it('the next question of a project: bridge/tldrack/project_map/questions.py words, question_routes.py op and fields', () => {
    const rules = python('bridge/tldrack/project_map/questions.py');
    for (const name of ['MAP_GOAL_CHECKS', 'MAP_QUESTION_KINDS', 'MAP_CHECK_KINDS', 'MAP_LEADS_TO', 'MAP_NEWER_BY', 'MAP_LEFT_OUT'] as const) {
      assert.deepEqual(tuple(rules, name), [...map_questions[name]], name);
    }
    assert.deepEqual(fields(rules, 'Citation'), Object.keys(map_questions.map_question_citation_schema.shape));
    assert.deepEqual(fields(rules, 'CaseRead'), Object.keys(map_questions.map_case_read_schema.shape));
    assert.deepEqual(fields(rules, 'CameResult'), Object.keys(map_questions.map_came_result_schema.shape));
    assert.deepEqual(fields(rules, 'CameBack'), Object.keys(map_questions.map_came_back_schema.shape));
    assert.deepEqual(fields(rules, 'GoalCheck'), Object.keys(map_questions.map_goal_check_schema.shape));
    assert.deepEqual(fields(rules, 'Comparison'), Object.keys(map_questions.map_question_comparison_schema.shape));
    assert.equal(integer(rules, 'MAP_QUESTIONS_MAX'), map_questions.MAP_QUESTIONS_MAX);
    for (const name of ['MAP_NEWER_MAX', 'MAP_CAME_BACK_MAX', 'MAP_CASE_READS_MAX'] as const) assert.equal(integer(rules, name), map_questions[name], name);
    assert.deepEqual(table(rules, 'MAP_QUESTION_ORDER'), map_questions.MAP_QUESTION_ORDER);
    const wire = python('bridge/tldrack/project_map/question_routes.py');
    assert.deepEqual(table(wire, 'MAP_QUESTION_OPS'), map_questions.MAP_QUESTION_OPS);
    assert.deepEqual(tuple(wire, 'MAP_AHEAD_BY'), [...map_questions.MAP_AHEAD_BY]);
    const shapes = {
      QuestionsRequest: map_questions.map_questions_request_schema,
      AtStake: map_questions.map_at_stake_schema,
      WhyNow: map_questions.map_why_now_schema,
      Check: map_questions.map_question_check_schema,
      Outcome: map_questions.map_question_outcome_schema,
      Order: map_questions.map_question_order_schema,
      NewerResult: map_questions.map_newer_result_schema,
      Newer: map_questions.map_newer_schema,
      Question: map_questions.map_question_schema,
      LeftOut: map_questions.map_left_out_schema,
      Answered: map_questions.map_answered_schema,
      Revisits: map_questions.map_revisits_schema,
      QuestionsReply: map_questions.map_questions_reply_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('a closed branch that is worth another look: bridge/tldrack/project_map/revisit_routes.py and revisit.py bounds, words, ops and fields', () => {
    const wire = python('bridge/tldrack/project_map/revisit_routes.py');
    const rules = python('bridge/tldrack/project_map/revisit.py');
    assert.equal(integer(rules, 'MAP_REVISIT_PARTS_MAX'), map_revisit.MAP_REVISIT_PARTS_MAX);
    assert.equal(integer(wire, 'MAP_REVISITS_MAX'), map_revisit.MAP_REVISITS_MAX);
    for (const name of ['MAP_REVISIT_RELEVANCE', 'MAP_REVISIT_FRESH', 'MAP_REVISIT_COST', 'MAP_REVISIT_CHECKS', 'MAP_REVISIT_PATHS', 'MAP_REVISIT_TURNS'] as const) {
      assert.deepEqual(tuple(rules, name), [...map_revisit[name]], name);
    }
    assert.deepEqual(tuple(wire, 'MAP_REVISIT_MISSING'), [...map_revisit.MAP_REVISIT_MISSING]);
    assert.deepEqual(table(rules, 'MAP_REVISIT_STATES'), map_revisit.MAP_REVISIT_STATES);
    assert.deepEqual(table(wire, 'MAP_REVISIT_OPS'), map_revisit.MAP_REVISIT_OPS);
    const in_rules = {
      RevisitBranch: map_revisit.map_revisit_branch_schema,
      OtherBranch: map_revisit.map_other_branch_schema,
      RevisitGoal: map_revisit.map_revisit_goal_schema,
      Path: map_revisit.map_revisit_path_schema,
      RevisitFact: map_revisit.map_revisit_fact_schema,
      MissingCase: map_revisit.map_missing_case_schema,
      RevisitCheck: map_revisit.map_revisit_check_schema,
      RevisitOrder: map_revisit.map_revisit_order_schema,
      More: map_revisit.map_revisit_more_schema,
      Notice: map_revisit.map_revisit_notice_schema,
    };
    for (const [name, { shape }] of Object.entries(in_rules)) assert.deepEqual(fields(rules, name), Object.keys(shape), name);
    const shapes = {
      RevisitsRequest: map_revisit.map_revisits_request_schema,
      DismissRequest: map_revisit.map_dismiss_revisit_request_schema,
      RevisitsReply: map_revisit.map_revisits_reply_schema,
      Receipt: map_revisit.map_revisit_receipt_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('an approved check offered to PLAYBOOKS', () => {
    const wire = python('bridge/tldrack/project_map/playbook_handoff.py');
    assert.equal(pattern(wire, 'MAP_HANDOFF_RE'), handoff.MAP_HANDOFF_RE.source);
    assert.deepEqual(table(wire, 'MAP_PLAYBOOK_OPS'), handoff.MAP_PLAYBOOK_OPS);
    const shapes = {
      ChoicesRequest: handoff.choices_request,
      PrepareRequest: handoff.prepare_request,
      DeliveryRequest: handoff.delivery_request,
      Choice: handoff.book_choice,
      ChoicesReply: handoff.choices_reply,
      Prepared: handoff.prepared,
      Receipt: handoff.receipt,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('a follow-up as a text to hand on: bridge/tldrack/project_map/proposal_routes.py and proposals.py bounds, words, ops and fields', () => {
    const wire = python('bridge/tldrack/project_map/proposal_routes.py');
    const rules = python('bridge/tldrack/project_map/proposals.py');
    assert.equal(integer(wire, 'MAP_PROPOSALS_MAX'), map_proposals.MAP_PROPOSALS_MAX);
    for (const name of ['MAP_TARGETS_MAX', 'MAP_PROPOSAL_EVIDENCE_MAX', 'MAP_PROPOSAL_TEXT_MAX'] as const) assert.equal(integer(rules, name), map_proposals[name], name);
    for (const name of ['MAP_PROPOSAL_ACTS', 'MAP_PROPOSAL_SIDES', 'MAP_PART_BLOCKED', 'MAP_TEXT_BLOCKED', 'MAP_PROPOSAL_BROKEN'] as const) {
      assert.deepEqual(tuple(rules, name), [...map_proposals[name]], name);
    }
    assert.equal(pattern(rules, 'MAP_PROPOSAL_ID_RE'), map_proposals.MAP_PROPOSAL_ID_RE.source);
    assert.deepEqual(table(wire, 'MAP_PROPOSAL_OPS'), map_proposals.MAP_PROPOSAL_OPS);
    const in_rules = {
      QuestionRef: map_proposals.map_question_ref_schema,
      TargetRef: map_proposals.map_target_ref_schema,
      TargetOption: map_proposals.map_target_option_schema,
      Target: map_proposals.map_target_schema,
      Part: map_proposals.map_proposal_part_schema,
      ProposalCase: map_proposals.map_proposal_case_schema,
      ProposalGoal: map_proposals.map_proposal_goal_schema,
      Evidence: map_proposals.map_proposal_evidence_schema,
      Asked: map_proposals.map_also_asked_schema,
      Other: map_proposals.map_other_proposal_schema,
      KeptEvidence: map_proposals.map_kept_evidence_schema,
      KeptTarget: map_proposals.map_kept_target_schema,
      Says: map_proposals.map_proposal_says_schema,
      Proposal: map_proposals.map_proposal_schema,
    };
    for (const [name, { shape }] of Object.entries(in_rules)) assert.deepEqual(fields(rules, name), Object.keys(shape), name);
    const shapes = {
      PreviewRequest: map_proposals.map_preview_followup_request_schema,
      ApproveRequest: map_proposals.map_approve_text_request_schema,
      DeclineRequest: map_proposals.map_decline_text_request_schema,
      ProposalsRequest: map_proposals.map_proposals_request_schema,
      Parts: map_proposals.map_proposal_parts_schema,
      TextState: map_proposals.map_text_state_schema,
      PreviewReply: map_proposals.map_preview_followup_reply_schema,
      ProposalsReply: map_proposals.map_proposals_reply_schema,
      Receipt: map_proposals.map_proposal_receipt_schema,
      Current: map_proposals.map_proposals_current_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('one approved text on its way to a plan step: bridge/tldrack/project_map/handoff.py ops and fields', () => {
    const wire = python('bridge/tldrack/project_map/handoff.py');
    assert.deepEqual(table(wire, 'MAP_HANDOFF_OPS'), map_handoff.MAP_HANDOFF_OPS);
    const shapes = {
      ShowRequest: map_handoff.map_show_note_request_schema,
      TakeRequest: map_handoff.map_take_note_request_schema,
      NoteStep: map_handoff.map_note_step_schema,
      ShowReply: map_handoff.map_show_note_reply_schema,
      TakeReply: map_handoff.map_take_note_reply_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('what came of an approved text: bridge/tldrack/project_map/followup.py and followup_routes.py words, sizes, ops and fields', () => {
    const wire = python('bridge/tldrack/project_map/followup_routes.py');
    const model = python('bridge/tldrack/project_map/followup.py');
    assert.deepEqual(table(wire, 'MAP_FOLLOWUP_OPS'), map_followup.MAP_FOLLOWUP_OPS);
    assert.equal(pattern(wire, 'MAP_QUESTION_ID_RE'), map_followup.MAP_QUESTION_ID_RE.source);
    for (const name of ['MAP_TRAIL_STANDINGS', 'MAP_BOOK_STATES', 'MAP_TRAIL_ROLES', 'MAP_TRAIL_STATES', 'MAP_TRAIL_LEFT'] as const)
      assert.deepEqual(tuple(model, name), [...map_followup[name]], name);
    for (const name of ['MAP_FOLLOWED_MAX', 'MAP_TRAIL_WORK_MAX', 'MAP_TRAIL_BOOKS_MAX', 'MAP_TRAIL_RUNS_MAX', 'MAP_TRAIL_RESULTS_MAX', 'MAP_TRAIL_LEFT_MAX'] as const)
      assert.equal(integer(model, name), map_followup[name], name);
    const asked = { FollowupRequest: map_followup.map_followup_request_schema, FollowupReply: map_followup.map_followup_reply_schema };
    for (const [name, { shape }] of Object.entries(asked)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
    const shapes = {
      TrailName: map_followup.map_trail_name_schema,
      TrailGoal: map_followup.map_trail_goal_schema,
      AskedRecord: map_followup.map_asked_record_schema,
      Before: map_followup.map_before_schema,
      LinkToSay: map_followup.map_link_to_say_schema,
      Work: map_followup.map_work_schema,
      BookRun: map_followup.map_book_run_schema,
      Book: map_followup.map_book_schema,
      CameBy: map_followup.map_came_schema.shape.by.unwrap(),
      Came: map_followup.map_came_schema,
      Answer: map_followup.map_trail_answer_schema,
      CaseThen: map_followup.map_case_then_schema,
      Left: map_followup.map_left_schema,
      NextAsk: map_followup.map_next_ask_schema,
      NextCheck: map_followup.map_next_check_schema,
      Trail: map_followup.map_trail_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(model, name), Object.keys(shape), name);
    assert.deepEqual(['question', 'proposal', 'version', ...fields(model, 'Followed').filter((name) => !['question', 'proposal', 'version'].includes(name))], Object.keys(map_followup.map_followed_schema.shape));
  });

  it('where the operator left a project: bridge/tldrack/project_map/return_routes.py words, ops and fields', () => {
    const wire = python('bridge/tldrack/project_map/return_routes.py');
    assert.deepEqual(tuple(wire, 'MAP_RETURN_POINTS'), [...map_return.MAP_RETURN_POINTS]);
    assert.deepEqual(tuple(wire, 'MAP_RETURN_CHANGES'), [...map_return.MAP_RETURN_CHANGES]);
    assert.deepEqual(table(wire, 'MAP_RETURN_OPS'), map_return.MAP_RETURN_OPS);
    const shapes = {
      ReturnRequest: map_return.map_return_request_schema,
      RememberRequest: map_return.map_remember_request_schema,
      AcknowledgeRequest: map_return.map_acknowledge_request_schema,
      ChangeRequest: map_return.map_change_return_request_schema,
      Focus: map_return.map_focus_schema,
      FocusState: map_return.map_focus_state_schema,
      Reviewed: map_return.map_reviewed_schema,
      ReviewedState: map_return.map_reviewed_state_schema,
      ReturnReply: map_return.map_return_reply_schema,
      MovedReply: map_return.map_moved_reply_schema,
      Current: map_return.map_return_current_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('feature timeline fields and caller match the bridge', () => {
    const wire = python('bridge/tldrack/project_map/timeline.py');
    assert.deepEqual(table(wire, 'MAP_TIMELINE_OPS'), map_timeline.MAP_TIMELINE_OPS);
    assert.equal(pattern(wire, 'MAP_FILE_ID_RE'), map_timeline.MAP_FILE_ID_RE.source);
    const shapes = {
      TimelineRequest: map_timeline.map_timeline_request_schema,
      DatedFile: map_timeline.map_dated_file_schema,
      Moment: map_timeline.map_moment_schema,
      TimelineReply: map_timeline.map_timeline_reply_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('how wide and how deep the work went: bridge/tldrack/project_map/direction.py and direction_routes.py words, bounds, patterns, ops and fields', () => {
    const rules = python('bridge/tldrack/project_map/direction.py');
    const wire = python('bridge/tldrack/project_map/direction_routes.py');
    for (const name of ['MAP_ENTRY_KINDS', 'MAP_BREADTH_KINDS', 'MAP_DEPTH_KINDS', 'MAP_DIRECTION_EXCEPTIONS', 'MAP_WINDOWS', 'MAP_WORK', 'MAP_PLACED_BY', 'MAP_UNPLACED', 'MAP_TOUCHES', 'MAP_EVIDENCE_KINDS'] as const) {
      assert.deepEqual(tuple(rules, name), [...map_direction[name]], name);
    }
    assert.deepEqual(tuple(wire, 'MAP_EVIDENCE_STANDINGS'), [...map_direction.MAP_EVIDENCE_STANDINGS]);
    for (const name of ['MAP_DIRECTION_DAYS_DEFAULT', 'MAP_DIRECTION_DAYS_MAX', 'MAP_ENTRY_RECORDS_MAX', 'MAP_ENTRY_PATHS_MAX', 'MAP_ENTRY_QUESTIONS_MAX'] as const) {
      assert.equal(integer(wire, name), map_direction[name], name);
    }
    for (const name of ['MAP_ENTRY_ID_RE', 'MAP_EVIDENCE_ID_RE', 'MAP_LOCATOR_NAME_RE'] as const) assert.equal(pattern(wire, name), map_direction[name].source, name);
    assert.deepEqual(table(wire, 'MAP_DIRECTION_OPS'), map_direction.MAP_DIRECTION_OPS);
    const { shape: direction } = map_direction.map_direction_reply_schema;
    const { shape: entry } = map_direction.map_entry_schema;
    const shapes = {
      DirectionRequest: map_direction.map_direction_request_schema,
      FeatureHistoryRequest: map_direction.map_feature_history_request_schema,
      BothWindows: direction.windows,
      Window: direction.windows.shape.current,
      UnprovenOnly: map_direction.map_unproven_only_schema,
      Breadth: map_direction.map_breadth_schema,
      Counts: map_direction.map_direction_counts_schema,
      Totals: direction.totals,
      Cell: map_direction.map_cell_schema,
      Cells: map_direction.map_cells_schema,
      BranchCell: map_direction.map_branch_cell_schema,
      BranchCells: map_direction.map_branch_cells_schema,
      DirectionFeature: map_direction.map_direction_feature_schema,
      Member: entry.features.element,
      Asked: entry.questions.element,
      Cited: map_direction.map_cited_schema,
      DirectionEntry: map_direction.map_entry_schema,
      NamedQuestion: map_direction.map_named_question_schema,
      Exceptions: map_direction.map_exceptions_schema,
      Group: map_direction.map_group_schema,
      GroupFeature: map_direction.map_group_schema.shape.features.element,
      OldFeature: map_direction.map_named_feature_schema,
      Moved: map_direction.map_moved_schema,
      Remapping: map_direction.map_remapping_schema,
      EvidenceArea: map_direction.map_evidence_area_schema,
      DirectionReply: map_direction.map_direction_reply_schema,
      FeatureHistoryReply: map_direction.map_feature_history_reply_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name).sort(), Object.keys(shape).sort(), name);
  });

  it('what a result was tried against: bridge/tldrack/project_map/tried_wire.py bounds, words and fields', () => {
    const wire = python('bridge/tldrack/project_map/tried_wire.py');
    assert.deepEqual(table(wire, 'MAP_TRIED_OPS'), map_tried.MAP_TRIED_OPS);
    assert.deepEqual(tuple(wire, 'MAP_TRIED_KINDS'), [...map_tried.MAP_TRIED_KINDS]);
    assert.deepEqual(tuple(wire, 'MAP_TRIED_STANDINGS'), [...map_tried.MAP_TRIED_STANDINGS]);
    assert.equal(integer(wire, 'MAP_TRIED_MAX'), map_tried.MAP_TRIED_MAX);
    assert.equal(integer(wire, 'MAP_TRIED_CITED_MAX'), map_tried.MAP_TRIED_CITED_MAX);
    assert.equal(integer(wire, 'MAP_TRIED_EXCERPT_MAX'), map_tried.MAP_TRIED_EXCERPT_MAX);
    for (const { shape } of map_tried.map_tried_row_schema.options) assert.deepEqual(fields(wire, 'TriedRow'), Object.keys(shape), shape.kind.value);
    const shapes = {
      TriedRequest: map_tried.map_tried_request_schema,
      TriedCitation: map_tried.map_tried_citation_schema,
      TriedArea: map_tried.map_tried_area_schema,
      TriedReply: map_tried.map_tried_reply_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('map cards: bridge/tldrack/project_map/cards.py bounds, words and fields', () => {
    const wire = python('bridge/tldrack/project_map/cards.py');
    assert.equal(string(wire, 'MAP_CARD_ROUTE'), map_cards.MAP_CARD_ROUTE);
    assert.equal(integer(wire, 'MAP_CARD_EVIDENCE_MAX'), map_cards.MAP_CARD_EVIDENCE_MAX);
    assert.equal(integer(wire, 'MAP_TURN_MESSAGES_MAX'), map_cards.MAP_TURN_MESSAGES_MAX);
    for (const name of ['MAP_CARD_ENDS', 'MAP_CARD_WAITS', 'MAP_CARD_DOUBTS', 'MAP_TURN_ROLES'] as const) assert.deepEqual(tuple(wire, name), [...map_cards[name]], name);
    assert.deepEqual(numbers(wire, 'MAP_CARD_REFUSALS'), map_cards.MAP_CARD_REFUSALS);
    const shapes = {
      CardWrite: map_cards.map_card_write_schema,
      CardReceipt: map_cards.map_card_receipt_schema,
      CardError: map_cards.map_card_error_schema,
      CardRequest: map_cards.map_card_request_schema,
      CardReply: map_cards.map_card_reply_schema,
      CardEnding: map_cards.map_card_ending_schema,
      CardRow: map_cards.map_card_row_schema,
      SessionRequest: map_cards.map_card_session_request_schema,
      SessionReply: map_cards.map_card_session_reply_schema,
      WordsRequest: map_cards.map_turn_words_request_schema,
      TurnMessage: map_cards.map_turn_message_schema,
      WordsReply: map_cards.map_turn_words_reply_schema,
      CardsRequest: map_cards.map_cards_request_schema,
      CardsReply: map_cards.map_cards_reply_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
  });

  it('playbooks: bridge/tldrack/playbooks/wire.py bounds, patterns, words, tables and fields', () => {
    const wire = python('bridge/tldrack/playbooks/wire.py');
    // Every constant the wire exports is pinned by its kind, so a new one fails here until its twin is written.
    for (const [name, value] of Object.entries(playbooks).filter(([name]) => /^PLAYBOOKS?_[A-Z_]+$/.test(name))) {
      if (typeof value === 'number') assert.equal(integer(wire, name), value, name);
      else if (typeof value === 'string') assert.equal(string(wire, name), value, name);
      else if (value instanceof RegExp) assert.equal(pattern(wire, name), value.source.replaceAll('\\/', '/'), name);
      else if (Array.isArray(value)) assert.deepEqual(tuple(wire, name), [...value], name);
      else if (name === 'PLAYBOOK_REFUSALS') assert.deepEqual(numbers(wire, name), value, name);
      else assert.deepEqual(table(wire, name), value, name);
    }
    // A step's id is a LEAD step's shape, and DESCRIBE IT takes what NEW PLAN takes.
    assert.equal(playbooks.PLAYBOOK_STEP_RE.source, lessons.LESSON_STEP_RE.source);
    assert.equal(playbooks.PLAYBOOK_ABOUT_MAX, PLAN_ASK_ABOUT_MAX);
    const { shape: run } = playbooks.playbook_run_schema;
    const { shape: row } = playbooks.playbook_run_row_schema;
    const shapes = {
      Position: playbooks.playbook_position_schema,
      YouStep: playbooks.playbook_you_step_schema,
      AgentStep: playbooks.playbook_agent_step_schema,
      Body: playbooks.playbook_body_schema,
      StepChange: playbooks.playbook_step_change_schema,
      Changes: playbooks.playbook_changes_schema,
      Version: playbooks.playbook_version_schema,
      Playbook: playbooks.playbook_schema,
      SubStep: playbooks.playbook_sub_step_schema,
      Caveat: playbooks.playbook_caveat_schema,
      StepSession: run.steps.element.shape.session.unwrap(),
      Delivery: playbooks.playbook_run_step_schema.shape.delivery.unwrap(),
      RunStep: playbooks.playbook_run_step_schema,
      RoundStep: playbooks.playbook_round_step_schema,
      Round: playbooks.playbook_round_schema,
      RunLoop: playbooks.playbook_run_loop_schema,
      Learned: playbooks.playbook_learned_schema,
      Run: playbooks.playbook_run_schema,
      RunRowStep: row.steps.element,
      RunRowCaveat: row.caveats.element,
      RunRow: playbooks.playbook_run_row_schema,
      SessionRow: playbooks.playbook_session_schema,
      GroupRun: playbooks.playbook_group_schema.shape.run.unwrap(),
      PlaybookGroup: playbooks.playbook_group_schema,
      LastRun: playbooks.playbook_row_schema.shape.last_run.unwrap(),
      PlaybookRow: playbooks.playbook_row_schema,
      DraftAuthor: playbooks.playbook_draft_schema.shape.by,
      Draft: playbooks.playbook_draft_schema,
      DraftRow: playbooks.playbook_draft_row_schema,
      Before: playbooks.playbook_brief_reply_schema.shape.before.element,
      CameTo: playbooks.playbook_brief_loop_schema.shape.before.element,
      Tried: playbooks.playbook_brief_loop_schema.shape.tried.element,
      BriefLoop: playbooks.playbook_brief_loop_schema,
      LoopNow: playbooks.playbook_finish_reply_schema.shape.loop.unwrap(),
      Brief: playbooks.playbook_brief_reply_schema,
      SaveAction: playbooks.playbook_save_schema,
      ArchiveAction: playbooks.playbook_archive_schema,
      UndoAction: playbooks.playbook_undo_schema,
      StepNote: playbooks.playbook_start_schema.shape.notes.unwrap().element,
      RunAction: playbooks.playbook_start_schema,
      DoneAction: playbooks.playbook_done_schema,
      StepAction: playbooks.playbook_step_action_schema,
      OpenRunAction: playbooks.playbook_run_action_schema,
      KeptItem: playbooks.playbook_keep_schema.shape.items.element,
      KeepAction: playbooks.playbook_keep_schema,
      AcceptAction: playbooks.playbook_accept_schema,
      Added: playbooks.playbook_run_schema.shape.added.unwrap().element,
      JoinAction: playbooks.playbook_join_schema,
      DiscardAction: playbooks.playbook_discard_schema,
      DescribeAction: playbooks.playbook_describe_schema,
      BriefVerb: playbooks.playbook_brief_schema,
      SubVerb: playbooks.playbook_sub_schema,
      CaveatVerb: playbooks.playbook_note_caveat_schema,
      LineVerb: playbooks.playbook_ask_schema,
      Propose: playbooks.playbook_propose_schema,
      ListRead: playbooks.playbook_list_request_schema,
      DetailRead: playbooks.playbook_detail_request_schema,
      VersionRead: playbooks.playbook_version_request_schema,
      RunRead: playbooks.playbook_run_request_schema,
      RunsRead: playbooks.playbook_runs_request_schema,
      DraftRead: playbooks.playbook_draft_request_schema,
      SkillsRead: playbooks.playbook_skills_request_schema,
    };
    for (const [name, { shape }] of Object.entries(shapes)) assert.deepEqual(fields(wire, name), Object.keys(shape), name);
    assert.deepEqual(Object.keys(playbooks.playbook_finish_schema.shape), fields(wire, 'FinishVerb'));
    // `from` is a word of Python, so this shape is written as a call.
    const again = /^Again = TypedDict\("Again", \{([^}]*)\}\)$/m.exec(wire);
    assert.ok(again, 'Again is not a TypedDict call any more: update this pin');
    assert.deepEqual([...again[1]!.matchAll(/"(\w+)": /g)].map((m) => m[1]), Object.keys(playbooks.playbook_again_schema.shape));
  });
});

describe('session-tells.ts and the bridge that sends it', () => {
  const source = python('bridge/tldrack/session_tell.py');

  it('share their route, their words and their bounds', () => {
    assert.equal(string(source, 'SESSION_TELLS_ROUTE'), tells.SESSION_TELLS_ROUTE);
    for (const name of ['TELL_STATES', 'TELL_LIMITS'] as const) assert.deepEqual(tuple(source, name), [...tells[name]], name);
    for (const name of ['TELL_TEXT_MAX', 'TELL_TARGET_MAX', 'TELL_BODY_MAX_BYTES', 'TELLS_SHOWN_MAX', 'TELL_TEXT_SHOWN_MAX'] as const) {
      assert.equal(integer(source, name), tells[name], name);
    }
    for (const name of ['TELL_ID_RE', 'TELL_PRESS_RE'] as const) assert.equal(pattern(source, name), tells[name].source, name);
    assert.deepEqual(numbers(source, 'TELL_REFUSALS'), tells.TELL_REFUSALS);
  });
});

describe('settings.ts and the bridge that sends it', () => {
  const catalogue = python('bridge/tldrack/settings_catalogue.py');
  const requests = python('bridge/tldrack/settings_requests.py');

  it('share their words', () => {
    for (const name of ['SETTING_KINDS', 'SETTING_SCOPES', 'SETTING_MARKS', 'SETTING_TABS', 'BROWSER_TABS'] as const) {
      assert.deepEqual(tuple(catalogue, name), [...settings[name]], name);
    }
    for (const name of ['REQUEST_STATES', 'LINE_OUTCOMES'] as const) assert.deepEqual(tuple(requests, name), [...settings[name]], name);
    assert.deepEqual(numbers(requests, 'SETTING_REFUSALS'), settings.SETTING_REFUSALS);
    assert.equal(string(catalogue, 'BROWSER_PREFIX'), settings.BROWSER_PREFIX);
    assert.equal(pattern(catalogue, 'SETTING_KEY_RE'), settings.SETTING_KEY_RE.source);
    assert.equal(pattern(catalogue, 'CLIENT_RE'), settings.CLIENT_RE.source);
  });

  it('share their bounds and their routes', () => {
    for (const name of ['SETTING_TEXT_MAX', 'SETTING_TITLE_MAX', 'SETTING_VALUE_MAX', 'SETTING_CHOICES_MAX', 'REPORT_SETTINGS_MAX', 'DEVICE_MAX'] as const) {
      assert.equal(integer(catalogue, name), settings[name], name);
    }
    for (const name of ['REQUEST_LINES_MAX', 'REQUEST_REASON_MAX', 'REQUEST_SECONDS', 'PAGE_SECONDS', 'NOTE_MAX'] as const) {
      assert.equal(integer(requests, name), settings[name], name);
    }
    for (const name of [
      'SETTINGS_ROUTE',
      'SETTINGS_REQUESTS_ROUTE',
      'SETTINGS_REQUEST_ROUTE',
      'SETTINGS_WITHDRAW_ROUTE',
      'SETTINGS_DECIDE_ROUTE',
      'SETTINGS_BROWSER_ROUTE',
    ] as const) {
      assert.equal(string(requests, name), settings[name], name);
    }
  });
});
