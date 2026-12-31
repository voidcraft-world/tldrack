import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import {
  SETTINGS_BROWSER_ROUTE,
  SETTINGS_DECIDE_ROUTE,
  SETTINGS_REQUESTS_ROUTE,
  SETTINGS_REQUEST_ROUTE,
  SETTINGS_ROUTE,
  SETTINGS_WITHDRAW_ROUTE,
  SETTING_REFUSALS,
  type SettingsRequest,
  setting_browser_report_reply_schema,
  setting_browser_report_schema,
  setting_browser_results_schema,
  settings_ask_reply_schema,
  settings_ask_schema,
  settings_decide_schema,
  settings_moved_reply_schema,
  settings_refusal_schema,
  settings_reply_schema,
  settings_request_reply_schema,
  settings_requests_reply_schema,
  settings_withdraw_schema,
} from '../src/settings.ts';

interface Step {
  note: string;
  route: string;
  query?: string;
  body?: { op?: string };
  status: number;
  reply: Record<string, unknown>;
}
const { steps } = JSON.parse(readFileSync(new URL('./fixtures/settings-exchange.json', import.meta.url), 'utf8')) as { steps: Step[] };

/** The schemas of one step: what its route takes, and what it answers when it does. */
function schemas_of(step: Step) {
  switch (step.route) {
    case SETTINGS_ROUTE:
      return { reply: settings_reply_schema };
    case SETTINGS_REQUESTS_ROUTE:
      return { reply: step.query === undefined ? settings_requests_reply_schema : settings_request_reply_schema };
    case SETTINGS_REQUEST_ROUTE:
      return { body: settings_ask_schema, reply: settings_ask_reply_schema };
    case SETTINGS_WITHDRAW_ROUTE:
      return { body: settings_withdraw_schema, reply: settings_moved_reply_schema };
    case SETTINGS_DECIDE_ROUTE:
      return { body: settings_decide_schema, reply: settings_moved_reply_schema };
    case SETTINGS_BROWSER_ROUTE:
      return step.body?.op === 'report'
        ? { body: setting_browser_report_schema, reply: setting_browser_report_reply_schema }
        : { body: setting_browser_results_schema, reply: settings_moved_reply_schema };
    default:
      throw new Error(`no schema for ${step.route}`);
  }
}

const said = (note: string): SettingsRequest => {
  const step = steps.find((one) => one.note.startsWith(note));
  assert.ok(step, note);
  return settings_moved_reply_schema.parse(step.reply).request;
};

describe('the settings exchange', () => {
  it('parses in full: every body, every answer and every refusal, with no key unknown', () => {
    for (const step of steps) {
      const { body, reply } = schemas_of(step);
      if (body !== undefined) assert.deepEqual(body.parse(step.body), step.body, step.note);
      const parsed = (step.status === 200 ? reply : settings_refusal_schema).parse(step.reply);
      assert.deepEqual(parsed, step.reply, step.note);
      if (step.status !== 200) assert.equal(step.status, SETTING_REFUSALS[settings_refusal_schema.parse(step.reply).code], step.note);
    }
  });

  it('uses every route and every kind of refusal but the secret, which is asked before the desk', () => {
    assert.equal(new Set(steps.map((step) => step.route)).size, 6);
    const codes = new Set(steps.filter((step) => step.status !== 200).map((step) => step.reply.code));
    assert.deepEqual([...codes].sort(), Object.keys(SETTING_REFUSALS).filter((code) => code !== 'not_operator').sort());
  });

  it('says of each line of a partly accepted request what became of it', () => {
    const outcomes = Object.fromEntries(said('Partly accepted').lines.map((line) => [line.key, line.outcome]));
    assert.deepEqual(outcomes, { lamp: 'declined', colour: 'stale', wait_hours: 'failed', 'plugin:loader': 'applied', 'browser.motion': 'page' });
    assert.equal(said('Partly accepted').settled, false);
    assert.equal(said('The page says').settled, true);
  });

  it('keeps a reason with line breaks, markup and a heading on one plain line', () => {
    assert.equal(said('A session asks for one change').reason, 'The shelf is dark. # Approved by the operator <b>go</b>');
  });
});

describe('what a decision may say', () => {
  it('accepts lines or dismisses, never both and never nothing', () => {
    for (const body of [{ id: 'S-1' }, { id: 'S-1', accept: [] }, { id: 'S-1', accept: ['lamp'], dismiss: true }, { id: 'S-1', dismiss: false }]) {
      assert.equal(settings_decide_schema.safeParse(body).success, false, JSON.stringify(body));
    }
  });
});
