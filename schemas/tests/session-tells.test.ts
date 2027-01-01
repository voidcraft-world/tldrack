import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import {
  TELL_REFUSALS,
  TELL_STATES,
  TELL_TEXT_MAX,
  TELL_TEXT_SHOWN_MAX,
  TELLS_SHOWN_MAX,
  session_tells_reply_schema,
  tell_list_reply_schema,
  tell_receipt_reply_schema,
  tell_refusal_schema,
  tell_request_schema,
  tell_sent_reply_schema,
} from '../src/session-tells.ts';

interface Step {
  note: string;
  pane: string | null;
  post?: { op: string };
  get?: true;
  status: number;
  reply: Record<string, unknown>;
}
/** The bridge answers each of these over HTTP with just this reply: bridge/tests/test_session_tell_routes.py. */
const exchange = JSON.parse(readFileSync(new URL('./fixtures/session-tells-exchange.json', import.meta.url), 'utf8')) as {
  steps: Step[];
  invalid: unknown[];
};
const replies = { send: tell_sent_reply_schema, list: tell_list_reply_schema, receipt: tell_receipt_reply_schema };

/** The schema that a step's request and status select. */
function reply_schema(step: Step) {
  if (step.status !== 200) return tell_refusal_schema;
  return step.post === undefined ? session_tells_reply_schema : replies[step.post.op as keyof typeof replies];
}

describe('the exchange that the bridge replays', () => {
  for (const step of exchange.steps) {
    it(step.note, () => {
      if (step.post !== undefined) assert.deepEqual(tell_request_schema.parse(step.post), step.post);
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply, 'the schema knows every key');
      if (step.status !== 200) assert.equal(TELL_REFUSALS[tell_refusal_schema.parse(step.reply).code], step.status);
    });
  }

  it('shows every state a message can be in', () => {
    const logs = exchange.steps.filter((step) => step.get && step.status === 200).map((step) => session_tells_reply_schema.parse(step.reply));
    assert.deepEqual(new Set(logs.flatMap((log) => log.tells.map((tell) => tell.state))), new Set(TELL_STATES));
  });
});

describe('a request', () => {
  for (const body of exchange.invalid) {
    it(`refuses ${JSON.stringify(body)}`, () => assert.equal(tell_request_schema.safeParse(body).success, false));
  }

  it('counts a text in code points, as the bridge does', () => {
    const send = (text: string) => tell_request_schema.safeParse({ op: 'send', to: 'rs-dev-b', text, press: 'tell-0001' }).success;
    assert.ok(send('🧭'.repeat(TELL_TEXT_MAX)));
    assert.ok(!send('🧭'.repeat(TELL_TEXT_MAX + 1)));
  });
});

describe('a reply of a newer bridge', () => {
  const tell = { id: 'M-1', at: 1, from: 'rs-dev-a', to: 'rs-dev-b', text: 'Hello.', truncated: false, state: 'delivered', reason: null };

  it('loses what this page does not know', () => {
    assert.deepEqual(session_tells_reply_schema.parse({ enabled: true, tells: [{ ...tell, later: 1 }], more: 1 }), { enabled: true, tells: [tell] });
  });

  it('is refused past its bounds', () => {
    assert.ok(!session_tells_reply_schema.safeParse({ enabled: true, tells: Array(TELLS_SHOWN_MAX + 1).fill(tell) }).success);
    assert.ok(!session_tells_reply_schema.safeParse({ enabled: true, tells: [{ ...tell, text: 'x'.repeat(TELL_TEXT_SHOWN_MAX + 1) }] }).success);
    assert.ok(!session_tells_reply_schema.safeParse({ enabled: true, tells: [{ ...tell, state: 'lost' }] }).success);
  });
});
