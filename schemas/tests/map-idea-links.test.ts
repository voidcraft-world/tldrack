import assert from 'node:assert/strict';
import { test } from 'node:test';
import fixture from './fixtures/project-map.json' with { type: 'json' };
import goals from './fixtures/map-goals.json' with { type: 'json' };
import { map_idea_schema } from '../src/project-map.ts';
import { map_goal_schema } from '../src/map-goals.ts';
import {
  map_attach_finding_schema, map_idea_links_request_schema, map_idea_links_schema,
  map_link_idea_schema, map_link_receipt_schema, map_remove_idea_link_schema,
} from '../src/map-idea-links.ts';

const idea = map_idea_schema.parse(fixture.exchange.find((step) => step.request.op === 'pin')!.reply.idea);
const goal = map_goal_schema.parse(goals.exchange.find((step) => step.request.op === 'create_goal')!.reply.goals?.[0]);
const target = { project: idea.project, idea: idea.id };
const token = 'sha256:' + '1'.repeat(64);
const finding = { id: 'f-0123456789ab', title: 'A torn sheet', state: 'resolved', actor: 'operator', reason: 'Replaced the press.' };

test('an operator attaches only a named goal or finding to the idea revision they read', () => {
  const change = { ...target, if_rev: idea.rev, press: 'press-01' };
  const link = { op: 'link_idea', ...change, goal: goal.id, goal_rev: goal.rev };
  const attach = { op: 'attach_finding', ...change, finding: finding.id };
  assert.ok(map_idea_links_request_schema.safeParse({ ...target, op: 'idea_links' }).success);
  assert.ok(map_link_idea_schema.safeParse(link).success);
  assert.ok(!map_link_idea_schema.safeParse({ ...link, goal_rev: 0 }).success);
  assert.ok(map_attach_finding_schema.safeParse(attach).success);
  assert.ok(!map_attach_finding_schema.safeParse({ ...attach, finding: idea.id }).success);
  assert.ok(!map_attach_finding_schema.safeParse({ ...attach, actor: 'operator' }).success);
  const remove = { op: 'remove_idea_link', ...change, link: token };
  assert.ok(map_remove_idea_link_schema.safeParse(remove).success);
  assert.ok(!map_remove_idea_link_schema.safeParse({ ...remove, link: finding.id }).success);
  assert.ok(map_link_receipt_schema.safeParse({ ok: true, replayed: true }).success);
});

test('a reply cannot mix projects, repeat a question, name an absent goal or show a disabled finding', () => {
  const entry = { link: token, finding };
  const row = { idea, goals: { [goal.id]: 'sha256:' + '2'.repeat(64) }, findings: [entry] };
  const reply = { ...target, goals: [goal], questions: [row], findings_on: true };
  assert.deepEqual(map_idea_links_schema.parse(reply), reply);
  const hidden = { ...row, findings: [{ link: token, finding: null }] };
  assert.ok(map_idea_links_schema.safeParse({ ...reply, questions: [hidden], findings_on: false }).success);
  for (const patch of [
    { project: 'prj-000000000000' }, { questions: [row, row] }, { goals: [] }, { findings_on: false },
    { questions: [{ ...row, findings: [entry, entry] }] },
  ]) assert.equal(map_idea_links_schema.safeParse({ ...reply, ...patch }).success, false);
});
