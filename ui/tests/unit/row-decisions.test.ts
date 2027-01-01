/**
 * Which decisions a problem offers in its row and where it is open (`row-decisions.ts`), what one press sends, and when UNDO is
 * honest. The records come from the schemas' own exchange, and every text in them is invented.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import type { FindingPageReply, FindingRecord } from '@tldrack/schemas/findings.ts';
import type { FixJob } from '@tldrack/schemas/fixes.ts';

import { subject_fixes, type SubjectFix } from '../../src/findings-page/fix-rows.ts';
import { problem_subjects } from '../../src/findings-page/problem-fixes.ts';
import { problems_in, type Problem } from '../../src/findings-page/problems-view.ts';
import { can_undo, decide, is_ready, pane_buttons, row_buttons, undo, type DecisionButton } from '../../src/findings-page/row-decisions.ts';
import { at_work, finish_of, make_job, over } from '../fixes-bridge.ts';

const { steps } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/findings-exchange.json', import.meta.url), 'utf8')) as {
    steps: { read?: string; reply: unknown }[];
};
const [BASE] = (steps.find(({ read }) => read === 'limit=2')!.reply as FindingPageReply).findings as [FindingRecord];
const id_of = (seq: number): string => `f-${seq.toString(16).padStart(12, '0')}`;
const pull = (number: number): string => `https://github.com/example/shop/pull/${number}`;
const finding = (seq: number, more: Partial<FindingRecord> = {}): FindingRecord => ({
    ...BASE, id: id_of(seq), seq, rev: 1, state: 'open', repeats: 0, same_as: null, fix: null, decided_at: null, created_at: 1000, updated_at: 1000, seen_at: 1000, ...more,
});
const fixed: Partial<FindingRecord> = { fix: { ref: pull(1), at: 2000, by: 'agent' } };
const of_review = (ref: string): Partial<FindingRecord> => ({
    author: { kind: 'reviewer', name: 's1', audit_id: 'audit-0123456789ab' }, pull: ref,
});
const problem_of = (...findings: FindingRecord[]): Problem => problems_in([...findings].sort((a, b) => b.seq - a.seq))[0]!;
/** Where its fix stands with these jobs. */
const fix_of = (problem: Problem, ...jobs: FixJob[]): SubjectFix => subject_fixes(problem_subjects([problem]), jobs).get(problem.id)!;
const NOTHING = new Map<string, string>();
const landed = (word: string): Map<string, string> => new Map([[pull(1), word]]);
/** `resolve!` is the one to take, `dismiss?` is a quiet one, and `*` takes two presses. */
const drawn = (buttons: readonly DecisionButton[]): string[] =>
    buttons.map(({ decision, look, twice }) => `${decision}${{ go: '!', plain: '', quiet: '?' }[look]}${twice ? '*' : ''}`);

describe('in a row', () => {
    const open = problem_of(finding(1));
    const waits = problem_of(finding(1, fixed));
    const ready = make_job(1, id_of(1), over(1, { state: 'ready', pr: pull(1) }));

    test('one that is open is put off or closed with one press', () => {
        assert.deepEqual(drawn(row_buttons(open, null, NOTHING)), ['defer', 'dismiss?']);
        assert.deepEqual(drawn(row_buttons(open, fix_of(open), NOTHING)), ['defer', 'dismiss?']);
    });

    test('RESOLVE is there for a fix that is ready, and takes one press only when it is known to have landed', () => {
        const fix = fix_of(waits, ready);
        assert.deepEqual(drawn(row_buttons(waits, fix, landed('landed'))), ['resolve!', 'defer*', 'dismiss?*']);
        assert.deepEqual(drawn(row_buttons(waits, fix, NOTHING)), ['resolve*', 'defer*', 'dismiss?*']);
        assert.deepEqual(drawn(row_buttons(waits, fix, landed('pull request open'))), ['defer*', 'dismiss?*']);
        // A bridge that has no fix jobs: the claim alone says that it waits.
        assert.deepEqual(drawn(row_buttons(waits, null, landed('landed'))), ['resolve!', 'defer*', 'dismiss?*']);
    });

    test('a ready job that has presses of its own leaves room for RESOLVE alone', () => {
        const waiting = make_job(1, id_of(1), over(1, { state: 'ready', pr: pull(1), finish: finish_of({ waits: 'flagged' }) }));
        assert.deepEqual(drawn(row_buttons(waits, fix_of(waits, waiting), NOTHING)), ['resolve*']);
        assert.deepEqual(drawn(row_buttons(waits, fix_of(waits, ready), landed('pull request closed'))), []);
    });

    test('while an agent works on it nothing is decided, and what is settled can be reopened', () => {
        assert.deepEqual(row_buttons(open, fix_of(open, make_job(1, id_of(1), at_work(1))), NOTHING), []);
        for (const state of ['deferred', 'resolved', 'dismissed'] as const)
            assert.deepEqual(drawn(row_buttons(problem_of(finding(1, { state, decided_at: 2000 })), null, NOTHING)), ['reopen']);
        const came_back = problem_of(finding(1, { state: 'resolved', decided_at: 2000, seen_at: 3000, repeats: 1 }));
        assert.deepEqual(drawn(row_buttons(came_back, null, NOTHING)), ['reopen']);
    });

    test('a problem whose main report was not read offers nothing', () => {
        assert.deepEqual(row_buttons(problem_of(finding(2, { same_as: id_of(1) })), null, NOTHING), []);
    });

    test('NOT A BUG stands out when every pull request it was found in was closed', () => {
        const seen = problem_of(finding(1, of_review(pull(1))));
        assert.deepEqual(drawn(row_buttons(seen, null, landed('pull request closed'))), ['defer', 'dismiss']);
        assert.deepEqual(drawn(row_buttons(seen, null, landed('pull request open'))), ['defer', 'dismiss?']);
        const elsewhere = problem_of(finding(1, of_review(pull(1))), finding(2, { same_as: id_of(1) }));
        assert.deepEqual(drawn(row_buttons(elsewhere, null, landed('pull request closed'))), ['defer', 'dismiss?']);
        const held = make_job(1, id_of(1), { held: 'pull_closed' });
        assert.deepEqual(drawn(row_buttons(seen, fix_of(seen, held), NOTHING)), ['dismiss']);
        // It was fixed once and came back: where it was seen before that says nothing of it now.
        const solved = finding(1, { ...of_review(pull(1)), state: 'resolved', decided_at: 2000 });
        const again = problem_of(solved, finding(2, { ...of_review(pull(2)), same_as: id_of(1), created_at: 3000, seen_at: 3000 }));
        const both = (now: string): Map<string, string> => new Map([...landed('landed'), [pull(2), now]]);
        assert.ok(drawn(row_buttons(again, null, both('pull request closed'))).includes('dismiss'));
        assert.ok(drawn(row_buttons(again, null, both('pull request open'))).includes('dismiss?'));
    });
});

describe('where it is open', () => {
    test('every decision is there, and RESOLVE leads only when a fix is its reason', () => {
        const open = problem_of(finding(1));
        assert.deepEqual(drawn(pane_buttons(open, null, '')), ['defer', 'dismiss?', 'resolve?']);
        const waits = problem_of(finding(1, fixed));
        const [resolve, ...others] = pane_buttons(waits, null, '');
        assert.deepEqual([resolve!.text, drawn(others)], ['RESOLVE · by example/shop#1', ['defer*', 'dismiss?*']]);
        // What is written is the reason, and it was not written by accident.
        const written = pane_buttons(waits, null, 'Seen it work');
        assert.deepEqual([written[0]!.text, drawn(written)], ['RESOLVE', ['resolve!', 'defer', 'dismiss?']]);
    });

    test('a press that is not about every report says of how many', () => {
        const mixed = problem_of(finding(1), finding(2, { same_as: id_of(1), state: 'dismissed', decided_at: 2000 }));
        assert.deepEqual(pane_buttons(mixed, null, '').map(({ text }) => text), ['LATER · 1 of 2 reports', 'NOT A BUG · 1 of 2 reports', 'REOPEN · 1 of 2 reports', 'RESOLVE · 1 of 2 reports']);
    });
});

describe('one press', () => {
    const open = problem_of(finding(1), finding(2, { same_as: id_of(1) }));

    test('it brings words of its own where nothing was written, and RESOLVE has none', () => {
        const reason_of = (made: ReturnType<typeof decide>) => (made.ok && 'reason' in made.action ? made.action.reason : made);
        assert.deepEqual((['defer', 'dismiss', 'reopen'] as const).map((decision) => reason_of(decide(open, decision))), ['Later', 'Not a bug', 'Reopened from the list']);
        assert.deepEqual([reason_of(decide(open, 'defer', ' ')), reason_of(decide(open, 'defer', 'After the sale'))], ['Later', 'After the sale']);
        assert.deepEqual(decide(open, 'resolve'), { ok: false, error: 'Write a reason first.' });
        assert.equal(reason_of(undo(open)), 'Undone from the list');
    });

    test('UNDO is offered only when REOPEN brings back exactly what was there', () => {
        assert.deepEqual((['defer', 'dismiss', 'resolve', 'reopen'] as const).map((decision) => can_undo(open, decision, null, true)), [true, true, false, false]);
        const waits = problem_of(finding(1, fixed));
        assert.deepEqual([is_ready(waits, null), can_undo(waits, 'defer', null, true)], [true, false]);
        const mixed = problem_of(finding(1), finding(2, { same_as: id_of(1), state: 'deferred', decided_at: 2000 }));
        assert.equal(can_undo(mixed, 'dismiss', null, true), false);
    });

    test('there is no UNDO once a job had it, because REOPEN does not queue that again', () => {
        const merging = over(1, { state: 'ready', pr: pull(1), finish: finish_of({ waits: 'checks' }) });
        for (const more of [{ held: 'pull_closed' }, { held: 'pull_open' }, { held: null }, at_work(1), merging] as Partial<FixJob>[]) {
            const fix = fix_of(open, make_job(1, id_of(1), more));
            assert.deepEqual([can_undo(open, 'defer', fix, false), can_undo(open, 'dismiss', fix, false)], [false, false], JSON.stringify(more));
        }
        const stopped = make_job(1, id_of(1), { state: 'stopped', settled_at: 2000 });
        assert.equal(can_undo(open, 'defer', fix_of(open, stopped), false), true);
        assert.equal(can_undo(open, 'defer', null, false), false, 'the jobs were not read, so it may have ended one');
    });
});
