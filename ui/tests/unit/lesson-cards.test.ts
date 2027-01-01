/**
 * LESSONS as one card at a time (`lesson-cards.ts`): which card a lesson or a run is, what waits and in what order, the next one after a
 * press, the buttons of each state and their keys, and the search. Every text is invented.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import type { FixJob } from '@tldrack/schemas/fixes.ts';
import { lesson_record_schema, type LessonRecord, type LessonReflection, type LessonRun } from '@tldrack/schemas/lessons.ts';

import { subject_fixes, type FixSubject } from '../../src/findings-page/fix-rows.ts';
import {
    CARD_STAGES, WAITING_STAGES, ago, at_work, change_of, code_parts, job_of, lesson_cards, next_key, path_steps, press_for_key, presses_of, queues_of, run_card,
    run_facts, run_meta, search_cards, stage_counts, stage_word, type CardPlace, type LessonCard,
} from '../../src/findings-page/lesson-cards.ts';
import { lesson_subject } from '../../src/findings-page/lesson-fixes.ts';
import { LANDED_WORD } from '../../src/findings-page/problems-view.ts';
import { at_work as working, make_job, over } from '../fixes-bridge.ts';
import { DRAFT, KEPT, WAITING_RUN, reply } from '../lessons-exchange.ts';

const NOW = KEPT.updated_at + 60;
const id_of = (seq: number): string => `L-${seq.toString(16).padStart(8, '0')}`;
const pull = (number: number): string => `https://github.com/example/shop/pull/${number}`;
const KNOWN = { again: 0, runs: 0, claim: null, applied: null, came_back: null, back: null };
const kept = (seq: number, more: Partial<LessonRecord> = {}): LessonRecord =>
    lesson_record_schema.parse({ ...KEPT, id: id_of(seq), seq, cue: `cue ${seq}`, lesson: `Lesson ${seq}`, ...KNOWN, ...more });
const draft = (seq: number): LessonRecord => ({ ...DRAFT, ...KNOWN, id: id_of(seq), seq });
const claim = (number: number, at = 5) => ({ link: pull(number), at });
const fixed = (seq: number, more: Partial<LessonRecord> = {}) => kept(seq, { state: 'retired', claim: claim(seq), applied: claim(seq, 9), ...more });
const back = (seq: number, more: Partial<LessonRecord> = {}) => fixed(seq, { again: 1, came_back: { runs: 1, run: KEPT.run!, at: 10 }, back: 'applied_came_back', ...more });
const WRONG = { run: KEPT.run!, step: 'S1', reason: 'The view is gone', at: 5 };
const dropped = (seq: number): LessonRecord => ({ ...draft(seq), state: 'dropped' });
const paused = (seq: number) => kept(seq, { state: 'paused', reports: 1, wrong: WRONG });

const subject_of = (lesson: LessonRecord): FixSubject => lesson_subject(lesson, NOW);
/** The cards of these lessons, with these jobs, newest first. `landed`: the pull requests that did. */
function cards_of(lessons: readonly LessonRecord[], jobs: readonly FixJob[] | null = [], landed: readonly number[] = [], of = subject_of): LessonCard[] {
    const fixes = jobs && subject_fixes(lessons.map(of), jobs);
    return lesson_cards(lessons, of, fixes, new Map(landed.map((n) => [pull(n), LANDED_WORD])), NOW);
}
const card_of = (lesson: LessonRecord, ...rest: [(readonly FixJob[] | null)?, (readonly number[])?, (typeof subject_of)?]): LessonCard => cards_of([lesson], ...rest)[0]!;

const run_of = (n: number, more: Partial<LessonRun> = {}): LessonRun => ({ ...WAITING_RUN, run: `R0500-${n.toString(16).padStart(4, '0')}`, title: `Run ${n}`, ...more });
const RUNNING = reply<{ run: LessonRun }>('The operator presses REFLECT: the first').run;
const read_by = (note: string): Partial<LessonRun> => ({ reflection: reply<LessonReflection>(note) });

const HERE: CardPlace = { has_session: false, runs: 0, is_waiting: true, others: 1 };
const acts = (card: Parameters<typeof presses_of>[0], place: Partial<CardPlace> = {}): string[] => presses_of(card, { ...HERE, ...place }).map(({ text }) => text);

describe('which card it is', () => {
    test('each state of a lesson, with the change and the job it has', () => {
        const job = (seq: number, more: Partial<FixJob>) => [make_job(seq, id_of(seq), more)];
        const said = ({ stage, word, hue }: LessonCard) => [stage, word, hue];
        assert.deepEqual(said(card_of(draft(1))), ['draft', 'Draft', 'warn']);
        assert.deepEqual(said(card_of(kept(1))), ['kept', 'Kept', 'work']);
        assert.deepEqual(said(card_of(kept(1, { expires_at: NOW - 1 }))), ['expired', 'Expired', 'warn']);
        assert.deepEqual(said(card_of(paused(1))), ['paused', 'Paused', 'warn']);
        assert.deepEqual(said(card_of(kept(1), job(1, {}))), ['working', 'Queued', 'work']);
        assert.deepEqual(said(card_of(kept(1), job(1, working(1)))), ['working', 'Working', 'work']);
        assert.deepEqual(said(card_of(kept(1), job(1, over(1, { state: 'cannot', reason: 'A matter of taste' })))), ['could_not', 'Could not', 'warn']);
        assert.deepEqual(said(card_of(kept(1, { claim: claim(1) }), job(1, over(1, { state: 'ready', pr: pull(1) })))), ['ready', 'Ready for you', 'ok']);
        assert.deepEqual(said(card_of(kept(1), job(1, over(1, { state: 'ready', pr: pull(1) })), [1])), ['landed', 'Landed', 'ok'], 'its claim was not read yet');
        assert.deepEqual(said(card_of(kept(1, { claim: claim(1) }), [], [1])), ['landed', 'Landed', 'ok']);
        assert.deepEqual(said(card_of(fixed(1))), ['fixed', 'Fixed', 'ok']);
        assert.deepEqual(said(card_of(back(1))), ['came_back', 'Came back', 'bad']);
        assert.deepEqual(said(card_of(kept(1, { state: 'retired' }))), ['retired', 'Retired', 'idle']);
        assert.deepEqual(said(card_of(dropped(1))), ['dropped', 'Dropped', 'idle']);
    });

    test('with no fix job to ask about, a claim is still one that waits', () => {
        assert.equal(card_of(kept(1, { claim: claim(1) }), null).stage, 'ready');
        assert.equal(card_of(kept(1), null).stage, 'kept');
    });

    test('a run waits, is read, or is over', () => {
        const said = (more: Partial<LessonRun>) => [run_card(run_of(1, more)).stage, run_card(run_of(1, more)).word];
        assert.deepEqual(said({}), ['to_read', 'Awaiting reflection']);
        assert.deepEqual(said({ reflection: RUNNING.reflection }), ['reading', 'Queued']);
        assert.deepEqual(said({ reflection: { ...RUNNING.reflection!, sent_at: RUNNING.reflection!.started_at } }), ['reading', 'Being read']);
        assert.deepEqual(said(read_by('It drafts a lesson')), ['read', 'Finished run']);
        assert.deepEqual(said(read_by('There is no login')), ['to_read', 'Reflection failed']);
    });

    test('every state has a word', () => {
        assert.equal(new Set(CARD_STAGES.map(stage_word)).size, CARD_STAGES.length);
    });
});

describe('what waits', () => {
    const store = [draft(12), kept(11), kept(10, { runs: 5 }), kept(9, { expires_at: NOW - 1 }), paused(8), kept(7), kept(6, { claim: claim(6) }), kept(5, { claim: claim(5) }), back(4), kept(3), fixed(2), dropped(1)];
    const jobs = [make_job(2, id_of(7), over(2, { state: 'cannot', reason: 'No' })), make_job(1, id_of(3), working(1))];
    const lessons = cards_of(store, jobs, [5]);
    const runs = [run_card(run_of(3)), run_card(run_of(2, { reflection: RUNNING.reflection })), run_card(run_of(1))];

    test('is in the order of what to decide, the runs apart, and what goes on or is over is not there', () => {
        const { to_fix, to_read } = queues_of(lessons, runs);
        assert.deepEqual(to_fix.map(({ stage }) => stage), ['came_back', 'landed', 'ready', 'could_not', 'paused', 'expired', 'draft', 'kept', 'kept']);
        assert.deepEqual(to_fix.slice(7).map(({ key }) => key), [id_of(10), id_of(11)], 'what recurs in the most runs is first');
        assert.deepEqual(to_read.map(({ key }) => key), ['R0500-0003', 'R0500-0001']);
        assert.deepEqual([...to_fix, ...to_read].map(({ stage }) => WAITING_STAGES.indexOf(stage as 'draft')).every((at) => at >= 0), true);
        assert.deepEqual(at_work(lessons, runs).map(({ key }) => key), [id_of(3), 'R0500-0002']);
    });

    test('is counted by state, and a state with none is not there', () => {
        const counts = stage_counts([...lessons, ...runs]);
        assert.equal(counts.reduce((sum, { count }) => sum + count, 0), store.length + runs.length);
        assert.deepEqual(counts.find(({ stage }) => stage === 'kept'), { stage: 'kept', count: 2 });
        assert.deepEqual(stage_counts([]), []);
    });

    test('the four steps say how many wait at each', () => {
        assert.deepEqual(path_steps([...lessons, ...runs]).map(({ press, count }) => [press, count]), [['REFLECT', 2], ['KEEP', 1], ['FIX', 2], ['HISTORY', 2]]);
        assert.deepEqual(path_steps([]).map(({ count }) => count), [0, 0, 0, 0]);
    });
});

describe('the next card', () => {
    const before = ['a', 'b', 'c', 'd'];
    test('is the one after it that still waits, then round again from the top', () => {
        assert.equal(next_key(before, ['a', 'c', 'd'], 'b'), 'c');
        assert.equal(next_key(before, ['a', 'd'], 'b'), 'd', 'the one after it went too');
        assert.equal(next_key(before, ['a', 'b', 'c'], 'd'), 'a');
        assert.equal(next_key(before, before, 'b'), 'c', 'it waits still: SKIP');
    });
    test('is itself only when nothing else waits, and none when nothing does', () => {
        assert.equal(next_key(before, ['b'], 'b'), 'b');
        assert.equal(next_key(before, [], 'b'), null);
    });
    test('is the first for one that did not wait, and one that came meanwhile when nothing older is left', () => {
        assert.equal(next_key(before, before, null), 'a');
        assert.equal(next_key(before, before, 'z'), 'a');
        assert.equal(next_key(['a'], ['new'], 'a'), 'new');
    });
    test('an order that moved meanwhile does not lead back to what was passed', () => {
        assert.equal(next_key(before, ['d', 'c', 'a'], 'b'), 'c');
    });
});

describe('the buttons', () => {
    test('fit the state', () => {
        const job = (more: Partial<FixJob>) => [make_job(1, id_of(1), more)];
        assert.deepEqual(acts(card_of(draft(1))), ['KEEP', 'EDIT', 'DROP', 'SKIP']);
        assert.deepEqual(acts(card_of(kept(1))), ['FIX', 'ALREADY FIXED', 'RENEW', 'RETIRE', 'SKIP']);
        assert.deepEqual(acts(card_of(kept(1, { expires_at: NOW - 1 }))), ['FIX', 'ALREADY FIXED', 'RENEW', 'RETIRE', 'SKIP']);
        assert.deepEqual(acts(card_of(paused(1))), ['FIX', 'ALREADY FIXED', 'KEEP', 'EDIT', 'RETIRE', 'SKIP']);
        assert.deepEqual(acts(card_of(kept(1), job({}))), ['STOP', 'RENEW', 'RETIRE', 'SKIP']);
        assert.deepEqual(acts(card_of(kept(1), job(working(1))), { has_session: true }), ['SHOW SESSION', 'STOP', 'RENEW', 'RETIRE', 'SKIP']);
        assert.deepEqual(acts(card_of(kept(1), job(over(1, { state: 'cannot', reason: 'No' })))), ['FIX AGAIN', 'ALREADY FIXED', 'RENEW', 'RETIRE', 'SKIP']);
        assert.deepEqual(acts(card_of(kept(1, { claim: claim(1) }), job(over(1, { state: 'ready', pr: pull(1) })))), ['MARK FIXED', 'SET ASIDE', 'RENEW', 'RETIRE', 'SKIP']);
        assert.deepEqual(acts(card_of(fixed(1)), { is_waiting: false }), ['CLOSE']);
        assert.deepEqual(acts(card_of(dropped(1)), { is_waiting: false }), ['CLOSE']);
    });

    test('one that moves the card on is marked, and what is final or stops work takes two presses', () => {
        const presses = [card_of(draft(1)), card_of(kept(1)), card_of(kept(1, { claim: claim(1) }), [], [1]), run_card(run_of(1))].map((card) => presses_of(card, HERE));
        assert.deepEqual(presses.map((of) => of.filter(({ main }) => main).map(({ act }) => act)), [['keep'], ['fix'], ['mark'], ['reflect']]);
        const ready = presses_of(card_of(kept(1, { claim: claim(1) }), [make_job(1, id_of(1), over(1, { state: 'ready', pr: pull(1) }))]), HERE);
        assert.deepEqual(ready.filter(({ twice }) => twice).map(({ act }) => act), ['mark', 'aside']);
        assert.deepEqual([ready[0]?.main, ready[0]?.about], [false, 'It is not known to have landed.']);
    });

    test('with no fix jobs there is no FIX, and with a bridge that cannot turn a lesson into code no MARK FIXED', () => {
        assert.deepEqual(acts(card_of(kept(1), null)), ['ALREADY FIXED', 'RENEW', 'RETIRE', 'SKIP']);
        assert.deepEqual(acts(card_of(kept(1, { claim: claim(1) }), null)), ['MARK FIXED', 'RENEW', 'RETIRE', 'SKIP']);
        const { claim: _claim, applied: _applied, ...older } = kept(1);
        assert.deepEqual(acts(card_of(older as LessonRecord)), ['RENEW', 'RETIRE', 'SKIP']);
    });

    test('one that came back has FIX AGAIN, and its new fix waits, lands and is marked like the first', () => {
        const card = card_of(back(1));
        assert.deepEqual([card.stage, acts(card)], ['came_back', ['FIX AGAIN', 'ALREADY FIXED', 'SKIP']]);
        assert.equal(presses_of(card, HERE)[0]?.main, true);
        const { back: _back, ...older } = back(1);
        assert.deepEqual(acts(card_of(older as LessonRecord)), ['SKIP'], 'a bridge that cannot fix one again');

        const waits = back(1, { claim: claim(2, 20), back: 'applied_fix_waits' });
        const jobs = [make_job(2, id_of(1), over(2, { state: 'ready', pr: pull(2) })), make_job(1, id_of(1), over(1, { state: 'ready', pr: pull(1) }))];
        const ready = card_of(waits, jobs, [1]);
        assert.deepEqual([ready.stage, change_of(ready), acts(ready)], ['ready', pull(2), ['MARK FIXED', 'SET ASIDE', 'SKIP']], 'the change that did not hold has landed, and that says nothing');
        assert.equal(card_of(waits, jobs, [2]).stage, 'landed');
        assert.equal(card_of(back(1), [make_job(2, id_of(1), working(2)), jobs[1]!]).stage, 'working');
    });

    test('of a run', () => {
        assert.deepEqual(acts(run_card(run_of(1)), { runs: 1 }), ['REFLECT', 'SKIP']);
        assert.deepEqual(acts(run_card(run_of(1)), { runs: 4 }), ['REFLECT', 'REFLECT ALL · 4', 'SKIP']);
        assert.deepEqual(acts(run_card(run_of(1, { reflection: RUNNING.reflection })), { is_waiting: false }), ['CLOSE']);
        assert.deepEqual(acts(run_card(run_of(1, { reflection: RUNNING.reflection })), { is_waiting: false, has_session: true }), ['SHOW SESSION', 'CLOSE']);
        assert.deepEqual(acts(run_card(run_of(1, read_by('It drafts a lesson'))), { is_waiting: false }), ['OPEN LESSON', 'CLOSE']);
        assert.deepEqual(acts(run_card(run_of(1, read_by('The model says why'))), { is_waiting: false }), ['CLOSE']);
    });

    test('SKIP needs another card to go to', () => {
        assert.deepEqual(acts(card_of(kept(1)), { others: 0 }), ['FIX', 'ALREADY FIXED', 'RENEW', 'RETIRE']);
    });
});

describe('the keys', () => {
    const key = (name: string, more: object = {}) => ({ key: name, repeat: false, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...more });
    const presses = presses_of(card_of(draft(1)), HERE);

    test('a key is its button, and one that the card has not does nothing', () => {
        for (const press of presses) assert.equal(press_for_key(key(press.key!), presses), press);
        assert.equal(press_for_key(key('K'), presses)?.act, 'keep', 'with caps lock on');
        for (const other of ['f', 'm', 'x', 'Enter', ' ']) assert.equal(press_for_key(key(other), presses), null);
    });

    test('none with a modifier, and none while it is held down', () => {
        for (const held of ['repeat', 'ctrlKey', 'metaKey', 'altKey', 'shiftKey']) assert.equal(press_for_key(key('k', { [held]: true }), presses), null, held);
    });

    test('no two buttons of one card share a key', () => {
        const all = [draft(1), kept(1), paused(1), kept(1, { claim: claim(1) }), fixed(1)].map((lesson) => presses_of(card_of(lesson), HERE));
        for (const of of [...all, presses_of(run_card(run_of(1)), { ...HERE, runs: 3 })]) {
            const keys = of.flatMap((press) => press.key ?? []);
            assert.equal(new Set(keys).size, keys.length);
        }
    });
});

test('a search finds every word anywhere in a lesson, or in its state', () => {
    const cards = cards_of([kept(3, { cue: 'a step renames a Column' }), kept(2, { claim: claim(77) }), fixed(1), paused(4)]);
    const found = (query: string) => search_cards(cards, query).map(({ lesson }) => lesson.seq).sort();
    assert.deepEqual(found('  '), [1, 2, 3, 4]);
    assert.deepEqual(found('COLUMN renames'), [3]);
    assert.deepEqual(found('pull/77'), [2]);
    assert.deepEqual(found('fixed'), [1]);
    assert.deepEqual(found(`fixed ${id_of(1)}`), [1]);
    assert.deepEqual(found('the view is gone'), [4], 'why it was reported wrong');
    assert.deepEqual(found('fixed renames'), []);
    const context = { lead_name: 'spring-menu', lead_session: 'vc-12', report: 'Served the soup', steps: 1, merges: 1, questions: 1, failed_checks: 0 };
    const run = run_card(run_of(7, { title: 'Retry a timed out job', context }));
    assert.deepEqual(search_cards([run], 'SPRING-menu soup vc-12'), [run]);
    assert.deepEqual(search_cards([...cards,run], 'retry R0500-0007'), [run]);
    assert.deepEqual(search_cards([run], 'fixed'), []);

});

test('the job of a card is the one at work, or whose pull request waits', () => {
    assert.equal(job_of(card_of(kept(1), null)), null);
    assert.equal(job_of(card_of(kept(1), [make_job(1, id_of(1), working(1))]))?.seq, 1);
});

test('what stands in backticks is code, and one that is not closed stays as it was written', () => {
    const said = (text: string) => code_parts(text).map(({ code, text: part }) => (code ? `[${part}]` : part));
    assert.deepEqual(said('Run `npm ci` in `ui/`.'), ['Run ', '[npm ci]', ' in ', '[ui/]', '.']);
    assert.deepEqual(said('`<b>`'), ['[<b>]']);
    assert.deepEqual(said('One ` alone'), ['One ` alone']);
    assert.deepEqual(said('Not `over\na line`'), ['Not `over\na line`']);
    assert.deepEqual(said(''), []);
    const now = Date.now() / 1000;
    assert.deepEqual([ago(now), ago(now - 9 * 3600 - 60)], ['just now', '9h ago']);
});

test('a finished run credits its original lead and separates review friction from failed checks', () => {
    const context = { lead_name: 'spring-menu', lead_session: 'session', report: 'Done', steps: 2, merges: 1, questions: 0, failed_checks: 0, inferred: true };
    const run = run_of(1, { context, friction: true });
    assert.match(run_meta(run), /^LEAD spring-menu · ended /);
    assert.match(run_meta(run, true), /spring-menu \(from title\)/);
    assert.equal(run_facts(run), '2 steps · 1 merged PR · Changes requested or made');
    assert.equal(run_facts({ ...run, context: { ...context, failed_checks: 1 } }), '2 steps · 1 merged PR · 1 failed check');
    assert.equal(run_facts(run_of(1, { context: undefined })), '');
});
