/**
 * A lesson as the subject of a fix job (`lesson-fixes.ts`): its states, what APPLY would start, and MARK APPLIED over many. What
 * is the same for a problem is in `fix-jobs.test.ts` and `resolve-fixed.test.ts`. Every text is invented.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import type { FixJob, FixLanded } from '@tldrack/schemas/fixes.ts';
import { lesson_record_schema, type LessonRecord } from '@tldrack/schemas/lessons.ts';

import { parse_lessons_command, type LessonsCommand, type LessonsOutcome } from '../../src/agent-rack/lessons-client.ts';
import { short_text, start_presses, start_rows, subject_fixes, type SubjectFix } from '../../src/findings-page/fix-rows.ts';
import { LESSON_WORDS } from '../../src/findings-page/fix-words.ts';
import { lesson_subjects, make_applied, mark_ticked } from '../../src/findings-page/lesson-fixes.ts';
import { fixed_rows, fixes_drawn, read_rows, settled_line, type FixedPicks, type FixedRow } from '../../src/findings-page/resolve-fixed.ts';
import { SHOP, at_work, make_job, over } from '../fixes-bridge.ts';
import { DRAFT, KEPT } from '../lessons-exchange.ts';

const NOW = KEPT.updated_at + 60;
/** When `over` says that a job was settled. */
const SETTLED = 1_797_003_200;
const id_of = (seq: number): string => `L-${seq.toString(16).padStart(8, '0')}`;
const pull = (number: number): string => `https://github.com/example/shop/pull/${number}`;
const KNOWN = { again: 0, runs: 0, claim: null, applied: null, came_back: null };
function kept(seq: number, more: Partial<LessonRecord> = {}): LessonRecord {
    return lesson_record_schema.parse({ ...KEPT, id: id_of(seq), seq, lesson: `Lesson ${seq}`, ...KNOWN, ...more });
}
const claim = (number: number, at = SETTLED) => ({ link: pull(number), at });
const applied = { state: 'retired', claim: claim(1, 5), applied: claim(1, 9) } as const;

describe('where the code of a lesson stands', () => {
    const fix_of = (lesson: LessonRecord, ...jobs: Partial<FixJob>[]): SubjectFix =>
        subject_fixes(lesson_subjects([lesson], NOW), jobs.map((job, i) => make_job(i + 1, lesson.id, job)).reverse()).get(lesson.id)!;
    const said = ({ stage, word, can_fix }: SubjectFix) => [stage, word, can_fix];

    test('the same four states, and APPLY only for one that is kept or paused', () => {
        const wrong = { run: KEPT.run!, step: 'S1', reason: 'It is wrong', at: 5 };
        assert.deepEqual(said(fix_of(kept(1))), ['todo', 'To do', true]);
        assert.deepEqual(said(fix_of(kept(1, { state: 'paused', reports: 1, wrong }))), ['todo', 'To do', true]);
        assert.deepEqual(said(fix_of(kept(1, { expires_at: NOW - 1 }))), ['todo', 'To do', true]);
        assert.deepEqual(said(fix_of(kept(1), {})), ['working', 'Working', false]);
        assert.deepEqual(said(fix_of(kept(1), at_work(1))), ['working', 'Working', false]);
        assert.deepEqual(said(fix_of(kept(1, { claim: claim(1) }), over(1, { state: 'ready', pr: pull(1) }))), ['ready', 'Ready for you', false]);
        assert.deepEqual(said(fix_of(kept(1, { claim: claim(1) }))), ['ready', 'Ready for you', false]);
        assert.deepEqual(said(fix_of(kept(1), over(1, { state: 'ready', pr: pull(1) }))), ['ready', 'Ready for you', false], 'its claim was not read yet');
        assert.deepEqual(said(fix_of(kept(1, applied))), ['done', 'Done', false]);
        assert.deepEqual(said(fix_of(kept(1, { ...applied, again: 1, came_back: { runs: 1, run: KEPT.run!, at: 10 } }))), ['done', 'Done · came back', false]);
        assert.deepEqual(said(fix_of(kept(1, { state: 'retired' }))), [null, 'Retired', false]);
        assert.deepEqual(said(fix_of({ ...DRAFT, ...KNOWN })), [null, 'Draft', false]);
    });

    test('one that came back is to do again, and only its newest job can hold it', () => {
        const came_back = { runs: 1, run: KEPT.run!, at: SETTLED + 20 };
        const first = over(1, { state: 'ready', pr: pull(1), settled_at: SETTLED });
        const again = { ...applied, claim: claim(1), applied: claim(1, SETTLED + 9), again: 1, came_back };
        const back = kept(1, { ...again, back: 'applied_came_back' });
        const waits = kept(1, { ...again, claim: claim(2, SETTLED + 40), back: 'applied_fix_waits' });
        const second = (job: Partial<FixJob>) => over(1, { pr: pull(2), settled_at: SETTLED + 40, ...job });

        const fresh = fix_of(back, first);
        assert.deepEqual([said(fresh), fresh.jobs], [['todo', 'To do · came back', true], []]);
        assert.deepEqual(said(fix_of(back, first, at_work(1))), ['working', 'Working · came back', false]);
        assert.deepEqual(said(fix_of(back, first, second({ state: 'ready' }))), ['ready', 'Ready for you · came back', false], 'its claim was not read yet');
        const ready = fix_of(waits, first, second({ state: 'ready' }));
        assert.deepEqual([said(ready), ready.jobs.map(({ pr }) => pr)], [['ready', 'Ready for you · came back', false], [pull(2)]]);
        const aside = fix_of(waits, first, second({ state: 'stopped' }));
        assert.deepEqual([said(aside), aside.is_aside, aside.jobs], [['todo', 'To do · came back', true], true, []]);
        const short = fix_of(back, first, over(1, { state: 'cannot', reason: 'It is a matter of taste' }));
        assert.deepEqual([said(short), short.short?.reason], [['todo', 'To do · came back', true], 'It is a matter of taste']);
        assert.deepEqual(said(fix_of(kept(1, { ...applied, back: null }), first)), ['done', 'Done', false], 'applied again, it is done');
    });

    test('what is said of its fix is the change that did not hold, until a newer claim waits', () => {
        const came_back = { runs: 1, run: KEPT.run!, at: 20 };
        const back = kept(1, { ...applied, again: 1, came_back, back: 'applied_came_back' });
        const waits = kept(2, { ...applied, claim: claim(2, 30), again: 1, came_back, back: 'applied_fix_waits' });
        const facts = lesson_subjects([back, waits], NOW).map(({ standing, fix, waits, settles }) => [standing, fix?.ref, waits, settles]);
        assert.deepEqual(facts, [['applied_came_back', pull(1), false, false], ['applied_fix_waits', pull(2), true, true]]);
        assert.equal(make_applied(back), null, 'the change that did not hold is not marked again');
        assert.deepEqual(make_applied(waits), { do: 'send', action: { action: 'applied', id: waits.id, if_rev: waits.rev, link: pull(2) } });
        assert.equal(make_applied(kept(3, applied)), null);
    });

    test('a bridge that cannot fix one again leaves it done, whatever was claimed since', () => {
        const older = kept(1, { ...applied, claim: claim(2, 30), again: 1, came_back: { runs: 1, run: KEPT.run!, at: 20 } });
        assert.ok(!('back' in older));
        assert.deepEqual(said(fix_of(older)), ['done', 'Done · came back', false]);
        assert.equal(make_applied(older), null);
    });

    test('a bridge that cannot apply a lesson is offered nothing, and nothing is said', () => {
        const { claim: _, ...older } = kept(1);
        assert.deepEqual(said(fix_of(older)), [null, 'Kept', false]);
        assert.equal(make_applied(older), null);
    });

    test('APPLY comes back when the pull request is set aside, and one that ended short says why', () => {
        const aside = fix_of(kept(1, { claim: claim(1) }), over(1, { state: 'stopped', pr: pull(1) }));
        assert.deepEqual([aside.stage, aside.can_fix, aside.is_aside], ['todo', true, true]);
        const short = fix_of(kept(1), over(1, { state: 'cannot', reason: 'It is a matter of taste' }));
        assert.deepEqual([short_text(short.short!, LESSON_WORDS), short.can_fix], ['The agent could not apply it: It is a matter of taste', true]);
    });

    test('a start names the lesson at the rev that was read, and one that moved loses its tick', () => {
        const rows_of = (lesson: LessonRecord, read = lesson.rev) => {
            const subjects = lesson_subjects([lesson], NOW);
            const picks = new Map([[lesson.id, { on: true, revs: { [lesson.id]: read }, repository: null }]]);
            return start_rows([lesson.id], subjects, subject_fixes(subjects, []), new Map([[lesson.id, SHOP]]), picks, LESSON_WORDS);
        };
        const lesson = kept(1);
        assert.deepEqual(start_presses(rows_of(lesson), () => 'press-000001')[0]?.subjects, [{ id: lesson.id, if_rev: lesson.rev, repository: SHOP }]);
        assert.deepEqual(rows_of(lesson, lesson.rev - 1).map(({ ticked, changed }) => [ticked, changed]), [[false, 'the lesson changed']]);
        assert.equal(rows_of(kept(1, { claim: claim(1) }))[0]?.taken, 'It has a pull request that waits for you.');
        assert.equal(rows_of(kept(1, { state: 'retired' }))[0]?.taken, 'It is retired.');
    });
});

describe('MARK APPLIED', () => {
    const landed = (...numbers: number[]) => new Map(numbers.map((n) => [pull(n), { ref: pull(n), state: 'landed', reason: null } as FixLanded]));
    const rows_of = (store: LessonRecord[], picks: FixedPicks = new Map()): FixedRow[] => fixed_rows(lesson_subjects(store, NOW), landed(1, 2, 3), picks);
    const claimed = (seq: number): LessonRecord => kept(seq, { claim: claim(seq) });
    /** A bridge that applies as the real one does, and answers in another way about the ids in `ends`. */
    function bridge(store: LessonRecord[], ends: Record<string, 'stale' | 'gone' | 'moved_on' | 'off' | 'lost' | 'hidden'> = {}) {
        const sent: LessonsCommand[] = [];
        const send = async (command: LessonsCommand): Promise<LessonsOutcome | null> => {
            assert.deepEqual(parse_lessons_command(JSON.stringify(command)), command, 'the client takes it');
            assert.ok(command.do === 'send' && command.action.action === 'applied');
            sent.push(command);
            const { action } = command;
            const held = store.find(({ id }) => id === action.id)!;
            switch (ends[action.id]) {
                case 'hidden': return null;
                case 'stale': return { sent: action, status: 'conflict', error: 'it has changed', current: { kind: 'lesson', lesson: held } };
                case 'gone': return { sent: action, status: 'refused', code: 'unknown_lesson', error: 'no such lesson' };
                case 'moved_on': return { sent: action, status: 'refused', code: 'bad_transition', error: 'it is retired' };
                case 'off': return { sent: action, status: 'refused', code: 'off', error: 'lessons are off' };
                case 'lost': return { sent: action, status: 'unknown', error: 'no answer' };
            }
            assert.equal(held.rev, action.if_rev, 'at the rev that was read');
            Object.assign(held, { state: 'retired', rev: held.rev + 1, applied: { link: action.link, at: SETTLED + 9 } });
            return { sent: action, status: 'done', current: { kind: 'lesson', lesson: held }, replayed: false };
        };
        return { sent, send };
    }
    const line = (result: Parameters<typeof settled_line>[0]) => settled_line(result, LESSON_WORDS);

    test('only what has landed is ticked, and one press marks each with the change it is claimed to be', async () => {
        const store = [claimed(1), claimed(2), claimed(9), kept(4), kept(5, applied)];
        const rows = rows_of(store);
        assert.deepEqual(rows.map(({ id, ticked }) => [id, ticked]), [[id_of(1), true], [id_of(2), true], [id_of(9), false]]);
        assert.deepEqual(fixes_drawn(lesson_subjects(store, NOW)), [pull(1), pull(2), pull(9)], 'what is done is not asked about');
        const { sent, send } = bridge(store);
        assert.equal(line(await mark_ticked(rows, store, send)), 'Marked 2 of 2 lessons applied.');
        assert.deepEqual(sent[0], { do: 'send', action: { action: 'applied', id: id_of(1), if_rev: KEPT.rev, link: pull(1) } });
        assert.deepEqual(rows_of(store).map(({ id }) => id), [id_of(9)]);
    });

    test('one that moved, is gone or was settled is left and named; anything else stops it', async () => {
        for (const how of ['stale', 'gone', 'moved_on'] as const) {
            const store = [claimed(1), claimed(2), claimed(3)];
            const result = await mark_ticked(rows_of(store), store, bridge(store, { [id_of(2)]: how }).send);
            assert.match(line(result), /^Marked 2 of 3 lessons applied\. Left 1 that changed meanwhile: “When .*Lesson 2”\.$/, how);
        }
        for (const [how, why] of [['off', /Not recorded: lessons are off\. MARK goes on from there\.$/], ['lost', /Not confirmed: no answer\./], ['hidden', /hidden/]] as const) {
            const store = [claimed(1), claimed(2), claimed(3)];
            const { sent, send } = bridge(store, { [id_of(2)]: how });
            const result = await mark_ticked(rows_of(store), store, send);
            assert.equal(sent.length, 2, how);
            assert.match(line(result), /^Marked 1 of 3 lessons applied\. Stopped at “When .*Lesson 2”\./);
            assert.match(line(result), why);
        }
    });

    test('a claim that moved the lesson after it was read takes its tick', () => {
        const picks = read_rows(rows_of([claimed(1)]), new Map());
        const [row] = rows_of([kept(1, { claim: claim(2), rev: KEPT.rev + 1 })], picks);
        assert.deepEqual([row?.ticked, row?.changed], [false, 'the lesson changed']);
    });
});
