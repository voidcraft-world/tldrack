import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import {
    REVIEW_AUTO_FEATURE,
    REVIEW_AUTO_NEEDS,
    REVIEW_AUTO_SKIPS,
    REVIEW_AUTO_WAITS,
    REVIEW_UNAVAILABLE_REASONS,
    review_auto_schema,
    type ReviewAuto,
    type ReviewStatus,
} from '@tldrack/schemas/reviews.ts';

import { pull_of_review, review_label, review_rows, rows_of_session } from '../../src/findings-page/review-rows.ts';
import { SECTION_SWITCHES } from '../../src/findings-page/page-tabs.ts';
import {
    AUTO_REVIEWS_KEY,
    HELD_WORDS,
    LIST_PRICE_ABOUT,
    NEED_TITLES,
    SKIP_WORDS,
    also_on_text,
    auto_state,
    count_text,
    day_bars,
    duration_text,
    is_unused,
    needs_of,
    not_read_text,
    price_text,
    switch_changes,
    switch_words,
    time_text,
    tokens_text,
    unknown_text,
} from '../../src/settings/auto-reviews-words.ts';

const fixture = (name: string) => JSON.parse(readFileSync(new URL(`../../../schemas/tests/fixtures/${name}.json`, import.meta.url), 'utf8'));
const views: ReviewAuto[] = fixture('reviews-auto').views.map(({ reply }: { reply: unknown }) => review_auto_schema.parse(reply));
const [unused, paused, idle, no_login, busy, billed] = views as [ReviewAuto, ReviewAuto, ReviewAuto, ReviewAuto, ReviewAuto, ReviewAuto];

test('the switch is the bridge’s, and RUN turns on exactly what is off of what it needs', () => {
    assert.equal(AUTO_REVIEWS_KEY, REVIEW_AUTO_FEATURE);
    assert.deepEqual(Object.keys(NEED_TITLES), [...REVIEW_AUTO_NEEDS]);
    for (const [key, title] of Object.entries(NEED_TITLES)) assert.equal(SECTION_SWITCHES.find((one) => one.key === key)?.title, title);
    const features = [{ key: 'adversarial_review', on: true }, { key: 'shared_memory', on: false }, { key: 'code_watch', on: false }];
    assert.deepEqual(needs_of(features), ['shared_memory']);
    assert.deepEqual(needs_of([]), [], 'a switch this bridge does not have is not sent to it');
    assert.deepEqual(switch_changes(true, ['adversarial_review', 'shared_memory']), { auto_reviews: true, adversarial_review: true, shared_memory: true });
    assert.deepEqual(switch_changes(true, []), { auto_reviews: true });
    assert.deepEqual(switch_changes(false, ['shared_memory']), { auto_reviews: false }, 'PAUSE touches nothing else');
    assert.equal(also_on_text(unused), 'RUN also turns on Adversarial review and Shared memory.');
    assert.equal(also_on_text({ on: false, needs: ['shared_memory'] }), 'RUN also turns on Shared memory.');
    assert.equal(also_on_text(paused), null);
    assert.equal(also_on_text({ on: true, needs: ['shared_memory'] }), null, 'what is on is not promised');
});

test('RUNNING is said only of reviews that would start, and everything that holds them has its words', () => {
    assert.deepEqual([unused, paused, idle, no_login, busy, billed].map((view) => auto_state(view).word), ['PAUSED', 'PAUSED', 'RUNNING', 'WAITING', 'RUNNING', 'WAITING']);
    assert.deepEqual(auto_state(no_login).held?.commands, ['claude setup-token', 'tldrack review login']);
    assert.equal(auto_state(no_login).held?.text, 'Needs a login');
    assert.equal(auto_state({ ...idle, waits: 'plan_window' }).held?.text, 'Plan is nearly full');
    assert.equal(auto_state({ ...idle, waits: 'busy' }).word, 'RUNNING', 'nothing waits for the other one');
    assert.equal(auto_state({ ...idle, waits: 'busy', waiting: 1 }).held?.text, 'Another review is running');
    const room = auto_state(views.find(({ waits }) => waits === 'restart')!);
    assert.deepEqual([room.word, room.held?.text], ['WAITING', 'Making room for a restart']);
    assert.match(room.held!.about, /by themselves within 15 minutes/, 'a restart that nobody makes does not stop them for good');
    const off = auto_state({ ...idle, needs: ['adversarial_review'], waits: 'off' });
    assert.deepEqual([off.word, off.held?.text], ['WAITING', 'Needs Adversarial review']);
    assert.deepEqual(Object.keys(HELD_WORDS).sort(), [...REVIEW_UNAVAILABLE_REASONS, ...REVIEW_AUTO_WAITS].sort());
    assert.deepEqual(Object.keys(SKIP_WORDS).sort(), [...REVIEW_AUTO_SKIPS].sort());
    for (const { text, about } of [...Object.values(HELD_WORDS), ...Object.values(SKIP_WORDS)]) {
        assert.ok(text.length <= 40 && !text.endsWith('.'), text);
        assert.ok(!about.includes('undefined') && /^[A-Z]/.test(about), about);
    }
});

test('the switch reads what is so: RUNNING is the word of nothing that is held', () => {
    assert.deepEqual([null, auto_state(idle), auto_state(no_login), auto_state(paused)].map(switch_words), [
        ['RUNNING', 'PAUSED'],
        ['RUNNING', 'PAUSED'],
        ['WAITING', 'PAUSED'],
        ['RUNNING', 'PAUSED'],
    ]);
});

test('what does not pass by itself says so, and a review that may have been billed says that and what to check', () => {
    assert.match(HELD_WORDS.store_full.about, /will not start again by themselves/);
    assert.doesNotMatch(HELD_WORDS.store_full.about, /their share/, 'the store counts every review, whoever asked for it');
    const { held } = auto_state(billed);
    assert.match(`${held!.text} ${held!.about}`, /may have been billed.*outside your Claude plan.*extra usage/);
    assert.notEqual(held, HELD_WORDS.failing);
    assert.match(LIST_PRICE_ABOUT, /Billed only if extra usage is on/);
});

test('a read that failed says whether there is an older answer under it', () => {
    assert.equal(not_read_text({ view: null, missing: false, unread: null }), null);
    assert.equal(not_read_text({ view: null, missing: false, unread: 'the disk is full' }), 'Could not read them: the disk is full');
    assert.equal(not_read_text({ view: idle, missing: false, unread: 'the disk is full' }), 'Could not read them again: the disk is full. This is the last answer.');
    assert.match(not_read_text({ view: null, missing: true, unread: 'no route' })!, /older than they are/);
});

test('only one that never ran is unused', () => {
    assert.deepEqual(views.slice(0, 6).map(is_unused), [true, false, false, false, false, false]);
});

test('a price nobody reported is never a zero', () => {
    assert.equal(price_text({ list_usd: 0, unknown: 0 }), '$0.00');
    assert.equal(price_text({ list_usd: 4.18, unknown: 0 }), '$4.18');
    assert.equal(price_text({ list_usd: 4.18, unknown: 2 }), 'at least $4.18');
    assert.equal(price_text({ list_usd: null, unknown: 1 }), 'price unknown');
    assert.equal(price_text({ list_usd: null, unknown: 0 }), 'price not in yet');
    assert.equal(unknown_text({ unknown: 1 }), '1 review did not say what it used.');
    assert.equal(unknown_text({ unknown: 0 }), null);
});

test('time and tokens that nobody reported are never a zero either', () => {
    const nothing = { duration_ms: 0, input_tokens: 0, output_tokens: 0 };
    const some = { duration_ms: 223_500, input_tokens: 61_000, output_tokens: 2400 };
    const both = (day: Parameters<typeof time_text>[0] & Parameters<typeof tokens_text>[0]) => [time_text(day), tokens_text(day)];
    assert.deepEqual(both({ ...some, list_usd: 0.5, unknown: 0 }), ['3m 44s', '61k tokens in, 2.4k out']);
    assert.deepEqual(both({ ...some, list_usd: 0.5, unknown: 1 }), ['at least 3m 44s', 'at least 61k tokens in, 2.4k out']);
    assert.deepEqual(both({ ...nothing, duration_ms: 180_000, list_usd: null, unknown: 1 }), ['at least 3m 0s', 'tokens unknown']);
    assert.deepEqual(both({ ...nothing, list_usd: null, unknown: 1 }), ['time unknown', 'tokens unknown']);
    assert.deepEqual(both({ ...nothing, list_usd: null, unknown: 0 }), ['time not in yet', 'tokens not in yet'], 'the first of the day is under way');
    assert.deepEqual(both({ ...nothing, list_usd: 0, unknown: 0 }), ['0s', '0 tokens in, 0 out'], 'a day without a review used nothing');
});

test('numbers are short and never round into the next unit wrongly', () => {
    assert.deepEqual([0, 950, 999, 1000, 4800, 9949, 9950, 38_400, 412_000, 999_499, 999_500, 1_200_000, 12_000_000].map(count_text),
        ['0', '950', '999', '1k', '4.8k', '9.9k', '10k', '38k', '412k', '999k', '1M', '1.2M', '12M']);
    assert.deepEqual([0, 499, 38_000, 59_600, 492_000, 3_900_000].map(duration_text), ['0s', '0s', '38s', '1m 0s', '8m 12s', '1h 5m']);
});

test('the days are drawn against the busiest one, by the day the bridge says and not this browser’s', () => {
    const bars = day_bars(busy.days);
    assert.deepEqual(bars.map(({ name }) => name), ['Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun', 'Today']);
    assert.deepEqual(bars.map(({ share }) => share), [0, 0, 0, 0, 0.5, 0.25, 1]);
    assert.equal(bars[0]!.about, 'Tue: 0 reviews');
    assert.equal(bars[5]!.about, 'Sun: 1 review, 0 bugs, time unknown, tokens unknown, price unknown');
    assert.match(bars[6]!.about, /^Today: 4 reviews, 1 bug, at least 1m 27s, at least 122k tokens in, 4\.8k out, at least \$1\.00$/);
    assert.ok(day_bars(unused.days).every(({ share }) => share === 0));
});

const now_ms = 1_797_850_000_000;
const from = (more: Partial<Parameters<typeof review_rows>[0]> = {}) => ({ auto: busy, reviews: [], more: false, sources: null, ...more });

test('each row says how it ended, what it took, and where a press goes', () => {
    const rows = review_rows(from(), now_ms);
    assert.deepEqual(rows.map(({ number, mark, word, time, price }) => [number, mark, word, time, price]), [
        [695, 'waiting', 'Waiting', '', ''],
        [694, 'running', 'Reviewing', '58s', ''],
        [693, 'bug', '1 bug', '44s', '$0.50'],
        [692, 'ok', 'No bug', '44s', '$0.50'],
        [691, 'skipped', 'Only docs', '', ''],
        [690, 'none', 'No report', '', '$?'],
    ]);
    assert.deepEqual(rows.map(({ review }) => review !== null), [false, true, true, true, false, true]);
    assert.ok(rows.every(({ url }) => url?.startsWith('https://github.com/')));
    assert.ok(review_rows(from(), now_ms, false).every(({ review }) => review === null), 'with no client, no press');
    assert.equal(pull_of_review(busy, 'audit-000000000073')?.number, 693);
    assert.equal(pull_of_review(busy, 'audit-00000000ffff'), null);
    assert.equal(pull_of_review(null, 'audit-000000000073'), null);
});

test('a review that did not say what it used has its time, but for one that was interrupted', () => {
    assert.deepEqual(review_rows(from({ auto: billed }), now_ms).map(({ number, time, price }) => [number, time, price]), [[697, '44s', '$0.50'], [696, '3m 0s', '$?']]);
});

test('a bug that is not on FINDINGS is said in the word, where a phone shows it', () => {
    const { audits } = fixture('reviews');
    const word = (name: string) => review_rows(from({ auto: null, reviews: [audits[name].review] }), now_ms)[0]!.word;
    assert.deepEqual(['unsaved', 'partly_saved', 'stale'].map(word), ['2 bugs, not saved', '2 bugs, 1 not saved', '2 bugs']);
});

test('one session’s own reviews go by their pull request, and bring nobody else’s', () => {
    const [mine, , other] = [busy.recent[2]!.review!, null, busy.recent[3]!.review!];
    const rows = rows_of_session(busy, [mine], null, now_ms);
    assert.deepEqual(rows.map(({ review, title }) => [review, title]), [[mine.id, busy.recent[2]!.title]]);
    assert.deepEqual(rows_of_session(null, [other], null, now_ms).map(({ review }) => review), [other.id]);
    assert.deepEqual(rows_of_session(busy, [], null, now_ms), []);
});

test('a review that both reads have is one row with the newer state, and one the operator asked for stands among them', () => {
    const running = busy.recent[1]!.review!;
    const done: ReviewStatus = { ...busy.recent[3]!.review!, id: running.id, target: running.target, requested_at: running.requested_at };
    const { lineage } = done.target;
    const branch: ReviewStatus = { ...done, id: 'audit-0000000000aa', requested_at: running.requested_at - 1, target: { ...done.target, scope: 'branch', turn: 'turn-1' } };
    const unproven: ReviewStatus = { ...done, id: 'audit-0000000000ab', requested_at: 1, state: 'incomplete', reason: 'missing_proof', counts: { ...done.counts!, unproven: 1 } };
    const rows = review_rows(from({ reviews: [done, branch, unproven], sources: { [lineage]: { session: 's1', label: 'Rename board' } } }), now_ms);
    assert.deepEqual(rows.slice(1, 3).map(({ number, title, word }) => [number, title, word]), [
        [694, 'Keep the label on a rename', 'No bug'],
        [null, 'Rename board · The whole branch', 'No bug'],
    ]);
    assert.deepEqual(rows.at(-1), { ...rows.at(-1)!, number: 694, title: 'Rename board', mark: 'unsure', word: 'No bug, not all proven', url: null });
});

test('while older reviews are not read, nothing below the oldest one read is listed', () => {
    const { review } = busy.recent[2]!;
    assert.deepEqual(review_rows(from({ reviews: [review!], more: true }), now_ms).map(({ number }) => number), [695, 694, 693]);
    assert.equal(review_rows(from({ reviews: [review!] }), now_ms).length, 6);
});

test('a session is said to be closed only once the live rows were read', () => {
    const { review } = busy.recent[2]!;
    assert.equal(review_label(review!, null), 'rs-dev-a');
    assert.equal(review_label(review!, {}), 'rs-dev-a (closed)');
});
