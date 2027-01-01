import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import * as reviews from '../src/reviews.ts';

/** tests/fixtures/reviews-auto.json: its `about` says how it is read. */
const fixture = JSON.parse(readFileSync(new URL('./fixtures/reviews-auto.json', import.meta.url), 'utf8')) as {
  views: Array<{ note: string; reply: reviews.ReviewAuto }>;
  limits: Array<{ note: string; as?: string; request: unknown; status: number; reply: { code?: reviews.ReviewRefusal } }>;
  invalid_limits: Array<{ why: string; request: unknown }>;
};
const { review_auto_schema, review_auto_day_schema, review_auto_row_schema, review_auto_limit_schema } = reviews;
const accepts = (schema: { safeParse(value: unknown): { success: boolean } }, value: unknown) => schema.safeParse(value).success;

/** The one view whose note starts with `note`. */
function view(note: string): reviews.ReviewAuto {
  const found = fixture.views.filter((each) => each.note.startsWith(note));
  assert.equal(found.length, 1, note);
  return found[0]!.reply;
}
const busy = view('One is under way');
const row_of = (number: number) => busy.recent.find((row) => row.number === number)!;

describe('the automatic reviews', () => {
  it('parse whole, with no field a reader would drop', () => {
    for (const { note, reply } of fixture.views) {
      const parsed = review_auto_schema.safeParse(reply);
      assert.ok(parsed.success, `${note}: ${parsed.error?.message ?? ''}`);
      assert.deepEqual(parsed.data, reply, note);
    }
  });

  it('show every state and every reason to skip', () => {
    const rows = fixture.views.flatMap(({ reply }) => reply.recent);
    assert.deepEqual(new Set(rows.map(({ state }) => state)), new Set(reviews.REVIEW_AUTO_STATES));
    assert.deepEqual(new Set(rows.flatMap(({ reason }) => reason ?? [])), new Set(reviews.REVIEW_AUTO_SKIPS));
  });

  it('wait for whatever keeps the operator from a review, and for six reasons of their own', () => {
    for (const waits of [null, ...reviews.REVIEW_UNAVAILABLE_REASONS, ...reviews.REVIEW_AUTO_WAITS]) assert.ok(accepts(review_auto_schema, { ...busy, waits }), String(waits));
    assert.equal(accepts(review_auto_schema, { ...busy, waits: 'docs_only' }), false, 'that is of one pull request');
    const held = view('A restart of the bridge was refused');
    assert.deepEqual([held.waits, held.waiting, held.now], ['restart', 1, null]);
  });

  it('can be read while they are off, and say what has to be switched on', () => {
    const off = view('Off, and never used');
    assert.deepEqual([off.on, off.since, off.limit], [false, null, reviews.REVIEW_AUTO_LIMIT_DEFAULT]);
    assert.deepEqual(off.needs, [...reviews.REVIEW_AUTO_NEEDS]);
  });

  it('never count a price that is not known as nothing', () => {
    const [partly, none] = [busy.today, busy.days.at(-2)!];
    assert.ok(partly.unknown > 0 && partly.list_usd !== null, 'the sum of those that are known stands beside their number');
    assert.deepEqual([none.reviews, none.unknown, none.list_usd], [1, 1, null]);
    const bad: Array<[string, object]> = [
      ['a sum of prices that nobody knows', { ...none, list_usd: 0 }],
      ['more of them than were sent', { ...partly, unknown: partly.reviews + 1 }],
      ['a day without a review that used something', { ...busy.days[0]!, input_tokens: 5 }],
      ['a day without a review and with no price', { ...busy.days[0]!, list_usd: null }],
      ['a day that there is not', { ...partly, day: '2026-02-30' }],
      ['a time as the day', { ...partly, day: '2026-12-21T00:00:00Z' }],
    ];
    for (const [why, day] of bad) assert.equal(accepts(review_auto_day_schema, day), false, why);
    assert.ok(accepts(review_auto_day_schema, { ...partly, reviews: 1, unknown: 0, bugs: 0, list_usd: null }), 'the only one of the day is still under way');
  });

  it('say of the last one that it may have been billed past the plan, and how long one ran that did not say what it used', () => {
    const { waits, today, recent } = view('The last one may have been billed');
    const ran = recent.map(({ review }) => ({ reason: review!.reason, usage: review!.usage, ms: (review!.ended_at! - review!.sent_at!) * 1000 }));
    assert.deepEqual([waits, ran.map(({ reason }) => reason)], ['billed', ['plan_window', 'timeout']]);
    assert.deepEqual([today.unknown, today.input_tokens], [1, ran[0]!.usage!.input_tokens], 'its tokens are in no sum');
    assert.equal(today.duration_ms, ran.reduce((sum, { usage, ms }) => sum + (usage?.duration_ms ?? ms), 0), 'its time is');
  });

  it('are of seven days that follow each other, also over the end of a year, and the last is today', () => {
    const named = (...names: string[]) => names.map((day) => ({ ...busy.days[0]!, day }));
    const new_year = named('2026-12-27', '2026-12-28', '2026-12-29', '2026-12-30', '2026-12-31', '2027-01-01', '2027-01-02');
    assert.ok(accepts(review_auto_schema, { ...busy, days: new_year, today: new_year[6] }));
    const bad: Array<[string, object]> = [
      ['six days', { days: busy.days.slice(1) }],
      ['newest first', { days: [...busy.days].reverse() }],
      ['a day left out', { days: [...named('2026-12-14'), ...busy.days.slice(1)] }],
      ['a today that is not the last day', { today: busy.days[5] }],
      ['a today with other numbers', { today: { ...busy.today, bugs: 9 } }],
    ];
    for (const [why, change] of bad) assert.equal(accepts(review_auto_schema, { ...busy, ...change }), false, why);
  });

  it('are of one pull request each, which has a review, a reason or neither', () => {
    const [sent, skipped, waiting] = [row_of(693), row_of(691), row_of(695)];
    const bad: Array<[string, object]> = [
      ['sent with no review', { ...sent, review: null }],
      ['sent with a reason', { ...sent, reason: 'closed' }],
      ['skipped for no reason', { ...skipped, reason: null }],
      ['skipped, with a review', { ...skipped, review: sent.review }],
      ['waiting, with a review', { ...waiting, review: sent.review }],
      ['the review of another pull request', { ...sent, review: row_of(692).review }],
      ['the link of another number', { ...sent, url: waiting.url }],
      ['the link of another repository', { ...sent, url: 'https://github.com/sample-org/other/pull/693' }],
      ['a repository as GitHub writes it', { ...sent, repo: 'Sample-Org/Recipe-Box' }],
      ['a repository that is a way up', { ...sent, repo: 'sample-org/..' }],
      ['a title of two lines', { ...sent, title: 'Show servings\non the card' }],
      ['a title that is too long', { ...sent, title: 'x'.repeat(201) }],
    ];
    for (const [why, row] of bad) assert.equal(accepts(review_auto_row_schema, row), false, why);
    assert.equal(accepts(review_auto_schema, { ...busy, recent: [sent, sent] }), false, 'a pull request twice');
    assert.ok(accepts(review_auto_schema, { ...busy, recent: [sent, { ...sent, repo: 'sample-org/other', url: 'https://github.com/sample-org/other/pull/693' }] }), 'the same number in two repositories');
    const many = Array.from({ length: reviews.REVIEW_AUTO_RECENT_MAX + 1 }, (_, i) => ({ ...waiting, number: i + 1, url: `https://github.com/sample-org/recipe-box/pull/${i + 1}` }));
    assert.ok(accepts(review_auto_schema, { ...busy, recent: many.slice(1) }));
    assert.equal(accepts(review_auto_schema, { ...busy, recent: many }), false, 'one too many');
  });
});

describe('the daily limit', () => {
  it('is an action of its own, with its own reply', () => {
    for (const { note, as, request, status, reply } of fixture.limits) {
      assert.deepEqual(review_auto_limit_schema.parse(request), request, note);
      assert.equal(as === undefined, status === 200, note);
      const schema = status === 200 ? reviews.review_auto_limit_reply_schema : reviews.review_error_reply_schema;
      assert.deepEqual(schema.parse(reply), reply, note);
      if (status !== 200) assert.equal(reviews.REVIEW_REFUSALS[reply.code!], status, note);
      assert.equal(accepts(reviews.review_action_schema, request), false, 'it is about no audit');
    }
  });

  it('refuses every invalid request of the fixture', () => {
    for (const { why, request } of fixture.invalid_limits) assert.equal(accepts(review_auto_limit_schema, request), false, why);
  });
});
