import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import {
  SCRIPT_RUN_CALL_OUTCOMES,
  SCRIPT_RUN_GROUPS,
  SCRIPT_RUN_OUTCOMES,
  SCRIPT_RUN_SOURCE_MAX_BYTES,
  SCRIPT_RUN_TARGET_MAX,
  SCRIPT_RUN_TARGET_NAMES_MAX,
  SCRIPT_RUN_TARGET_RE,
  SCRIPT_RUN_TRACE_EVENTS_MAX,
  SCRIPT_RUN_VERBS,
  SCRIPT_RUNS_RECENT_MAX,
  script_run_event_schema,
  script_run_refusal_schema,
  script_run_source_reply_schema,
  script_run_trace_post_schema,
  script_run_trace_reply_schema,
  script_runs_reply_schema,
} from '../src/script-runs.ts';

/**
 * The script runner's wire, read from the fixture the bridge's own replies are held to
 * (bridge/tests/test_script_trace.py reads the same file), and its words and bounds pinned to the Python that writes
 * them (bridge/tldrack/rack_script/run_trace.py, script_runs.py).
 */

const fixture = JSON.parse(readFileSync(new URL('./fixtures/script-run-trace.json', import.meta.url), 'utf8'));
const ROOT = new URL('../../', import.meta.url);
const python = (path: string) => readFileSync(new URL(path, ROOT), 'utf8');
const run_trace = python('bridge/tldrack/rack_script/run_trace.py');
const script_runs = python('bridge/tldrack/rack_script/script_runs.py');
const CANARY = 'canary-0c4f-never-on-this-wire';

/** `NAME = ("a", "b")` → ['a', 'b']. */
function tuple(source: string, name: string): string[] {
  const match = new RegExp(`^${name}(?::[^=\\n]+)?\\s*=\\s*\\(([^)]*)\\)`, 'm').exec(source);
  assert.ok(match, `${name} is not a tuple literal any more: update this pin`);
  return [...match[1]!.matchAll(/"([^"]*)"/g)].map((m) => m[1]!);
}

/** `NAME = 64 * 1024` → 65536. */
function integer(source: string, name: string): number {
  const match = new RegExp(`^${name}\\s*=\\s*([\\d_]+(?:\\s*\\*\\s*[\\d_]+)*)\\s*$`, 'm').exec(source);
  assert.ok(match, `${name} is not a product of integer literals any more: update this pin`);
  return match[1]!.split('*').reduce((product, factor) => product * Number(factor.trim().replaceAll('_', '')), 1);
}

describe('the script runner wire', () => {
  it('reads the recent runs: one running, one timed out inside a call, one from an older CLI', () => {
    const reply = script_runs_reply_schema.parse(fixture.list);
    const [running, timed_out, older] = reply.runs;
    assert.equal(running!.outcome, null);
    assert.equal(running!.trace!.current!.verb, 'wait_any');
    assert.equal(timed_out!.trace!.died_in!.verb, 'sessions');
    assert.equal(older!.trace, null);
    assert.equal(older!.script_sha256, null);
  });

  it('reads a trace, an ended trace and a refused one, each in start order', () => {
    for (const key of ['trace', 'trace_ended', 'trace_refused']) script_run_trace_reply_schema.parse(fixture[key]);
    const shuffled = structuredClone(fixture.trace);
    shuffled.events.reverse();
    assert.equal(script_run_trace_reply_schema.safeParse(shuffled).success, false);
  });

  it('reads the source and every refusal', () => {
    script_run_source_reply_schema.parse(fixture.source);
    for (const refusal of fixture.refusals) script_run_refusal_schema.parse(refusal);
  });

  it('reads the runner post the bridge takes', () => {
    script_run_trace_post_schema.parse(fixture.post);
  });

  it('holds an event to names, sizes and times: a value has nowhere to go', () => {
    const event = fixture.trace.events[2];
    const planted = [
      { ...event, value: CANARY },
      { ...event, target: { ...event.target, text: CANARY } },
      { ...event, target: { ...event.target, key: `${CANARY} as words` } },
      { ...event, target: { ...event.target, key: 'k'.repeat(SCRIPT_RUN_TARGET_MAX + 1) } },
      { ...event, target: { sessions: Array(SCRIPT_RUN_TARGET_NAMES_MAX + 1).fill('rs-dev-a') } },
      { ...event, verb: 'spawn' },
      { ...event, group: 'session', verb: 'set' },
      { ...event, outcome: 'fine' },
    ];
    for (const bad of planted) assert.equal(script_run_event_schema.safeParse(bad).success, false, JSON.stringify(bad));
  });

  it('accepts a full recent list and refuses one extra run', () => {
    const runs = Array(SCRIPT_RUNS_RECENT_MAX).fill(fixture.list.runs[0]);
    script_runs_reply_schema.parse({ ...fixture.list, runs });
    runs.push(fixture.list.runs[1]);
    assert.equal(script_runs_reply_schema.safeParse({ ...fixture.list, runs }).success, false);
  });

  it('caps a trace at its event limit', () => {
    const many = structuredClone(fixture.trace);
    many.events = Array.from({ length: SCRIPT_RUN_TRACE_EVENTS_MAX + 1 }, (_, i) => ({ ...fixture.trace.events[0], seq: i + 1 }));
    assert.equal(script_run_trace_reply_schema.safeParse(many).success, false);
    many.events.pop();
    script_run_trace_reply_schema.parse(many);
  });
});

describe('the Python twins', () => {
  it('words: run_trace.py GROUPS, CALL_OUTCOMES and VERBS; script_runs.py OUTCOMES and LOST', () => {
    assert.deepEqual(tuple(run_trace, 'GROUPS'), [...SCRIPT_RUN_GROUPS]);
    assert.deepEqual(tuple(run_trace, 'CALL_OUTCOMES'), [...SCRIPT_RUN_CALL_OUTCOMES]);
    for (const group of SCRIPT_RUN_GROUPS) {
      const match = new RegExp(`^\\s+"${group}": \\(([^)]*)\\),`, 'm').exec(run_trace);
      assert.ok(match, `run_trace.py VERBS has no ${group} line: update this pin`);
      assert.deepEqual([...match[1]!.matchAll(/"([^"]*)"/g)].map((m) => m[1]!), [...SCRIPT_RUN_VERBS[group]]);
    }
    const lost = /^LOST = "([a-z]+)"/m.exec(script_runs);
    assert.ok(lost, 'LOST is not a string literal any more: update this pin');
    assert.deepEqual(['ok', 'error', 'timeout', 'killed', lost[1]], [...SCRIPT_RUN_OUTCOMES]);
  });

  it('bounds: the trace caps, the source cap and the ring', () => {
    assert.equal(integer(run_trace, 'TRACE_EVENTS_MAX'), SCRIPT_RUN_TRACE_EVENTS_MAX);
    assert.equal(integer(run_trace, 'TARGET_MAX'), SCRIPT_RUN_TARGET_MAX);
    assert.equal(integer(run_trace, 'TARGET_NAMES_MAX'), SCRIPT_RUN_TARGET_NAMES_MAX);
    assert.equal(integer(script_runs, 'SOURCE_MAX_BYTES'), SCRIPT_RUN_SOURCE_MAX_BYTES);
    assert.equal(integer(script_runs, 'RECENT_MAX'), SCRIPT_RUNS_RECENT_MAX);
  });

  it('a name: run_trace.py TOKEN takes what SCRIPT_RUN_TARGET_RE takes', () => {
    const token = /^TOKEN = re\.compile\(r"\[A-Za-z0-9\]\[([^\]]+)\]/m.exec(run_trace);
    assert.ok(token, 'TOKEN is not the pinned literal any more: update this pin');
    assert.equal(SCRIPT_RUN_TARGET_RE.source, `^[A-Za-z0-9][${token[1]}]*$`);
  });
});
