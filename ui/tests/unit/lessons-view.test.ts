/**
 * What the LESSONS section says and sends (`lessons-view.ts`): the words of each state and each
 * failure, and what a form holds after a press that was not recorded. When the client asks is `lessons-client.test.ts`.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import {
    LESSONS_PAGE_MAX,
    LESSON_DRAFT_MAX,
    LESSON_FAILED_REASONS,
    LESSON_KEEP_SECONDS,
    LESSON_STANDINGS,
    LESSON_TEXT_MAX,
    type LessonAction,
    type LessonDetailReply,
    type LessonFailedReason,
    type LessonPreviewReply,
    type LessonRecord,
    type LessonReflection,
    type LessonRun,
} from '@tldrack/schemas/lessons.ts';

import type { LessonsOutcome } from '../../src/agent-rack/lessons-client.ts';
import {
    FAILED_WORDS,
    STANDING_WORDS,
    came_back_text,
    can_apply,
    decisions_for,
    entry_text,
    form_link,
    form_reason,
    form_words,
    in_order,
    lesson_uses,
    make_applied_by,
    make_decision,
    make_keep,
    make_preview,
    make_reflect,
    make_reflect_all,
    match_text,
    older_reports_text,
    outcome_for,
    outcome_text,
    press_text,
    preview_text,
    recurring_text,
    reflect_all_text,
    reflect_cost,
    run_reading,
    scope_of,
    scope_text,
    standing_text,
    unassigned_text,
} from '../../src/agent-rack/lessons-view.ts';
import { DRAFT, HISTORY, KEPT, WAITING_RUN, reply, step } from '../lessons-exchange.ts';

const NOW = 1_770_000_000;
const DAY = 24 * 60 * 60;

test('every standing has a word of its own', () => {
    const said = Object.values(STANDING_WORDS);
    assert.equal(said.length, LESSON_STANDINGS.length);
    assert.equal(new Set(said).size, said.length);
    assert.ok(said.every(Boolean));
});

describe('a run', () => {
    const reading = (note: string) => run_reading({ reflection: reply<LessonReflection>(note) });

    test('is said by its newest attempt', () => {
        assert.deepEqual(run_reading({ reflection: null }), { tone: 'waiting', text: 'Not read yet', fix: null });
        const { run } = reply<{ run: LessonRun }>('The operator presses REFLECT: the first');
        assert.deepEqual(run_reading(run), { tone: 'running', text: 'Queued: one is read at a time', fix: null });
        const read = { ...run, reflection: { ...run.reflection!, sent_at: run.reflection!.started_at } };
        assert.equal(run_reading(read).text, 'Being read…');
        assert.equal(run_reading({ ...read, session: 'vc-3' }).text, 'Being read in vc-3');
        assert.deepEqual(reading('It drafts a lesson'), { tone: 'read', text: 'Gave the lesson L-00000001', fix: null });
        assert.equal(reading('It names the known lesson').text, 'Showed the lesson L-00000001 again');
        assert.match(reading('The model says why').text, /nothing new/);
        assert.match(reading('No call was made').text, /no session was started/);
        assert.deepEqual([reading('There is no login').tone, reading('There is no login').fix], ['failed', 'Then press REFLECT again.']);
    });

    test('one that reached its cap reads as stopped, with what it used, not as a failure', () => {
        const attempt = reply<LessonReflection>('It is stopped at its cap');
        const { tone, text } = run_reading({ reflection: attempt });
        assert.equal(tone, 'stopped');
        assert.match(text, /^Stopped: it reached its cap, which says nothing about what it read\. Used /);
        assert.ok(text.includes(`$${attempt.usage!.list_usd!.toFixed(2)} at list price`), text);
        assert.match(run_reading({ reflection: { ...attempt, usage: null } }).text, /Used unknown/);
    });

    test('every failure says why, and what to do about it', () => {
        const reasons = Object.keys(LESSON_FAILED_REASONS) as LessonFailedReason[];
        assert.deepEqual(Object.keys(FAILED_WORDS).sort(), [...reasons].sort());
        assert.equal(new Set(reasons.map((reason) => FAILED_WORDS[reason].why)).size, reasons.length);
        for (const reason of reasons) assert.match(FAILED_WORDS[reason].fix, /REFLECT|Nothing to do/, reason);
        assert.match(FAILED_WORDS.client_version.why, /tldrack review prove/);
        assert.match(FAILED_WORDS.no_login.why, /tldrack review login/);
    });

    test('REFLECT names the rev that was read; REFLECT ALL takes what can start and counts the sessions', () => {
        assert.deepEqual(make_reflect(WAITING_RUN), { action: 'reflect', run: WAITING_RUN.run, if_rev: 0 });
        const { runs } = reply<{ runs: LessonRun[] }>('The newest two runs');
        const read = reply<{ runs: LessonRun[] }>('The last run').runs;
        assert.deepEqual(make_reflect_all([...runs, ...read]), { runs: runs.map(({ run }) => ({ run, if_rev: 0 })), sessions: 1 });
    });
});

describe('what a press starts', () => {
    test('one run is one session, and one with nothing on record is none', () => {
        assert.equal(reflect_cost({ friction: true }), 'Starts one session, on your plan');
        assert.match(reflect_cost({ friction: false }), /starts no session$/);
    });

    test('REFLECT ALL counts them, and never names more runs than one press takes', () => {
        const runs = Array.from({ length: LESSONS_PAGE_MAX + 5 }, () => WAITING_RUN);
        const all = make_reflect_all(runs);
        assert.equal(all.runs.length, LESSONS_PAGE_MAX);
        assert.match(reflect_all_text(all, true), /100 runs: 100 sessions on your plan, one after another\. Older runs are not among them\.$/);
        assert.equal(reflect_all_text({ runs: all.runs.slice(0, 2), sessions: 0 }, false), 'Press again to read 2 runs: no session.');
        assert.match(reflect_all_text({ runs: all.runs.slice(0, 2), sessions: 1 }, false), /2 runs: 1 session, on your plan\.$/);
    });
});

describe('a lesson', () => {
    test('a kept one says how long it has left, and the date makes it expired', () => {
        const at = (left: number) => standing_text({ state: 'kept', expires_at: NOW + left }, NOW);
        assert.equal(at(LESSON_KEEP_SECONDS), 'Kept · 60 days left');
        assert.equal(at(DAY), 'Kept · 1 day left');
        assert.equal(at(1), 'Kept · under a day left');
        assert.equal(at(0), 'Expired');
        assert.equal(standing_text(DRAFT, NOW), 'Draft');
    });

    test('a decision is offered where it applies', () => {
        assert.deepEqual(decisions_for('draft'), ['keep', 'drop']);
        assert.deepEqual(decisions_for('kept'), ['renew', 'retire']);
        assert.deepEqual(decisions_for('paused'), ['keep', 'retire']);
        assert.deepEqual([...decisions_for('dropped'), ...decisions_for('retired')], []);
    });

    test('its history, a match and a preview are said in words', () => {
        assert.equal(scope_text({ paths: ['store/**'], terms: ['column'] }), 'store/** · says “column”');
        const said = HISTORY.map(entry_text);
        assert.equal(said.at(-1), 'Drafted');
        assert.ok(said.includes('Draft → Kept'));
        assert.ok(said.includes('Renewed'));
        assert.ok(said.includes('Reported wrong by R0414-1a1a S1'));
        const by = { lineage: 'a0a0a0a0-0000-4000-8000-000000000001', name: 'sample-1' };
        assert.equal(entry_text({ kind: 'claimed', rev: 3, at: 5, by, link: 'https://github.com/sample-org/recipe-box/pull/31' }), 'Pull request opened');
        const match = { paths: [{ glob: 'store/**', path: 'store/schema.sql' }], terms: ['column'] };
        assert.equal(match_text(match), 'store/** fits store/schema.sql · says “column”');
        assert.deepEqual(preview_text({ steps: 3, matched: 1 }), { text: 'Fits 1 of 3 past steps', broad: false });
        const wide = preview_text(reply<LessonPreviewReply>('A wider scope'));
        assert.deepEqual([wide.broad, wide.text], [true, 'Fits 3 of 4 past steps. That is over a third: narrow it']);
        assert.equal(preview_text({ steps: 0, matched: 0 }).broad, false);
    });
});

describe('what became code, and what keeps recurring', () => {
    const LINK = 'https://github.com/example/shop/pull/7';
    const kept = (seq: number, more: Partial<LessonRecord> = {}): LessonRecord => ({
        ...KEPT, id: `L-${seq.toString(16).padStart(8, '0')}`, seq, again: 0, runs: 0, claim: null, applied: null, came_back: null, ...more,
    });
    const applied = (seq: number, at: number, more: Partial<LessonRecord> = {}) => kept(seq, { state: 'retired', applied: { link: LINK, at }, ...more });
    const seqs = (lessons: LessonRecord[]) => lessons.map(({ seq }) => seq);

    test('one that came back is on top, then what keeps recurring in the most runs, then the newest', () => {
        const back = applied(1, 50, { again: 1, came_back: { runs: 1, run: 'R0502-0b02', at: 60 } });
        const store = [kept(9), kept(8, { runs: 3 }), kept(7, { again: 2 }), kept(6, { runs: 5 }), kept(5, { runs: 3, again: 1 }), kept(4, { runs: 2, again: 1 }), kept(3, { state: 'dropped', runs: 9 }), back];
        assert.deepEqual(seqs(in_order(store)), [1, 6, 5, 8, 7, 9, 4, 3]);
        assert.deepEqual(seqs(in_order([applied(3, 10), applied(2, 30), back])), [1, 2, 3]);
        assert.deepEqual(seqs(in_order([])), []);
    });

    test('it says in how many runs, and nothing for one that does not recur, is over, or whose bridge does not count', () => {
        assert.equal(recurring_text(kept(1, { runs: 5, again: 2 })), 'Keeps recurring: in 5 runs, taught again by 2 later runs');
        assert.equal(recurring_text(kept(1, { runs: 3 })), 'Keeps recurring: in 3 runs');
        assert.equal(recurring_text(kept(1, { runs: undefined, again: 2 })), 'Keeps recurring: taught again by 2 later runs');
        for (const lesson of [kept(1, { runs: 2, again: 1 }), kept(1, { state: 'dropped', runs: 9 }), applied(1, 5, { runs: 9 })]) assert.equal(recurring_text(lesson), null);
    });

    test('one that came back names the newest run that taught it again', () => {
        const ago = (at: number) => `${at} s ago`;
        assert.equal(came_back_text({ came_back: { runs: 1, run: 'R0502-0b02', at: 6 } }, ago), 'R0502-0b02 taught it again, 6 s ago.');
        assert.equal(came_back_text({ came_back: { runs: 3, run: 'R0502-0b02', at: 6 } }, ago), '3 later runs taught it again, the newest R0502-0b02, 6 s ago.');
        for (const came_back of [null, undefined]) assert.equal(came_back_text({ came_back }, ago), null);
    });

    test('a problem counts as a run does: in what recurs, in what came back and in the order', () => {
        const ago = (at: number) => `${at} s ago`;
        const by = (problems: number, at = 6) => ({ problems, problem: 'f-0123456789ab', at });
        assert.equal(recurring_text(kept(1, { runs: 0, again_problems: by(2) })), 'Keeps recurring: taught again by 2 reported problems');
        assert.equal(
            recurring_text(kept(1, { runs: 3, again: 1, again_problems: by(1) })),
            'Keeps recurring: in 3 runs, taught again by 1 later run and 1 reported problem'
        );
        assert.equal(came_back_text({ came_back_problems: by(1) }, ago), 'Its problem was reported again, 6 s ago.');
        assert.equal(
            came_back_text({ came_back: { runs: 1, run: 'R0502-0b02', at: 6 }, came_back_problems: by(2, 9) }, ago),
            'R0502-0b02 taught it again, 6 s ago. 2 of its problems were reported again, 9 s ago.'
        );
        const store = [applied(1, 40), applied(2, 30, { came_back_problems: by(1, 50) }), applied(3, 20, { came_back: { runs: 1, run: 'R0502-0b02', at: 60 }, again: 1 })];
        assert.deepEqual(seqs(in_order(store)), [3, 2, 1]);
    });

    test('one that became code is called fixed, never retired', () => {
        const lesson = applied(1, 5);
        assert.equal(standing_text(lesson, NOW), 'Fixed');
        assert.equal(standing_text({ ...lesson, applied: null }, NOW), 'Retired');
        assert.equal(entry_text({ kind: 'decided', rev: 3, at: 5, decision: 'applied', from: 'paused', to: 'retired', reason: null, words: null, expires_at: 9, link: LINK }), 'Paused → Fixed');
        const by = { lineage: 'a0a0a0a0-0000-4000-8000-000000000001', name: 'sample-1' };
        assert.equal(entry_text({ kind: 'decided', rev: 2, at: 5, decision: 'applied', from: 'draft', to: 'retired', reason: 'Seen.', words: null, expires_at: 5, link: LINK, by }), 'Draft → Fixed, says sample-1');
        const sent = { action: 'applied', id: lesson.id, if_rev: 2, link: LINK } as const;
        assert.equal(outcome_text({ sent, status: 'done', current: { kind: 'lesson', lesson }, replayed: false }), 'Fixed.');
    });
});

describe('deciding', () => {
    const { cue, lesson, scope } = DRAFT;
    const as_is = { cue, lesson, scope };

    test('KEEP sends only what differs, so a draft that needs no edit is one press', () => {
        const kept = { action: 'keep', id: DRAFT.id, if_rev: DRAFT.rev };
        assert.deepEqual(make_keep(DRAFT, as_is), { ok: true, action: kept });
        assert.deepEqual(make_keep(DRAFT, { ...as_is, cue: ` ${cue} `, lesson: 'Search first.' }), { ok: true, action: { ...kept, lesson: 'Search first.' } });
        assert.deepEqual(make_keep(DRAFT, { ...as_is, scope: { paths: [' store/** ', ''], terms: [] } }), {
            ok: true,
            action: { ...kept, scope: { paths: ['store/**'], terms: [] } },
        });
    });

    test('an edit that cannot be kept says which part and why', () => {
        const error = (edit: Partial<typeof as_is>): string => {
            const made = make_keep(DRAFT, { ...as_is, ...edit });
            assert.equal(made.ok, false, JSON.stringify(edit));
            return made.ok ? '' : made.error;
        };
        assert.match(error({ cue: '  ' }), /Write a cue/);
        assert.match(error({ lesson: 'x'.repeat(LESSON_DRAFT_MAX - 1) }), /at most 400 characters together/);
        assert.match(error({ lesson: 'one\ntwo' }), /The lesson must be one line/);
        assert.match(error({ cue: 'one\u2028two' }), /The cue must be one line/);
        for (const bad of [{ paths: [], terms: [] }, { paths: ['/etc/**'], terms: [] }, { paths: [], terms: ['a', 'a'] }]) assert.match(error({ scope: bad }), /scope needs/);
    });

    test('a scope is tried as it was typed, and named, so its answer cannot be taken for another', () => {
        const typed_scope = scope_of(' store/** \n\n', 'column\n view ');
        assert.deepEqual(typed_scope, { paths: ['store/**'], terms: ['column', 'view'] });
        assert.deepEqual(make_preview(typed_scope), { ok: true, command: { do: 'preview', scope: typed_scope } });
        assert.equal(make_preview(scope_of('', '')).ok, false);
        assert.equal(make_preview(scope_of('~/notes', '')).ok, false);
    });

    test('the other decisions take a reason or none', () => {
        const head = { action: 'drop', id: DRAFT.id, if_rev: 1 };
        assert.deepEqual(make_decision(DRAFT, 'drop', ' \n'), { ok: true, action: head });
        assert.deepEqual(make_decision(DRAFT, 'drop', ' Too narrow. '), { ok: true, action: { ...head, reason: 'Too narrow.' } });
        assert.equal(make_decision(DRAFT, 'drop', 'x'.repeat(LESSON_TEXT_MAX + 1)).ok, false);
    });
});

describe('ALREADY FIXED', () => {
    const link = 'https://github.com/example/shop/pull/12';

    test('names the change, at the rev that was read, and takes a plain https link alone', () => {
        const action = { action: 'applied', id: KEPT.id, if_rev: KEPT.rev, link };
        assert.deepEqual(make_applied_by(KEPT, ` ${link}\n`), { ok: true, action });
        for (const not_one of ['', 'pull 12', 'http://github.com/example/shop/pull/12', 'javascript:alert(1)']) {
            const made = make_applied_by(KEPT, not_one);
            assert.ok(!made.ok, not_one);
            assert.match(made.error, /plain https link/);
        }
    });

    test('can be said of advice, and again only of a lesson that came back', () => {
        assert.equal(can_apply(KEPT), true);
        const applied: LessonRecord = { ...KEPT, state: 'retired' };
        assert.equal(can_apply(applied), false);
        assert.equal(can_apply({ ...applied, back: 'applied_came_back' }), true);
    });

    test('a link that was not recorded stays in the form, for its own lesson alone', () => {
        const sent: LessonAction = { action: 'applied', id: KEPT.id, if_rev: KEPT.rev, link };
        const lost: LessonsOutcome = { sent, status: 'unknown', error: 'no answer' };
        assert.equal(form_link(KEPT, lost), link);
        assert.equal(form_link({ id: 'L-0000eeee' }, lost), '');
        assert.equal(form_link(KEPT, { sent, status: 'done', current: { kind: 'lesson', lesson: KEPT }, replayed: false }), '');
        const drop: LessonAction = { action: 'drop', id: KEPT.id, if_rev: KEPT.rev, reason: link };
        assert.equal(form_link(KEPT, { sent: drop, status: 'refused', error: 'no' }), '', 'a reason is no link');
    });
});

describe('where a lesson went', () => {
    const WHOLE = reply<LessonDetailReply>('The lesson with its whole history');
    const id = WHOLE.lesson!.id;
    const { assignments } = WHOLE;
    const heads = (steps: Parameters<typeof lesson_uses>[1]) => lesson_uses(id, steps, []).map(({ heading }) => heading);

    test('no use is no group, and an arm with no step is not drawn', () => {
        assert.deepEqual(heads({ assignments: [], given: 0, held_out: 0 }), []);
        const given = assignments.filter(({ arm }) => arm === 'given');
        assert.deepEqual(heads({ assignments: given, given: 2, held_out: 0 }), ['GIVEN TO 2 STEPS']);
    });

    test('both arms: each step with the rev it was given, what matched, and its own wrong reports', () => {
        const [given, held_out] = lesson_uses(id, WHOLE, WHOLE.history);
        assert.deepEqual([given!.heading, held_out!.heading], ['GIVEN TO 2 STEPS', 'HELD BACK FROM 1 STEP, TO COMPARE']);
        const said = (group: typeof given) => group!.uses.map(({ step, rev, why, reports }) => [`${step.run} ${step.step}`, rev, why, reports]);
        assert.deepEqual(said(given), [
            ['R0415-1b1b S1', 4, 'store/*.py fits store/shelf.py', [9, 7]],
            ['R0414-1a1a S1', 2, 'store/**/*.sql fits store/menu.sql · says “view”', [6, 3]],
        ]);
        assert.deepEqual(said(held_out), [['R0414-1a1a S2', 2, 'says “rename column” · says “view”', []]]);
    });

    test('a step that was given two lessons says what matched this one', () => {
        const [first] = assignments;
        const other = { id: 'L-0000eeee', rev: 7, match: { paths: [], terms: ['other'] } };
        const [group] = lesson_uses(id, { assignments: [{ ...first!, lessons: [other, ...first!.lessons] }], given: 1, held_out: 0 }, []);
        assert.deepEqual([group!.uses[0]!.rev, group!.uses[0]!.why], [4, 'store/*.py fits store/shelf.py']);
    });

    test('more steps than are listed, and reports that are not read yet, are said', () => {
        assert.deepEqual(heads({ assignments, given: 60, held_out: 1 }), ['GIVEN TO 60 STEPS · THE NEWEST 2', 'HELD BACK FROM 1 STEP, TO COMPARE']);
        assert.equal(older_reports_text(WHOLE.lesson!, WHOLE.history), null);
        assert.match(older_reports_text(WHOLE.lesson!, WHOLE.history.slice(0, 1))!, /^3 older wrong reports not read yet/);
    });

    test('steps with no choice of lessons are counted, and nothing is said of none or of not known', () => {
        assert.deepEqual([unassigned_text(undefined), unassigned_text(0)], [null, null]);
        assert.match(unassigned_text(1)!, /^1 step started .* No lesson lists it\.$/);
        assert.match(unassigned_text(3)!, /^3 steps started .* No lesson lists them\.$/);
    });
});

describe('what came of it', () => {
    const typed: LessonAction = { action: 'keep', id: DRAFT.id, if_rev: 1, cue: 'a step moves a column' };
    const stale: LessonsOutcome = { sent: typed, status: 'conflict', error: 'it has changed', current: { kind: 'lesson', lesson: KEPT } };

    test('after a stale rev the form shows the lesson as it stands, under what was typed', () => {
        const form = form_words(KEPT, stale);
        assert.deepEqual(form, { cue: 'a step moves a column', lesson: KEPT.lesson, scope: KEPT.scope });
        assert.notEqual(KEPT.lesson, DRAFT.lesson);
        // Pressed again, it is at the new rev and does not undo the edit made meanwhile.
        const paused: LessonRecord = { ...KEPT, state: 'paused' };
        assert.deepEqual(make_keep(paused, form), { ok: true, action: { ...typed, if_rev: KEPT.rev } });
        assert.match(outcome_text(stale), /what you typed is kept/);
    });

    test('what was typed is kept until it is recorded, and only for its own lesson', () => {
        const unknown: LessonsOutcome = { sent: typed, status: 'unknown', error: 'no answer' };
        assert.equal(form_words(DRAFT, unknown).cue, 'a step moves a column');
        assert.equal(form_words(DRAFT, null).cue, DRAFT.cue);
        assert.equal(form_words({ ...DRAFT, id: 'L-0000eeee' }, unknown).cue, DRAFT.cue);
        const done: LessonsOutcome = { sent: typed, status: 'done', current: { kind: 'lesson', lesson: KEPT }, replayed: false };
        assert.equal(form_words(KEPT, done).cue, KEPT.cue);
        const drop = step('DROP from a page').act!;
        assert.equal(form_reason(DRAFT, { sent: drop, status: 'refused', error: 'no' }), 'Too narrow');
        assert.equal(form_words(DRAFT, { sent: drop, status: 'refused', error: 'no' }).cue, DRAFT.cue);
        assert.equal(form_reason(DRAFT, stale), '');
    });

    test('an outcome is said on its own run or lesson; unknown is never said as done', () => {
        const run: LessonsOutcome = { sent: make_reflect(WAITING_RUN), status: 'done', current: { kind: 'run', run: WAITING_RUN }, replayed: true };
        const press = { total: 3, outcomes: [run, stale] };
        assert.equal(outcome_for(press, DRAFT.id), stale);
        assert.equal(outcome_for(press, WAITING_RUN.run), run);
        assert.equal(outcome_for(press, 'L-0000eeee'), null);
        assert.equal(outcome_for(null, DRAFT.id), null);
        assert.equal(outcome_text(run), 'It was pressed already.');
        assert.equal(outcome_text({ sent: typed, status: 'sending' }), 'Sending…');
        assert.equal(outcome_text({ sent: typed, status: 'done', current: { kind: 'lesson', lesson: KEPT }, replayed: false }), 'Kept.');
        assert.match(outcome_text({ sent: typed, status: 'unknown', error: 'no answer' }), /^Not confirmed/);
        assert.match(outcome_text({ sent: typed, status: 'refused', error: 'full' }), /^Not recorded: full/);
        assert.match(outcome_text({ sent: make_reflect(WAITING_RUN), status: 'conflict', error: '', current: { kind: 'run', run: WAITING_RUN } }), /^Not started/);
        assert.equal(press_text(press, true), '2 of 3 sent');
        assert.match(press_text(press, false)!, /the rest still wait/);
        assert.equal(press_text({ total: 1, outcomes: [run] }, false), null);
    });
});
