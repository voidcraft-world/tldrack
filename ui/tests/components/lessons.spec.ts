import { flushPromises, mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import {
    LESSON_DRAFT_MAX,
    type LessonAction,
    type LessonCounts,
    type LessonDetailReply,
    type LessonPreviewReply,
    type LessonRecord,
    type LessonReflection,
    type LessonRun,
    type LessonRunsReply,
} from '@tldrack/schemas/lessons.ts';
import LessonsBar from '../../src/agent-rack/LessonsBar.vue';
import {
    create_lessons_owner,
    type LessonsCommand,
    type LessonsCount,
    type LessonsDetail,
    type LessonsList,
    type LessonsOutcome,
    type LessonsPreview,
    type LessonsView,
} from '../../src/agent-rack/lessons-client.ts';
import { CAME_BACK, DRAFT_OF_A_PROBLEM, TAUGHT_AGAIN } from '../lesson-problems.ts';
import { DRAFT, KEPT, WAITING_RUN, reply } from '../lessons-exchange.ts';

const DAY = 24 * 60 * 60;
const now = () => Math.floor(Date.now() / 1000);
const DETAIL = reply<LessonDetailReply>('The draft, what its run tried');
const WHOLE = reply<LessonDetailReply>('The lesson with its whole history');
const OWN_FIT = reply<LessonPreviewReply>('Which past steps its own scope fits');
const WIDE_FIT = reply<LessonPreviewReply>('A wider scope');
const PAUSED = reply<LessonDetailReply>('The lesson with its whole history').history.flatMap((entry) => (entry.kind === 'reported' ? [entry] : []))[0]!;
const paused: LessonRecord = {
    ...KEPT,
    state: 'paused',
    rev: KEPT.rev + 1,
    reports: 1,
    wrong: { run: PAUSED.run, step: PAUSED.step, reason: PAUSED.reason, at: PAUSED.at },
};

const NONE: LessonCounts = { waiting: 0, oldest_waiting_at: null, drafts: 0, paused: 0, expired: 0 };
const ready = (counts: Partial<LessonCounts> = {}): LessonsCount => ({ status: 'ready', counts: { ...NONE, ...counts } });
const folded: LessonsView = { count: ready({ drafts: 1 }), list: null, press: null, busy: false };
const base_list: LessonsList = { tab: 'draft', status: 'ready', runs: [], lessons: [DRAFT], whole: true, more: false, more_loading: false, detail: null, comparison: null };
const listed = (list: Partial<LessonsList> = {}, more: Partial<LessonsView> = {}): LessonsView => ({ ...folded, list: { ...base_list, ...list }, ...more });
const base_detail: LessonsDetail = {
    id: DRAFT.id,
    status: 'ready',
    lesson: DRAFT,
    source: DETAIL.source,
    history: DETAIL.history,
    more: false,
    more_loading: false,
    steps: null,
    preview: { scope: DRAFT.scope, status: 'ready', reply: OWN_FIT },
};
const reading = (detail: Partial<LessonsDetail> = {}, more: Partial<LessonsView> = {}): LessonsView => listed({ detail: { ...base_detail, ...detail } }, more);
const outcome_of = (outcome: LessonsOutcome): Partial<LessonsView> => ({ press: { total: 1, outcomes: [outcome] }, busy: outcome.status === 'sending' });
const run_of = (n: number, more: Partial<LessonRun> = {}): LessonRun => ({ ...WAITING_RUN, run: `R0500-000${n}`, title: `Run ${n}`, ...more });

const bar = (lessons: LessonsView, more = {}) => mount(LessonsBar, { props: { lessons, ...more }, attachTo: document.body });
type Bar = ReturnType<typeof bar>;
const press = (view: Bar, text: string) => view.findAll('button').find((button) => button.text().toLowerCase() === text.toLowerCase())!.trigger('click');
const act = (view: Bar, name: string) => view.get(`[data-act="${name}"]`);
const sent = (view: Bar): LessonsCommand[] => (view.emitted('act') ?? []).map(([command]) => command as LessonsCommand);
const settle = () => new Promise((resolve) => setTimeout(resolve));
const focused = () => document.activeElement as HTMLElement;

// ── the head ────────────────────────────────────────────────────────────────

test('folded, it draws counts and no text; the nudge changes its colour and says why in words', async () => {
    const view = bar({ ...folded, count: ready({ waiting: 2, oldest_waiting_at: now() - DAY, drafts: 1 }) });
    const head = view.get('.lessons__head');
    expect(head.text()).toContain('LESSONS · 1 draft to decide · 2 runs to reflect on');
    expect(head.classes()).not.toContain('lessons__head--nudge');
    expect(view.text()).not.toContain(DRAFT.cue);
    await view.setProps({ lessons: { ...folded, count: ready({ waiting: 4, oldest_waiting_at: now() - 9 * DAY - 60 }) } });
    expect(head.text()).toContain('4 runs to reflect on · oldest 9 days');
    expect(head.classes()).toContain('lessons__head--nudge');
    await view.setProps({ lessons: { ...folded, count: ready({ waiting: 1, oldest_waiting_at: now() - 60, stopped: 1 }) } });
    expect(head.text()).toContain('1 run to reflect on · 1 stopped at its cap');
    for (const count of [{ status: 'loading' }, { status: 'missing' }, { status: 'failed', error: '9' }] as LessonsCount[]) {
        await view.setProps({ lessons: { ...folded, count } });
        expect(head.text()).not.toMatch(/\d/);
        expect(head.classes()).not.toContain('lessons__head--nudge');
    }
});

test('it opens on what waits for a decision, else on the runs, and folds again', async () => {
    const opens = async (count: LessonsCount) => {
        const view = bar({ ...folded, count });
        await view.get('.lessons__head').trigger('click');
        return sent(view);
    };
    expect(await opens(ready({ drafts: 1, paused: 1, waiting: 9, oldest_waiting_at: 1 }))).toEqual([{ do: 'open', tab: 'draft' }]);
    expect(await opens(ready({ paused: 1, expired: 1 }))).toEqual([{ do: 'open', tab: 'paused' }]);
    expect(await opens(ready({ expired: 1 }))).toEqual([{ do: 'open', tab: 'expired' }]);
    expect(await opens(ready({}))).toEqual([{ do: 'open', tab: 'waiting' }]);
    expect(await opens({ status: 'loading' })).toEqual([{ do: 'open', tab: 'waiting' }]);
    const view = bar(listed({ more: true }));
    await press(view, 'kept');
    await press(view, 'more');
    await view.get('.lessons__head').trigger('click');
    expect(sent(view)).toEqual([{ do: 'open', tab: 'kept' }, { do: 'more' }, { do: 'fold' }]);
    await view.setProps({ disabled: true });
    expect(view.findAll('button').every((button) => button.attributes('disabled') !== undefined)).toBe(true);
});

test('empty, reading, missing and failed say which they are, and a failure keeps the rows', async () => {
    const view = bar(listed({ lessons: [] }));
    expect(view.text()).toContain('No draft waits for a decision.');
    await view.setProps({ lessons: listed({ tab: 'kept', lessons: [] }) });
    expect(view.text()).toContain('No kept lessons.');
    await view.setProps({ lessons: listed({ status: 'missing', lessons: [] }) });
    expect(view.text()).toContain('no lessons route');
    expect(view.text()).not.toContain('No draft');
    await view.setProps({ lessons: listed({ status: 'loading', lessons: [] }) });
    expect(view.text()).toContain('reading…');
    await view.setProps({ lessons: listed({ status: 'failed', error: 'Offline' }) });
    expect(view.get('[role=status]').text()).toContain('Offline');
    expect(view.findAll('.lessons__open')).toHaveLength(1);
});

// ── runs ────────────────────────────────────────────────────────────────────

test('a waiting run says when it ended and what a press starts, and REFLECT sends the rev that was read', async () => {
    const quiet = run_of(2, { friction: false });
    const view = bar(listed({ tab: 'waiting', lessons: [], runs: [run_of(1, { ended_at: now() - 2 * DAY }), quiet] }));
    const [first, second] = view.findAll('[data-run]');
    expect(first!.text()).toContain('Run 1');
    expect(first!.text()).toContain('ended 2d');
    expect(first!.text()).toContain('Starts one session, on your plan');
    expect(second!.text()).toContain('starts no session');
    await first!.get('[data-act=reflect]').trigger('click');
    const action: LessonAction = { action: 'reflect', run: 'R0500-0001', if_rev: 0 };
    expect(sent(view)).toEqual([{ do: 'send', action }]);

    // While it is out nothing else can be pressed, and what came of it takes the focus.
    await view.setProps({ lessons: listed({ tab: 'waiting', lessons: [], runs: [quiet] }, outcome_of({ sent: action, status: 'sending' })) });
    expect(view.get('[data-act=reflect]').attributes('disabled')).toBeDefined();
    const started: LessonsOutcome = { sent: action, status: 'done', current: { kind: 'run', run: { ...run_of(1), rev: 1 } }, replayed: false };
    await view.setProps({ lessons: listed({ tab: 'waiting', lessons: [], runs: [quiet] }, outcome_of(started)) });
    await settle();
    expect(focused().className).toContain('lessons__said');
    expect(focused().textContent).toContain('Run 1: Pressed.');
    await press(view, 'see how it goes');
    expect(sent(view).at(-1)).toEqual({ do: 'open', tab: 'runs' });
    await view.setProps({ lessons: listed({ tab: 'waiting', lessons: [], runs: [quiet] }, outcome_of({ sent: action, status: 'unknown', error: 'no answer' })) });
    expect(view.get('.lessons__said').text()).toContain('R0500-0001: Not confirmed: no answer');
});

test('REFLECT ALL shows how many sessions it starts, and only the second press sends', async () => {
    const runs = [run_of(3), run_of(2), run_of(1, { friction: false })];
    const waiting = (more: Partial<LessonsList> = {}) => listed({ tab: 'waiting', lessons: [], runs, ...more });
    const view = bar(waiting({ more: true }));
    const all = act(view, 'reflect_all');
    await all.trigger('click');
    expect(sent(view)).toEqual([]);
    const cost = view.get('.lessons__cost');
    expect(cost.text()).toBe('Press again to read 3 runs: 2 sessions on your plan, one after another. Older runs are not among them.');
    // What was counted changed, so the next press is a first one again.
    await view.setProps({ lessons: waiting({ runs: [run_of(4), ...runs] }) });
    expect(cost.text()).toBe('');
    await all.trigger('click');
    expect(cost.text()).toContain('4 runs: 3 sessions');
    await all.trigger('blur');
    expect(cost.text()).toBe('');
    await all.trigger('click');
    await all.trigger('click');
    expect(sent(view)).toEqual([{ do: 'reflect_all', runs: [4, 3, 2, 1].map((n) => ({ run: `R0500-000${n}`, if_rev: 0 })) }]);

    const reflect = (n: number): LessonAction => ({ action: 'reflect', run: `R0500-000${n}`, if_rev: 0 });
    const outcomes: LessonsOutcome[] = [
        { sent: reflect(4), status: 'done', current: { kind: 'run', run: run_of(4) }, replayed: false },
        { sent: reflect(3), status: 'refused', code: 'full', error: 'the store is full' },
    ];
    await view.setProps({ lessons: { ...waiting(), press: { total: 4, outcomes } } });
    const said = view.get('.lessons__said').text();
    expect(said).toContain('2 of 4 sent. It stopped there: the rest still wait');
    expect(said).toContain('Run 3: Not recorded: the store is full');
    expect(said).not.toContain('Run 4');
    await view.setProps({ lessons: waiting({ runs: [run_of(1)] }) });
    expect(view.find('[data-act=reflect_all]').exists()).toBe(false);
});

test('a run that failed says why and what fixes it; one at its cap is stopped, not failed; a read one opens its lesson', async () => {
    const after = (note: string, n: number): LessonRun => {
        const reflection = { ...reply<LessonReflection>(note), run: `R0500-000${n}` };
        return run_of(n, { rev: reflection.attempt, reflection });
    };
    const canary = after('There is no login', 5);
    const runs = [
        { ...canary, reflection: { ...canary.reflection!, reason: 'canary_failed' as const } },
        after('It is stopped at its cap', 4),
        after('It drafts a lesson', 3),
        after('The model says why there is nothing new', 2),
        after('There is no packet of it', 1),
    ];
    const view = bar(listed({ tab: 'runs', lessons: [], runs }));
    const [failed, stopped, read, nothing, no_packet] = view.findAll('[data-run]');
    expect(failed!.get('.lessons__reading--failed').text()).toContain('Not read');
    expect(failed!.text()).toContain('tldrack review prove');
    expect(stopped!.find('.lessons__reading--failed').exists()).toBe(false);
    expect(stopped!.get('.lessons__reading--stopped').text()).toMatch(/Stopped: it reached its cap.*\$2\.01 at list price/);
    for (const row of [failed!, stopped!]) expect(row.find('[data-act=reflect]').exists()).toBe(true);
    expect(read!.text()).toContain('$0.42 at list price');
    expect(nothing!.text()).toContain(runs[3]!.reflection!.said!);
    expect(no_packet!.find('[data-act=reflect]').exists()).toBe(false);
    await read!.get('[data-lesson]').trigger('click');
    expect(sent(view)).toEqual([{ do: 'read', id: DRAFT.id }]);
});

// ── a lesson ────────────────────────────────────────────────────────────────

test('a draft is read with what was tried, each verdict and each cited text, and focus follows in and back out', async () => {
    const view = bar(listed());
    await view.get('.lessons__open').trigger('click');
    expect(sent(view)).toEqual([{ do: 'read', id: DRAFT.id }]);
    // Until its evidence is there, nothing can be decided about it.
    await view.setProps({ lessons: reading({ status: 'loading', source: null, history: [], preview: null }) });
    await settle();
    expect(focused().className).toContain('lessons__title');
    expect(act(view, 'keep').attributes('disabled')).toBeDefined();
    expect(sent(view)).toHaveLength(1);

    await view.setProps({ lessons: reading({ preview: null }) });
    expect(sent(view).at(-1)).toEqual({ do: 'preview', scope: DRAFT.scope });
    await view.setProps({ lessons: reading({ more: true }) });
    expect(sent(view)).toHaveLength(2);
    const text = view.get('.lessons__detail').text();
    for (const part of [DRAFT.cue, DRAFT.lesson, DRAFT.why, 'Medium confidence', 'Fits 2 of 4 past steps', 'store/**/*.sql fits store/schema.sql']) expect(text).toContain(part);
    for (const row of DETAIL.source!.tried) for (const part of [row.what, row.why]) expect(text).toContain(part);
    expect(view.get('.lessons__verdict--hurt').text()).toBe('Hurt');
    const cited = view.findAll('.lessons__cited');
    expect(cited.map((one) => one.text())).toEqual(DETAIL.source!.cited.map((one) => one.text));
    await press(view, 'older history');
    await press(view, '← list');
    expect(sent(view).slice(2)).toEqual([{ do: 'more_history' }, { do: 'unread' }]);
    await view.setProps({ lessons: listed() });
    await settle();
    expect(focused().dataset.lesson).toBe(DRAFT.id);

    await view.setProps({ lessons: reading({ status: 'gone', lesson: null, source: null }) });
    expect(view.text()).toContain('not in the store');
    await view.setProps({ lessons: reading({ status: 'failed', error: 'Offline', lesson: null, source: null }) });
    expect(view.text()).toContain('Offline');
    await view.setProps({ lessons: reading({ status: 'failed', error: 'Offline', source: null, history: [] }) });
    expect(view.text()).toContain('Its evidence was not read.');
});

test('a draft that needs no edit is kept with one press', async () => {
    const view = bar(reading());
    await act(view, 'keep').trigger('click');
    const action: LessonAction = { action: 'keep', id: DRAFT.id, if_rev: DRAFT.rev };
    expect(sent(view)).toEqual([{ do: 'send', action }]);
    await view.setProps({ lessons: reading({}, outcome_of({ sent: action, status: 'sending' })) });
    expect(act(view, 'keep').attributes('disabled')).toBeDefined();
    const done = outcome_of({ sent: action, status: 'done', current: { kind: 'lesson', lesson: KEPT }, replayed: false });
    await view.setProps({ lessons: reading({ lesson: KEPT }, done) });
    await settle();
    expect(focused().textContent).toContain('Recorded: Kept.');
    // Its own press moved the rev, so nothing asks the operator to read it again.
    expect(view.find('[data-act=accept]').exists()).toBe(false);
    expect(view.findAll('[data-act]').map((one) => one.attributes('data-act'))).toEqual(['renew', 'retire']);
});

test('EDIT opens the cue, the lesson and the scope, tries the scope, warns when it is too wide and sends only what changed', async () => {
    const view = bar(reading());
    await act(view, 'edit').trigger('click');
    await settle();
    const [cue, lesson, paths, terms] = view.findAll('textarea');
    expect(focused()).toBe(cue!.element);
    expect([cue, lesson, paths, terms].map((one) => one!.element.value)).toEqual([DRAFT.cue, DRAFT.lesson, DRAFT.scope.paths.join('\n'), DRAFT.scope.terms.join('\n')]);
    await paths!.setValue(' store/** \npages/*.html\n');
    await terms!.setValue('');
    expect(view.get('.lessons__fits').text()).toContain('Not tried on past steps yet');
    await press(view, 'try scope');
    const scope = { paths: ['store/**', 'pages/*.html'], terms: [] };
    expect(sent(view).at(-1)).toEqual({ do: 'preview', scope });
    const answered = (preview: LessonsPreview) => view.setProps({ lessons: reading({ preview }) });
    await answered({ scope, status: 'loading' });
    expect(view.get('.lessons__fits').text()).toContain('Trying');
    await answered({ scope, status: 'failed', error: 'Offline' });
    expect(view.get('.lessons__fits').text()).toContain('Offline');
    await answered({ scope, status: 'ready', reply: WIDE_FIT });
    expect(view.get('.lessons__fits').text()).toContain('over a third');
    expect(view.get('.lessons__fits').classes()).toContain('lessons__note--warn');
    // A poll that lands meanwhile takes nothing that was typed.
    expect(paths!.element.value).toBe(' store/** \npages/*.html\n');

    await lesson!.setValue('x'.repeat(LESSON_DRAFT_MAX));
    await view.get('form').trigger('submit');
    expect(view.get('[role=alert]').text()).toContain('at most 400 characters');
    await lesson!.setValue(DRAFT.lesson);
    await paths!.setValue('/etc/**');
    await press(view, 'try scope');
    expect(view.get('[role=alert]').text()).toContain('A path is a glob');
    const before = sent(view).length;
    await paths!.setValue('store/**\npages/*.html');
    await view.get('form').trigger('submit');
    expect(sent(view).slice(before)).toEqual([{ do: 'send', action: { action: 'keep', id: DRAFT.id, if_rev: DRAFT.rev, scope } }]);
    expect(view.find('[role=alert]').exists()).toBe(false);
});

test('a lesson that changed while it was edited stops the form, keeps what was typed and undoes nothing else', async () => {
    const view = bar(reading());
    await act(view, 'edit').trigger('click');
    await view.findAll('textarea')[0]!.setValue('a step moves a column');
    await view.get('form').trigger('submit');
    const action = (sent(view).at(-1) as { action: LessonAction }).action;
    const refused = outcome_of({ sent: action, status: 'conflict', error: 'it has changed', current: { kind: 'lesson', lesson: paused } });
    await view.setProps({ lessons: reading({ lesson: paused }, refused) });
    await settle();
    expect(focused().textContent).toContain('what you typed is kept');
    expect(view.text()).toContain('changed while you were reading it');
    expect(view.text()).toContain(paused.wrong!.reason);
    const [cue, lesson] = view.findAll('textarea');
    expect([cue!.element.value, lesson!.element.value]).toEqual(['a step moves a column', paused.lesson]);
    expect(paused.lesson).not.toBe(DRAFT.lesson);
    const before = sent(view).length;
    await view.get('form').trigger('submit');
    expect(sent(view)).toHaveLength(before);
    await act(view, 'accept').trigger('click');
    await view.setProps({ lessons: reading({ lesson: paused }) });
    await view.get('form').trigger('submit');
    expect(sent(view).at(-1)).toEqual({ do: 'send', action: { action: 'keep', id: DRAFT.id, if_rev: paused.rev, cue: 'a step moves a column' } });

    // Dropped in another window: KEEP is not a decision about it any more.
    await view.setProps({ lessons: reading({ lesson: { ...DRAFT, state: 'dropped', rev: paused.rev } }) });
    expect(view.get('form').text()).toContain('does not apply');
    expect(view.get('form [type=submit]').attributes('disabled')).toBeDefined();
});

test('a one-press KEEP waits too when the lesson moved under it, and no answer is never said as kept', async () => {
    const view = bar(reading({ lesson: paused }));
    await view.setProps({ lessons: reading({ lesson: { ...paused, rev: paused.rev + 1, reports: 2 } }) });
    await act(view, 'keep').trigger('click');
    expect(sent(view).filter((command) => command.do === 'send')).toEqual([]);
    await act(view, 'accept').trigger('click');
    await act(view, 'keep').trigger('click');
    const action: LessonAction = { action: 'keep', id: DRAFT.id, if_rev: paused.rev + 1 };
    expect(sent(view).at(-1)).toEqual({ do: 'send', action });
    await view.setProps({ lessons: reading({ lesson: { ...paused, rev: paused.rev + 1, reports: 2 } }, outcome_of({ sent: action, status: 'unknown', error: 'no answer' })) });
    expect(view.get('.lessons__said').text()).toBe('Not confirmed: no answer');
});

test('DROP and RETIRE ask once more with an optional reason, Esc goes back, and RENEW is one press', async () => {
    const view = bar(reading());
    await act(view, 'drop').trigger('click');
    await settle();
    expect(focused().tagName).toBe('TEXTAREA');
    expect(sent(view)).toEqual([{ do: 'clear' }]);
    await view.get('form').trigger('keydown', { key: 'Escape' });
    await settle();
    expect(focused().dataset.act).toBe('drop');
    await act(view, 'drop').trigger('click');
    await view.get('form').trigger('submit');
    const drop = { action: 'drop', id: DRAFT.id, if_rev: 1 } as const;
    expect(sent(view).at(-1)).toEqual({ do: 'send', action: drop });
    await view.get('textarea').setValue(' Too narrow. ');
    await view.get('form').trigger('submit');
    expect(sent(view).at(-1)).toEqual({ do: 'send', action: { ...drop, reason: 'Too narrow.' } });
    // Sent, refused and put away: the reason is there when the form opens again.
    await press(view, 'cancel');
    await view.setProps({ lessons: reading({}, outcome_of({ sent: { ...drop, reason: 'Too narrow.' }, status: 'refused', error: 'full' })) });
    await act(view, 'drop').trigger('click');
    expect(view.get('textarea').element.value).toBe('Too narrow.');

    const kept = bar(reading({ lesson: { ...KEPT, expires_at: now() - 5 } }));
    expect(kept.get('.lessons__title').text()).toContain('Expired');
    await act(kept, 'renew').trigger('click');
    expect(sent(kept)).toEqual([{ do: 'send', action: { action: 'renew', id: DRAFT.id, if_rev: KEPT.rev } }]);
    await act(kept, 'retire').trigger('click');
    await kept.get('form').trigger('submit');
    expect(sent(kept).at(-1)).toEqual({ do: 'send', action: { action: 'retire', id: DRAFT.id, if_rev: KEPT.rev } });
});

test('a paused lesson shows the worker’s reason above KEEP', () => {
    const view = bar(reading({ lesson: paused, history: WHOLE.history }));
    const html = view.html();
    expect(view.get('.lessons__wrong').text()).toContain(paused.wrong!.reason);
    expect(view.get('.lessons__wrong').text()).toContain(`${paused.wrong!.run} ${paused.wrong!.step}`);
    expect(html.indexOf('lessons__wrong')).toBeLessThan(html.indexOf('data-act="keep"'));
    expect(view.findAll('.lessons__detail ol > li')).toHaveLength(WHOLE.history.length);
});

test('a kept lesson lists the steps that got it and those held back, with why, whether the brief was read, and each wrong report', async () => {
    const { assignments, given, held_out, history } = WHOLE;
    const kept = { ...KEPT, reports: WHOLE.lesson!.reports, wrong: WHOLE.lesson!.wrong, rev: WHOLE.lesson!.rev };
    const steps = { assignments: [{ ...assignments[0]!, read_at: null }, ...assignments.slice(1)], given, held_out };
    // Its runs are on no page of runs: they ended long ago, and a row needs nothing of them.
    const view = bar(reading({ lesson: kept, steps, history }));
    const rows = (arm: string) => view.findAll(`[data-arm=${arm}] > li`).map((row) => row.text());
    const [unread, read] = rows('given');
    for (const part of ['Drop the shelf column', 'R0415-1b1b S1', 'r4', 'Matched: store/*.py fits store/shelf.py', 'Brief not read', 'Reported it wrong: r9, r7']) expect(unread).toContain(part);
    expect(read).toMatch(/Brief read \d+d.*Reported it wrong: r6, r3/);
    const [held] = rows('held_out');
    expect(held).toContain('Rename column shelf in every view');
    expect(held).toContain('Matched: says “rename column”');
    // Nothing was shown to it, so there is nothing to have read or reported; and no row says how its step ended.
    expect(held).not.toMatch(/Brief|Reported/);
    expect(view.text()).not.toMatch(/\b(corrected|clean)\b/i);

    // With the older history not read yet, the reports that are missing are counted.
    expect(view.text()).not.toContain('older wrong report');
    await view.setProps({ lessons: reading({ lesson: kept, steps, history: history.slice(0, 1), more: true }) });
    expect(view.text()).toContain('3 older wrong reports not read yet');
});

test('a kept lesson that no step got says so, a draft says nothing of steps, and an unread one claims nothing', async () => {
    const none = { assignments: [], given: 0, held_out: 0 };
    const view = bar(reading({ lesson: KEPT, steps: none }));
    expect(view.get('.lessons__unused').text()).toBe('No step was given it, and none was held back.');
    await view.setProps({ lessons: reading({ steps: none }) });
    expect(view.find('.lessons__unused').exists()).toBe(false);
    await view.setProps({ lessons: reading({ lesson: KEPT, steps: null }) });
    expect(view.find('.lessons__unused').exists()).toBe(false);
});

test('steps that started with no choice of lessons are counted over the list and over a lesson, when there are any', async () => {
    const view = bar(listed({ unassigned: 2 }));
    expect(view.get('.lessons__unassigned').text()).toContain('2 steps started with no choice of lessons');
    await view.setProps({ lessons: listed({ unassigned: 2, detail: base_detail }) });
    expect(view.find('.lessons__unassigned').exists()).toBe(true);
    await view.setProps({ lessons: listed({ unassigned: 0 }) });
    expect(view.find('.lessons__unassigned').exists()).toBe(false);
});

test('markup in any text stays text', async () => {
    const hostile = '<img src=x onerror="alert(1)"><b>bold</b>';
    const words = { cue: hostile, lesson: hostile, scope: { paths: [hostile], terms: [hostile] } };
    const bad: LessonRecord = { ...paused, ...words, why: hostile, repository: hostile, wrong: { ...paused.wrong!, reason: hostile } };
    const source = {
        attempt: 1,
        tried: [{ what: hostile, verdict: 'helped' as const, why: hostile, evidence: ['e1'] }],
        cited: [{ id: 'e1', kind: 'tell' as const, step: hostile, at: 1, text: hostile, cut: true }],
    };
    const match = { paths: [{ glob: hostile, path: hostile }], terms: [hostile] };
    const preview: LessonsPreview = { scope: words.scope, status: 'ready', reply: { steps: 9, matched: 1, shown: [{ run: 'R0412-0a1b', step: 'S1', title: hostile, match }] } };
    const history = [
        { kind: 'decided', rev: 2, at: 1, decision: 'retire', from: 'kept', to: 'retired', reason: hostile, words: null, expires_at: 1 },
        { kind: 'drafted', rev: 1, at: 1, words },
    ] as const;
    const refused = outcome_of({ sent: { action: 'keep', id: DRAFT.id, if_rev: 1 }, status: 'refused', error: hostile });
    const step = { ...WHOLE.assignments[0]!, title: hostile, lessons: [{ id: bad.id, rev: 1, match }] };
    const steps = { assignments: [step], given: 1, held_out: 0 };
    const view = bar(reading({ lesson: bad, source, preview, history, steps }, refused));
    const clean = () => expect(view.find('img, b').exists()).toBe(false);
    clean();
    // Reason, cue, lesson, scope twice, outcome, past step title and match three times, given step the same, why, repository, tried twice, cited twice, history: a reason, cue, lesson, scope twice.
    expect(view.text().split(hostile).length - 1).toBe(25);
    await act(view, 'edit').trigger('click');
    clean();
    expect(view.findAll('textarea').every((one) => one.element.value === hostile)).toBe(true);
    await view.setProps({ lessons: listed({ lessons: [bad], status: 'failed', error: hostile }) });
    clean();
    const said = { ...reply<LessonReflection>('The model says why there is nothing new'), said: hostile };
    await view.setProps({ lessons: listed({ tab: 'runs', lessons: [], runs: [run_of(1, { title: hostile, repository: hostile, reflection: said })] }) });
    clean();
    expect(view.text().split(hostile).length - 1).toBe(3);
});

// ── the whole way ───────────────────────────────────────────────────────────

test('from a finished run to a kept lesson on the page alone, over a scripted bridge', async () => {
    const pressed = reply<{ run: LessonRun }>('The operator presses REFLECT: the first');
    const { reflection } = pressed.run;
    const read = { ...reflection!, sent_at: reflection!.started_at, packet_digest: reply<LessonReflection>('It drafts a lesson').packet_digest };
    const running = { ...pressed, run: { ...pressed.run, session: 'vc-3', reflection: read } };
    const drafted = { ...pressed.run, rev: 3, reflection: reply<LessonReflection>('It drafts a lesson') };
    let stage: 'waiting' | 'running' | 'draft' | 'kept' = 'waiting';
    const posts: { action: LessonAction; secret: string | null }[] = [];
    const runs = (): LessonRunsReply => ({ runs: [stage === 'waiting' ? WAITING_RUN : stage === 'running' ? running.run : drafted], next_before_run: null });
    const answer = (url: URL, init?: RequestInit): unknown => {
        const { pathname, searchParams: query } = url;
        if (pathname === '/features') return { features: [{ key: 'lead_lessons', on: true }], error: null };
        if (pathname === '/decision-secret') return { secret: 'a'.repeat(64) };
        if (pathname === '/lessons/counts') return { ...NONE, ...(stage === 'waiting' ? { waiting: 1, oldest_waiting_at: WAITING_RUN.ended_at } : { drafts: stage === 'draft' ? 1 : 0 }) };
        if (pathname === '/lessons/action') {
            const action = JSON.parse(String(init!.body)) as LessonAction;
            posts.push({ action, secret: new Headers(init!.headers).get('X-Tldrack-Decision') });
            stage = action.action === 'reflect' ? 'running' : 'kept';
            return action.action === 'reflect' ? running : { ok: true, lesson: KEPT };
        }
        if (query.has('preview')) return OWN_FIT;
        if (query.has('id')) return stage === 'kept' ? { ...DETAIL, lesson: KEPT } : DETAIL;
        if (query.has('runs')) return query.get('runs') === 'waiting' && stage === 'draft' ? { runs: [], next_before_run: null } : runs();
        return { lessons: stage === 'draft' ? [DRAFT] : [], next_before: null, unassigned: 0 };
    };
    const timers = new Map<number, () => void>();
    let next = 0;
    const owner = create_lessons_owner({
        base_url: (path) => `http://lessons.test:7682${path}`,
        fetch_impl: async (input, init) => new Response(JSON.stringify(answer(new URL(String(input)), init))),
        on_change: () => void view?.setProps({ lessons: owner.view() }),
        visible: () => true,
        set_interval: (fn) => {
            timers.set(++next, fn);
            return next as unknown as ReturnType<typeof setInterval>;
        },
        clear_interval: (handle) => void timers.delete(handle as unknown as number),
    });
    let view: Bar | null = null;
    const turn = async () => {
        for (let i = 0; i < 4; i++) await flushPromises();
    };
    const poll = async () => {
        for (const tick of Array.from(timers.values())) tick();
        await turn();
    };
    await turn();
    const page = bar(owner.view()!, { onAct: (command: LessonsCommand) => owner.act(JSON.stringify(command)) });
    view = page;
    try {
        await page.get('.lessons__head').trigger('click');
        await turn();
        await act(page, 'reflect').trigger('click');
        await turn();
        expect(page.get('.lessons__said').text()).toContain('Pressed.');
        // It stays where it was pressed, and says who reads it.
        expect(page.get('[data-run]').text()).toContain('Being read in vc-3');
        await act(page, 'session').trigger('click');
        expect(page.emitted('select')).toEqual([['vc-3']]);
        await press(page, 'see how it goes');
        await turn();
        stage = 'draft';
        await poll();
        expect(page.get('.lessons__head').text()).toContain('1 draft to decide');
        await press(page, 'open lesson');
        await turn();
        expect(page.get('.lessons__fits').text()).toBe('Fits 2 of 4 past steps. That is over a third: narrow it');
        await act(page, 'keep').trigger('click');
        await turn();
        expect(page.get('.lessons__said').text()).toBe('Recorded: Kept.');
        expect(posts.map(({ action }) => action)).toEqual([
            { action: 'reflect', run: WAITING_RUN.run, if_rev: 0 },
            { action: 'keep', id: DRAFT.id, if_rev: DRAFT.rev },
        ]);
    } finally {
        owner.dispose();
    }
});

// ── a lesson from a problem ─────────────────────────────────────────────────

test('a lesson of a problem says so, and leads to every problem it is about; a page without FINDINGS only says it', async () => {
    const lesson = DRAFT_OF_A_PROBLEM.lesson!;
    const view = bar(reading({ id: lesson.id, lesson, source: DRAFT_OF_A_PROBLEM.source, history: DRAFT_OF_A_PROBLEM.history, preview: null }), { has_findings: true });
    expect(view.get('.origin').text()).toContain(`From the reported problem ${lesson.problem} in ${lesson.repository}`);
    expect(view.text()).toContain('WHAT WAS TRIED');
    expect(view.text()).not.toContain('null');
    await act(view, 'show-problem').trigger('click');
    const show = (record: LessonRecord) => view.setProps({ lessons: reading({ id: record.id, lesson: record, preview: null }) });
    await show(TAUGHT_AGAIN);
    expect(view.get('.origin').text()).toContain('taught again by 1 reported problem');
    await act(view, 'show-again').trigger('click');
    await show(CAME_BACK);
    expect(view.get('.lessons__note--bad').text()).toContain('Came back after it was applied: its problem was reported again');
    expect(view.emitted('show_finding')).toEqual([[lesson.problem], [TAUGHT_AGAIN.again_problems!.problem]]);
    await view.setProps({ has_findings: false });
    expect(view.findAll('.origin button')).toEqual([]);
    await view.setProps({ lessons: reading() });
    expect(view.get('.origin').text()).toContain(`From ${DRAFT.run} in`);
});

// ── what became code: what the host adds is in `lessons-tab.spec.ts` ─────────

test('without a host that draws it, the change that took a lesson\'s place is text and no address', async () => {
    const link = 'https://github.com/example/shop/pull/7';
    const at = KEPT.updated_at + 9;
    const applied: LessonRecord = { ...KEPT, state: 'retired', rev: KEPT.rev + 1, runs: 0, claim: null, applied: { link, at }, came_back: null };
    const entry = { kind: 'decided', rev: applied.rev, at, decision: 'applied', from: 'kept', to: 'retired', reason: null, words: null, expires_at: KEPT.expires_at, link } as const;
    const view = bar(reading({ id: applied.id, lesson: applied, history: [entry] }));
    expect(view.get('.lessons__title').text()).toContain('Applied');
    expect(view.text()).toContain('Kept → Applied');
    expect(view.get('ol').text()).toContain(link);
    expect(view.findAll('a')).toHaveLength(0);
});
