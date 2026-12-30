/**
 * A fix job that finishes by itself, on the findings page (`fix-finish.ts`): what its row says, which presses it has, and what the
 * box says before START. The bridge is `tests/fixes-bridge.ts`, and every text is invented.
 */
import { beforeEach, describe, test } from 'node:test';
import assert from 'node:assert/strict';

import { FIX_WAITS_ITSELF, FIX_WAITS_OPERATOR, type FixFinish, type FixJob } from '@tldrack/schemas/fixes.ts';

import {
    can_ask_finish, can_take_back, finish_step, finish_text, finished_since, is_finishing, keep_seen, keep_then_merge, last_finished, read_seen,
    read_then_merge, resolved_by,
} from '../../src/findings-page/fix-finish.ts';
import { start_presses, subject_fixes, type FixSubject, type StartRow } from '../../src/findings-page/fix-rows.ts';
import { SHOP, TIDES, at_work, finish_of, make_job, over } from '../fixes-bridge.ts';

const PROBLEM = 'f-000000000001';
const PULL = 'https://github.com/example/shop/pull/1';
const RESOLVED = 1_797_004_000;
/** One that was ready, with this of its finish. */
const ready = (finish?: Partial<FixFinish> | null, seq = 1): FixJob =>
    make_job(seq, PROBLEM, over(seq, { state: 'ready', pr: PULL, ...(finish === undefined ? {} : { finish: finish && finish_of(finish) }) }));
const done = (at = RESOLVED, seq = 1): FixJob => ready({ merged_at: at, resolved_at: at }, seq);

describe('where a job that finishes by itself is', () => {
    const subject = (more: Partial<FixSubject> = {}): FixSubject => ({
        id: PROBLEM, names: [PROBLEM], line: 'Bug 1', about: '1 report', rev: 1, revs: {}, changed: () => null, standing: 'fix_waits', word: 'Fix waits',
        beside: '', rest: 'todo', settled: false, settled_at: null, startable: true, fix: { ref: PULL, at: 1_797_003_200 }, waits: true, settles: true, ...more,
    });
    const row = (job: FixJob, more?: Partial<FixSubject>) => subject_fixes([subject(more)], [job]).get(PROBLEM)!;
    const said = (job: FixJob) => { const { stage, word, can_fix } = row(job); return [stage, word, can_fix]; };

    test('the row says each step, and none of them is ready for the operator', () => {
        assert.deepEqual(said(make_job(1, PROBLEM, { ...at_work(1), finish: finish_of() })), ['working', 'Working', false]);
        assert.deepEqual(said(ready({})), ['working', 'Working', false]);
        assert.deepEqual(said(ready({ waits: 'turn' })), ['working', 'Working', false]);
        assert.match(finish_step(ready({ waits: 'turn' }))!.note, /waiting for the current turn to end/);
        assert.deepEqual(said(ready({ waits: 'checks' })), ['working', 'Checks run', false]);
        assert.deepEqual(said(ready({ waits: 'repairing', repairs: 1 })), ['working', 'Repairs it (1 of 2)', false]);
        assert.deepEqual(said(ready({ waits: 'merging', merged_at: 9 })), ['working', 'Merging', false]);
        assert.deepEqual(said(done()), ['done', 'Done', false]);
        assert.deepEqual(FIX_WAITS_ITSELF.map((waits) => is_finishing(ready({ waits }))), [true, true, true, true]);
    });

    test('every wait for the operator is ready for them, and says why in words of its own', () => {
        const notes = FIX_WAITS_OPERATOR.map((waits) => {
            assert.deepEqual([said(ready({ waits })), is_finishing(ready({ waits }))], [['ready', 'Ready for you', false], false], waits);
            return finish_step(ready({ waits }))!.note;
        });
        assert.equal(new Set(notes).size, FIX_WAITS_OPERATOR.length);
        for (const note of notes) assert.match(note, /^Waits for you: [^_]+\.$/);
        assert.equal(finish_step(ready({ waits: 'new_report', merged_at: 9 }))!.note, 'Merged, and waits for you: the problem has a new report since.');
    });

    test('one that a commit had fixed says so, asks for no merge, and keeps its proof in the row', () => {
        const pr = `https://github.com/example/shop/commit/${'a'.repeat(40)}`;
        const fixed = (finish: Partial<FixFinish> | null): FixJob => ({ ...ready(finish), pr, proof: 'The label stays' });
        for (const waits of [null, ...FIX_WAITS_ITSELF]) assert.equal(finish_step(fixed({ waits }))!.note, 'a commit fixed it: resolves once the turn ends');
        assert.equal(finish_step(fixed({ merged_at: RESOLVED, resolved_at: RESOLVED }))!.note, 'fixed by a commit, and resolved by itself');
        assert.equal(finish_step(fixed({ waits: 'github' }))!.note, 'A commit fixed it, and it waits for you: GitHub no longer says that the commit landed.');
        for (const waits of FIX_WAITS_OPERATOR) assert.doesNotMatch(finish_step(fixed({ waits, merged_at: 9 }))!.note, /^Merged/);
        assert.deepEqual([can_ask_finish(fixed(null)), can_take_back(fixed({ waits: 'turn' }))], [false, true]);

        const solved = { standing: 'resolved', rest: 'done', settled: true, settled_at: RESOLVED } as const;
        const { proof, by_itself } = row(fixed({ merged_at: RESOLVED, resolved_at: RESOLVED }), { ...solved, fix: { ref: pr, at: 1 } });
        assert.deepEqual([proof, by_itself], ['The label stays', true]);
        assert.equal(row(fixed(null), { fix: { ref: PULL, at: 1 } }).proof, null);
        assert.equal(row(done()).proof, null);
    });

    test('an ordinary job, one of an older bridge and one that is over say nothing of it', () => {
        for (const job of [ready(null), ready(), make_job(1, PROBLEM, over(1, { state: 'stopped', finish: finish_of() }))]) assert.equal(finish_step(job), null);
        assert.deepEqual([said(ready(null)), said(ready())], Array(2).fill(['ready', 'Ready for you', false]));
    });

    test('only the decision that the job made itself reads as by itself', () => {
        const by_itself = (job: FixJob, settled_at: number | null) => row(job, { standing: 'resolved', rest: 'done', settled: settled_at !== null, settled_at }).by_itself;
        assert.deepEqual([by_itself(done(), RESOLVED), by_itself(done(), RESOLVED + 1)], [true, true]);
        assert.deepEqual([by_itself(done(), RESOLVED + 600), by_itself(ready(null), RESOLVED), by_itself(done(), null)], [false, false, false]);
        assert.equal(resolved_by(ready(null), 1), false, 'a job that resolved nothing has no moment to compare');
    });
});

describe('the presses', () => {
    test('it can be taken back until its merge was sent or the bridge gave it up', () => {
        const back = (finish: Partial<FixFinish>) => can_take_back(ready(finish));
        assert.deepEqual([back({}), back({ waits: 'checks' }), back({ waits: 'no_checkmark' }), back({ waits: 'closed' })], [true, true, true, true]);
        assert.deepEqual([back({ waits: 'merging' }), back({ waits: 'merged' }), back({ waits: 'decided' }), back({ merged_at: 9, waits: 'full' }), can_take_back(done())], Array(5).fill(false));
        assert.deepEqual([can_take_back(make_job(1, PROBLEM, { finish: finish_of() })), can_take_back(ready(null)), can_take_back(ready())], [true, false, false]);
    });

    test('it can be asked of a problem’s job that is not over, with a bridge that can', () => {
        assert.deepEqual([can_ask_finish(ready(null)), can_ask_finish(make_job(1, PROBLEM, { finish: null }))], [true, true]);
        const others = [ready(), ready({}), make_job(1, PROBLEM), make_job(1, 'L-00000001', { finish: null }), make_job(1, PROBLEM, over(1, { state: 'ended', finish: null }))];
        assert.deepEqual(others.map(can_ask_finish), Array(others.length).fill(false));
    });

    test('START says it of the whole press, and an ordinary one says nothing', () => {
        const rows = [{ id: PROBLEM, subject: { rev: 3 }, repository: SHOP, ticked: true, taken: null, changed: null }] as unknown as StartRow[];
        const press = () => 'press-000001';
        assert.equal(start_presses(rows, press, true)[0]!.finish, true);
        assert.equal('finish' in start_presses(rows, press)[0]!, false);
    });
});

describe('before START', () => {
    const name_of = (key: string): string => key.replace(/-[0-9a-f]{8}$/, '');
    test('the box names the repositories without checks, and those that nobody can speak for', () => {
        const all_well = 'The rack merges eligible PRs after the turn ends without a ⚠️ and any checks pass. It then resolves the finding and closes the session. Changes to CI, scripts or baselines can require a manual merge even without checks.';
        assert.equal(finish_text([SHOP], new Map([[SHOP, true]]), name_of), all_well);
        assert.equal(finish_text([SHOP, TIDES], new Map([[SHOP, true], [TIDES, false]]), name_of), `${all_well} Pull requests in tide-table get no checks.`);
        assert.equal(finish_text([SHOP], new Map([[SHOP, null]]), name_of), `${all_well} GitHub cannot say whether pull requests in shop get checks.`);
    });
});

describe('what this browser keeps', () => {
    beforeEach(() => {
        const kept = new Map<string, string>();
        Object.assign(globalThis, { localStorage: { getItem: (key: string) => kept.get(key) ?? null, setItem: (key: string, value: string) => void kept.set(key, value) } });
    });

    test('the switch is off the first time, and then as the last START had it', () => {
        assert.equal(read_then_merge(), false);
        keep_then_merge(true);
        assert.equal(read_then_merge(), true);
        keep_then_merge(false);
        assert.equal(read_then_merge(), false);
    });

    test('what finished is counted from the last look, which never goes back', () => {
        const jobs = [done(RESOLVED + 10, 2), done(RESOLVED, 1), ready({ waits: 'checks' }, 3)];
        assert.deepEqual([finished_since(jobs, read_seen()), last_finished(jobs), last_finished([])], [2, RESOLVED + 10, 0]);
        keep_seen(RESOLVED);
        assert.equal(finished_since(jobs, read_seen()), 1);
        keep_seen(0);
        assert.equal(read_seen(), RESOLVED);
    });

    test('a storage that is blocked keeps nothing and breaks nothing', () => {
        const blocked = () => { throw new Error('blocked'); };
        Object.assign(globalThis, { localStorage: { getItem: blocked, setItem: blocked } });
        keep_then_merge(true);
        keep_seen(9);
        assert.deepEqual([read_then_merge(), read_seen()], [false, 0]);
    });
});
