/**
 * RESOLVE ALL FIXED (`resolve-fixed.ts`, `problem-fixes.ts`): when GitHub is asked again, what is ticked by itself, what one press sends, and where
 * a stop leaves it. The findings come from the schemas' own exchange, and every text in them is invented.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import type { FindingFix, FindingPageReply, FindingRecord } from '@tldrack/schemas/findings.ts';
import {
    FIX_LINKS_MAX, FIX_UNKNOWN_REASONS, fix_landed_reply_schema, fix_landed_request_schema,
    type FixLanded, type FixLandedReply, type FixLandedState, type FixUnknownReason,
} from '@tldrack/schemas/fixes.ts';

import { parse_findings_command, type FindingsCommand, type FindingsOutcome } from '../../src/agent-rack/findings-client.ts';
import type { Answer } from '../../src/agent-rack/paged-reads.ts';
import { PROBLEM_WORDS } from '../../src/findings-page/fix-words.ts';
import { problem_subjects, resolve_ticked as resolve_rows } from '../../src/findings-page/problem-fixes.ts';
import { problems_in } from '../../src/findings-page/problems-view.ts';
import {
    create_landed_reader, fixed_rows, fixes_drawn, landed_word, pick_row, read_rows, settled_line,
    type FixedPicks, type FixedRow, type LandedFixes,
} from '../../src/findings-page/resolve-fixed.ts';

const { steps } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/findings-exchange.json', import.meta.url), 'utf8')) as {
    steps: { read?: string; reply: unknown }[];
};
const [BASE] = (steps.find(({ read }) => read === 'limit=2')!.reply as FindingPageReply).findings as [FindingRecord];

const id_of = (seq: number): string => `f-${seq.toString(16).padStart(12, '0')}`;
const pull = (number: number): string => `https://github.com/example/shop/pull/${number}`;
const COMMIT = `https://github.com/example/shop/commit/${'a'.repeat(40)}`;
const fix = (ref: string, at = 5000): FindingFix => ({ ref, at, by: 'agent' });
function finding(seq: number, more: Partial<FindingRecord> = {}): FindingRecord {
    return {
        ...BASE, id: id_of(seq), seq, rev: 1, state: 'open', repeats: 0, same_as: null, fix: fix(pull(seq)), decided_at: null,
        created_at: seq, updated_at: seq, seen_at: seq, description: `Bug ${seq}`, impact: 'It reads wrong', next_check: 'Look again', evidence: [{ text: 'Seen once' }], ...more,
    };
}
const said = (ref: string, state: FixLandedState, reason: FixUnknownReason | null = null): FixLanded => ({ ref, state, reason });
const known = (...fixes: FixLanded[]): LandedFixes => new Map(fixes.map((one) => [one.ref, one]));
const all_landed = (count: number): LandedFixes => known(...Array.from({ length: count }, (_, i) => said(pull(i + 1), 'landed')));
const problems_of = (store: FindingRecord[]) => problems_in([...store].sort((a, b) => b.seq - a.seq));
const rows_of = (store: FindingRecord[], fixes: LandedFixes, picks: FixedPicks = new Map()): FixedRow[] =>
    fixed_rows(problem_subjects(problems_of(store)), fixes, picks);
const resolved_line = (sent: Parameters<typeof settled_line>[0]): string => settled_line(sent, PROBLEM_WORDS);
const ticks = (rows: FixedRow[]): Record<string, boolean> => Object.fromEntries(rows.map(({ subject, ticked }) => [subject.line, ticked]));

// ── asking ───────────────────────────────────────────────────────────────────

/** A reader over a scripted bridge. Each entry of `answers` settles one read; past them everything has landed. */
function reader(...answers: ((refs: string[]) => Answer<FixLandedReply>)[]) {
    const asked: string[][] = [];
    const page = { visible: true };
    const landed = create_landed_reader({
        ask: async (request) => {
            assert.ok(fix_landed_request_schema.safeParse(request).success, 'the bridge takes it');
            const refs = request.fixes.map(({ ref }) => ref);
            asked.push(refs);
            await Promise.resolve();
            return (answers.shift() ?? ok(() => 'landed'))(refs);
        },
        may_ask: () => page.visible,
        on_change: () => {},
    });
    const settle = async (): Promise<void> => {
        while (landed.view().asking) await new Promise((resolve) => setImmediate(resolve));
    };
    return { asked, page, landed, settle };
}
const ok = (state_of: (ref: string, at: number) => FixLandedState | 'later') => (refs: string[]): Answer<FixLandedReply> => {
    const fixes = refs.map((ref, at) => {
        const state = state_of(ref, at);
        return state === 'later' ? said(ref, 'unknown', 'later') : said(ref, state);
    });
    assert.ok(fix_landed_reply_schema.safeParse({ fixes }).success, 'the bridge says it');
    return { kind: 'ok', reply: { fixes } };
};
const pulls = (count: number): string[] => Array.from({ length: count }, (_, i) => pull(i + 1));

describe('asking what has landed', () => {
    test('what a read left for later is asked at once, until all is known', async () => {
        const { asked, landed, settle } = reader(ok((_, at) => (at < 50 ? 'landed' : 'later')));
        landed.want(pulls(80));
        await settle();
        assert.deepEqual(asked.map(({ length }) => length), [80, 30]);
        assert.equal([...landed.view().fixes.values()].filter(({ state }) => state === 'landed').length, 80);
        landed.want(pulls(80));
        await settle();
        assert.equal(asked.length, 2, 'the same fixes ask nothing');
    });

    test('a read that brings nothing new ends it, and more than one request holds goes in several', async () => {
        const stuck = reader(ok(() => 'later'));
        stuck.landed.want(pulls(3));
        await stuck.settle();
        assert.equal(stuck.asked.length, 1);
        assert.equal(stuck.landed.view().fixes.get(pull(1))?.reason, 'later');
        const many = reader();
        many.landed.want(pulls(FIX_LINKS_MAX + 5));
        await many.settle();
        assert.deepEqual(many.asked.map(({ length }) => length), [FIX_LINKS_MAX, 5]);
    });

    test('a refresh asks again about what had not landed, and `later` does not undo what was known', async () => {
        const { asked, landed, settle } = reader(ok((_, at) => (at ? 'open' : 'landed')), ok(() => 'later'));
        landed.want(pulls(2));
        await settle();
        landed.refresh();
        await settle();
        assert.deepEqual(asked[1], [pull(2)]);
        assert.equal(landed.view().fixes.get(pull(2))?.state, 'open');
    });

    test('one drawn while a read is out is asked after it, and once', async () => {
        const { asked, landed, settle } = reader();
        landed.want(pulls(1));
        landed.want(pulls(2));
        landed.refresh();
        await settle();
        assert.deepEqual(asked, [[pull(1)], [pull(2)]]);
    });

    test('an older bridge is not asked for every new fix, and a failure is said and can be asked again', async () => {
        const old = reader(() => ({ kind: 'missing' }));
        old.landed.want(pulls(1));
        await old.settle();
        old.landed.want(pulls(2));
        await old.settle();
        assert.deepEqual([old.asked.length, old.landed.view().failed?.missing, old.landed.view().fixes.size], [1, true, 0]);

        const failed = reader(() => ({ kind: 'failed', error: 'the bridge did not answer' }), () => ({ kind: 'refused', status: 503, body: null }), () => ok(() => 'landed')([pull(9)]));
        for (const error of ['the bridge did not answer', 'the bridge answered 503', 'the bridge answered about other fixes']) {
            failed.landed.want(pulls(1));
            await failed.settle();
            assert.deepEqual(failed.landed.view().failed, { missing: false, error });
            assert.equal(failed.landed.view().fixes.size, 0);
        }
        failed.landed.refresh();
        await failed.settle();
        assert.deepEqual([failed.landed.view().failed, failed.landed.view().fixes.size], [null, 1]);
    });

    test('a hidden page asks nothing until it is come back to', async () => {
        const { asked, page, landed, settle } = reader();
        page.visible = false;
        landed.want(pulls(1));
        await settle();
        assert.equal(asked.length, 0);
        page.visible = true;
        landed.refresh();
        await settle();
        assert.equal(asked.length, 1);
    });

    test('a settled problem is not asked about, and two with one fix ask once', () => {
        const store = [finding(1), finding(2, { fix: fix(pull(1)) }), finding(3, { state: 'resolved', decided_at: 6000 }), finding(4, { fix: null })];
        assert.deepEqual(fixes_drawn(problem_subjects(problems_in(store))), [pull(1)]);
    });
});

test('a word beside a fix is about what it is, and an unknown one gets none', () => {
    assert.deepEqual(
        [said(pull(1), 'landed'), said(pull(1), 'open'), said(pull(1), 'closed'), said(COMMIT, 'landed'), said(COMMIT, 'open'), said(pull(1), 'unknown', 'failed')].map(landed_word),
        ['landed', 'pull request open', 'pull request closed', 'landed', 'not on the default branch', null]
    );
});

// ── the list ─────────────────────────────────────────────────────────────────

describe('what is ticked', () => {
    test('only what has landed, which comes first, and every other one says why', () => {
        const store = [1, 2, 3, 4, 5].map((seq) => finding(seq, seq === 5 ? { fix: fix(COMMIT) } : {}));
        const rows = rows_of(store, known(said(pull(1), 'landed'), said(pull(2), 'open'), said(pull(3), 'closed'), said(COMMIT, 'landed')));
        assert.deepEqual(ticks(rows), { 'Bug 5': true, 'Bug 1': true, 'Bug 4': false, 'Bug 3': false, 'Bug 2': false });
        assert.deepEqual(rows.map(({ waits }) => waits), [
            null, null, 'Cannot tell whether it landed. GitHub was not asked about it yet.', 'Has not landed: pull request closed.', 'Has not landed: pull request open.',
        ]);
        for (const reason of FIX_UNKNOWN_REASONS) {
            const [row] = rows_of([finding(1)], known(said(pull(1), 'unknown', reason))) as [FixedRow];
            assert.equal(row.ticked, false);
            assert.match(row.waits ?? '', /^Cannot tell whether it landed\. .+\.$/);
        }
    });

    test('a link that opens something else than it starts with is never taken for what the bridge looked up', () => {
        const up = `${pull(1)}/../../../other/pull/2`;
        for (const ref of [up, up.replaceAll('..', '%2e%2E'), `${pull(1)}/..\\..\\2`, COMMIT.replace(/$/, '/../../pull/2')]) {
            const answer = said(ref, 'landed');
            const [row] = rows_of([finding(1, { fix: fix(ref) })], known(answer)) as [FixedRow];
            assert.deepEqual([row.landed, row.ticked, landed_word(answer)], [false, false, null], ref);
            assert.match(row.waits ?? '', /opens another address/);
        }
        for (const ref of ['b'.repeat(40), `${pull(1)}/files`, `${pull(1)}#issuecomment-1`]) {
            assert.equal(rows_of([finding(1, { fix: fix(ref) })], known(said(ref, 'landed')))[0]?.ticked, true, ref);
        }
    });

    test('a problem whose fix did not hold, or that RESOLVE does not apply to, is not listed', () => {
        const store = [
            finding(1, { fix: null }),
            finding(2, { decided_at: 6000 }), // reopened after the fix
            finding(3, { state: 'resolved', decided_at: 6000, seen_at: 7000, repeats: 1, fix: fix(pull(3), 8000) }), // came back: REOPEN first
            finding(4, { same_as: id_of(90) }), // its head was not read
        ];
        assert.deepEqual(rows_of(store, all_landed(4)), []);
        assert.equal(rows_of([finding(1, { state: 'deferred', decided_at: 10 })], all_landed(1)).length, 1);
    });

    test('the operator can tick one that waits, and take the tick of one that landed', () => {
        const store = [finding(1), finding(2)];
        const fixes = known(said(pull(1), 'landed'), said(pull(2), 'open'));
        const [one, two] = rows_of(store, fixes) as [FixedRow, FixedRow];
        assert.deepEqual(ticks(rows_of(store, fixes, pick_row(two, true, pick_row(one, false, new Map())))), { 'Bug 1': false, 'Bug 2': true });
    });

    test('one that changes while the list is open loses its tick, until it is ticked as it is now', () => {
        const read = rows_of([finding(1), finding(2)], all_landed(2));
        const picks = read_rows(read, new Map());
        const store = [finding(1), finding(2), finding(3, { same_as: id_of(1), fix: null })];
        const rows = rows_of(store, all_landed(2), picks);
        assert.deepEqual(ticks(rows), { 'Bug 1': false, 'Bug 2': true });
        const moved = rows.find(({ id }) => id === id_of(1))!;
        assert.equal(moved.changed, '1 report joined');
        assert.deepEqual(read_rows(rows, picks), picks, 'a poll does not read it for the operator');
        assert.deepEqual(ticks(rows_of(store, all_landed(2), pick_row(moved, true, picks))), { 'Bug 1': true, 'Bug 2': true });
    });
});

// ── resolving ────────────────────────────────────────────────────────────────

type Ends = 'stale' | 'gone' | 'unknown' | 'full' | 'hidden';
/** A bridge that resolves as the real one does, and answers in another way about the heads in `ends`. */
function bridge(store: FindingRecord[], ends: Record<string, Ends> = {}) {
    const sent: { id: string; reason: string; members: number }[] = [];
    async function send(command: FindingsCommand): Promise<FindingsOutcome | null> {
        assert.deepEqual(parse_findings_command(JSON.stringify(command)), command, 'the client takes it');
        assert.ok(command.do === 'send' && command.action.action === 'resolve');
        const { id, if_rev, reason, members = [] } = command.action;
        const head = { action: 'resolve', target: id, rev: if_rev } as const;
        sent.push({ id, reason, members: members.length });
        const how = ends[id];
        if (how === 'hidden') return null;
        if (how === 'stale') return { ...head, status: 'group_conflict', error: 'it has changed', current: [] };
        if (how === 'gone') return { ...head, status: 'refused', code: 'unknown_finding', error: 'no such finding' };
        if (how === 'full') return { ...head, status: 'refused', code: 'full', error: 'the store is full' };
        if (how === 'unknown') return { ...head, status: 'unknown', error: 'no answer' };
        for (const named of [{ id, if_rev }, ...members]) {
            const held = store.find((one) => one.id === named.id)!;
            assert.equal(held.rev, named.if_rev, 'at the rev that was read');
            Object.assign(held, { state: 'resolved', rev: held.rev + 1, decided_at: 9000 });
        }
        return { ...head, status: 'done', id, state: 'resolved' };
    }
    return { sent, send };
}
const resolve_ticked = (store: FindingRecord[], ...[rows, send, on_row]: [FixedRow[], Parameters<typeof resolve_rows>[2], Parameters<typeof resolve_rows>[3]?]) =>
    resolve_rows(rows, problems_of(store), send, on_row);
const sixteen = (): FindingRecord[] => Array.from({ length: 16 }, (_, i) => finding(i + 1));

describe('RESOLVE', () => {
    test('16 rows go in one press, each with its fix as the reason, and nothing is left', async () => {
        const store = [...sixteen(), finding(17, { same_as: id_of(1), fix: null })];
        const { sent, send } = bridge(store);
        const seen: string[] = [];
        const result = await resolve_ticked(store, rows_of(store, all_landed(16)), send, ({ id }) => void seen.push(id));
        assert.equal(resolved_line(result), 'Resolved 16 of 16 problems.');
        assert.deepEqual(sent.map(({ id }) => id), seen);
        assert.equal(sent.length, 16);
        assert.deepEqual(sent.find(({ id }) => id === id_of(1)), { id: id_of(1), reason: `Fixed by ${pull(1)}`, members: 1 });
        assert.ok(store.every(({ state }) => state === 'resolved'));
        assert.deepEqual(rows_of(store, all_landed(16)), []);
    });

    test('one that has changed or is gone is left and named, and the rest are resolved', async () => {
        const store = sixteen();
        const { sent, send } = bridge(store, { [id_of(7)]: 'stale', [id_of(3)]: 'gone' });
        const result = await resolve_ticked(store, rows_of(store, all_landed(16)), send);
        assert.equal(sent.length, 16);
        assert.equal(resolved_line(result), 'Resolved 14 of 16 problems. Left 2 that changed meanwhile: “Bug 7”, “Bug 3”.');
        assert.deepEqual(store.filter(({ state }) => state === 'open').map(({ seq }) => seq), [3, 7]);
    });

    test('it stops where nobody knows what was stored, and a second press goes on from there', async () => {
        for (const [how, why] of [['unknown', /Not confirmed: no answer\./], ['full', /Not recorded: the store is full\./], ['hidden', /hidden/]] as const) {
            const store = sixteen();
            const first = bridge(store, { [id_of(10)]: how });
            const result = await resolve_ticked(store, rows_of(store, all_landed(16)), first.send);
            assert.equal(result.done.length, 6);
            assert.equal(result.stopped?.key.id, id_of(10));
            assert.match(resolved_line(result), /^Resolved 6 of 16 problems\. Stopped at “Bug 10”\. .*RESOLVE goes on from there\.$/);
            assert.match(resolved_line(result), why);
            const second = bridge(store);
            assert.equal(resolved_line(await resolve_ticked(store, rows_of(store, all_landed(16)), second.send)), 'Resolved 10 of 10 problems.');
            assert.equal(second.sent[0]?.id, id_of(10));
        }
    });

    test('nothing more is sent once nobody waits for it', async () => {
        const store = sixteen();
        const { sent, send } = bridge(store);
        const result = await resolve_ticked(store, rows_of(store, all_landed(16)), send, () => sent.length < 3);
        assert.deepEqual([sent.length, result.done.length], [3, 3]);
        assert.match(resolved_line(result), /^Resolved 3 of 16 problems\. Stopped at “Bug 13”\. This page was hidden/);
    });

    test('what is not ticked is not sent', async () => {
        const store = [finding(1), finding(2)];
        const { sent, send } = bridge(store);
        await resolve_ticked(store, rows_of(store, known(said(pull(1), 'landed'), said(pull(2), 'open'))), send);
        assert.deepEqual(sent.map(({ id }) => id), [id_of(1)]);
    });
});
