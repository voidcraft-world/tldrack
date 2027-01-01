/**
 * What a card of LESSONS says (`LessonCard.vue`, `LessonFolds.vue`, `RunCard.vue`), on the page itself: the lesson and what needs saying about it,
 * the edit with its scope, what it rests on, and that every text is text. What waits, the next card and the refusals are in
 * `lessons-tab.spec.ts`.
 */
import { mount } from '@vue/test-utils';
import { afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest';
import { LESSON_DRAFT_MAX, type LessonDetailReply, type LessonPreviewReply, type LessonReflection, type LessonRun } from '@tldrack/schemas/lessons.ts';
import LessonOrigin from '../../src/agent-rack/LessonOrigin.vue';
import { CAME_BACK, DRAFT_OF_A_PROBLEM, TAUGHT_AGAIN } from '../lesson-problems.ts';
import { back, claim, draft, fixed, id_of, kept, lineage_of, paused, pull, run_of, status } from '../lessons-bridge.ts';
import { DRAFT, KEPT, reply } from '../lessons-exchange.ts';
import { focused, lessons_page, load_section, settle, type Page } from './lessons-page.ts';

vi.mock('../../src/engine/terminal/local-network-gate.ts', () => ({ local_fetch: vi.fn() }));

const DETAIL = reply<LessonDetailReply>('The draft, what its run tried');
const WHOLE = reply<LessonDetailReply>('The lesson with its whole history');
const OWN_FIT = reply<LessonPreviewReply>('Which past steps its own scope fits');
const WIDE_FIT = reply<LessonPreviewReply>('A wider scope');

let p: Page;
beforeAll(load_section, 60_000);
beforeEach(() => (p = lessons_page()));
afterEach(() => p.close());

const fold = (name: string) => p.card().get(`[data-fold="${name}"]`);
/** Open one from ALL LESSONS: it waits for nothing. */
async function open_card(id: string): Promise<void> {
    await p.open();
    await p.page().get('[data-view="all"]').trigger('click');
    await p.page().get(`[data-item="${id}"]`).trigger('click');
    await settle();
}
const folds = () => p.card().findAll('details').map((one) => one.get('summary').text());

// ── what it says ─────────────────────────────────────────────────────────────

test('a draft says when, then what to do, then its numbers, and the rest is closed under it', async () => {
    p.bridge.store = [DRAFT];
    p.bridge.preview = OWN_FIT;
    await p.open();
    expect(p.card().get('#lesson-card-cue').text()).toBe(`When ${DRAFT.cue}`);
    expect(p.card().get('#lesson-card-title').text()).toBe(DRAFT.lesson);
    // Its own scope was tried without a press, because KEEP is one press.
    expect(p.bridge.tried).toEqual([DRAFT.scope]);
    expect(p.card().findAll('.lesson-card__numbers li').map((one) => one.text())).toEqual(['2 of 4 past steps fit', 'Medium confidence', '1 try hurt']);
    expect(p.card().text()).toContain('That is over a third: narrow it');
    expect(p.card().find('.lesson-card__now').exists()).toBe(false);
    expect(folds()).toEqual(['HOW SURE · MEDIUM', 'WHERE IT FITS · 2 OF 4 PAST STEPS', 'WHAT THE RUN TRIED · 3 · 1 HURT · 1 HELPED', `EVIDENCE · ${DETAIL.source!.cited.length}`, 'HISTORY · 1']);
    expect(p.card().findAll('details').every((one) => !(one.element as HTMLDetailsElement).open)).toBe(true);
    expect(fold('sure').text()).toContain(DRAFT.why);
    expect(fold('fits').text()).toContain('store/**/*.sql fits store/schema.sql');
    for (const { what, why } of DETAIL.source!.tried) for (const part of [what, why]) expect(fold('tried').text()).toContain(part);
    expect(fold('evidence').findAll('li > :nth-child(2)').map((one) => one.text())).toEqual(DETAIL.source!.cited.map(({ text }) => text));
});

test('text in backticks is drawn as code, in the cue, the lesson and why it is wrong', async () => {
    p.bridge.store = [{ ...paused(1, 'There is no `views/` now'), cue: 'a step runs `npm test`', lesson: 'Run `npm ci` first.' }];
    await p.open();
    expect(p.card().findAll('.card__body > p code, .card__body > h3 code, .lesson-card__now code').map((one) => one.text())).toEqual(['npm test', 'npm ci', 'views/']);
    expect(p.card().get('#lesson-card-title').text()).toBe('Run npm ci first.');
});

test('a paused lesson says who reported it wrong and why, over its buttons', async () => {
    p.bridge.store = [paused(1)];
    await p.open();
    const said = p.card().get('.lesson-card__now').text();
    expect(said).toContain(`Reported wrong by ${KEPT.run} S2`);
    expect(said).toContain('The view is gone');
});

test('a kept lesson says how long it has, and in how many runs it was met', async () => {
    p.bridge.store = [kept(1, { runs: 5, again: 2, expires_at: Math.floor(Date.now() / 1000) + 12 * 86_400 + 60 })];
    await p.open();
    expect(p.card().get('.card__state').text()).toBe('Kept12 days left');
    expect(p.card().get('.lesson-card__numbers li').text()).toBe('5 runs');
    expect(fold('sure').text()).toContain('Keeps recurring: in 5 runs, taught again by 2 later runs');
});

test('one that came back says what brought it back, and which change did not stop it', async () => {
    p.bridge.store = [back(1, 40)];
    await p.open();
    const said = p.card().get('.lesson-card__now');
    expect(said.text()).toMatch(new RegExp(`${KEPT.run} taught it again, .* ago\\.`));
    expect(said.text()).toContain('example/shop#40 did not stop it.');
    expect(said.get('a').attributes('href')).toBe(pull(40));
});

test('what a session wrote as a link is an address only when it is a plain one, also in the history', async () => {
    p.bridge.store = [fixed(1, 1)];
    const by = { lineage: lineage_of(1), name: 'fix-1' };
    p.bridge.details[id_of(1)] = { history: [{ kind: 'claimed', rev: p.bridge.lesson(1).rev, at: 5, by, link: pull(1) }] };
    await open_card(id_of(1));
    expect(fold('history').findAll('a').map((link) => [link.attributes('href'), link.attributes('rel')])).toEqual([[pull(1), 'noopener noreferrer']]);
});

test('its evidence that is not read yet is said, nothing can be decided meanwhile, and a failure tries again', async () => {
    p.bridge.store = [draft(1), draft(2)];
    const read = p.bridge.routes['/lessons']!;
    p.bridge.routes['/lessons'] = (query) => (query.has('id') ? status(500) : read(query));
    await p.open();
    expect(p.card().get('#lesson-card-title').text()).toBe('Lesson 2');
    expect(fold('evidence').text()).toContain('Its evidence was not read.');
    expect(p.card().text()).toContain('Could not read all of it');
    for (const act of ['keep', 'edit', 'drop']) expect(p.button(act).attributes('disabled')).toBeDefined();
    expect(p.button('skip').attributes('disabled')).toBeUndefined();
    await p.key('k');
    expect(p.bridge.actions).toEqual([]);
    p.bridge.routes['/lessons'] = read;
    await p.poll();
    expect(p.button('keep').attributes('disabled')).toBeUndefined();
});

test('older history is read on a press', async () => {
    const lesson = { ...WHOLE.lesson! };
    p.bridge.store = [lesson];
    const cut = WHOLE.history.findIndex(({ rev }) => rev === 3) + 1;
    const read = p.bridge.routes['/lessons']!;
    p.bridge.routes['/lessons'] = (query) => {
        if (query.get('before') === '3') return reply('Its history before rev 3');
        return query.has('id') ? { ...WHOLE, history: WHOLE.history.slice(0, cut), next_before: 3 } : read(query);
    };
    await open_card(lesson.id);
    expect(fold('history').findAll('li')).toHaveLength(cut);
    await p.press('more-history');
    expect(fold('history').findAll('li')).toHaveLength(WHOLE.history.length);
    expect(p.page().find('[data-act="more-history"]').exists()).toBe(false);
});

// ── the edit ─────────────────────────────────────────────────────────────────

test('EDIT has the cue, the lesson and the scope, tries the scope, warns when it is too wide and sends only what changed', async () => {
    p.bridge.store = [draft(1)];
    await p.open();
    await p.key('e');
    const value = (field: string) => p.page().get<HTMLTextAreaElement>(`[data-field="${field}"]`).element.value;
    expect(focused().dataset.field).toBe('cue');
    expect(['cue', 'lesson', 'paths', 'terms'].map(value)).toEqual(['cue 1', 'Lesson 1', DRAFT.scope.paths.join('\n'), DRAFT.scope.terms.join('\n')]);
    const enter = (field: string) => {
        const event = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
        p.page().get(`[data-field="${field}"]`).element.dispatchEvent(event);
        return event.defaultPrevented;
    };
    expect(['cue', 'lesson', 'paths', 'terms'].map(enter)).toEqual([true, true, false, false]); // the first two are one line each
    await p.write('paths', ' store/** \npages/*.html\n');
    await p.write('terms', '');
    expect(p.text()).toContain('Not tried on past steps yet');
    p.bridge.preview = WIDE_FIT;
    await p.page().get('.lesson-card__form [data-act="try-scope"]').trigger('click');
    await settle();
    const scope = { paths: ['store/**', 'pages/*.html'], terms: [] };
    expect(p.bridge.tried.at(-1)).toEqual(scope);
    expect(p.page().get('.lesson-card__form').text()).toContain('over a third');
    await p.poll(); // it takes nothing that was typed
    expect(value('paths')).toBe(' store/** \npages/*.html\n');

    await p.write('lesson', 'x'.repeat(LESSON_DRAFT_MAX));
    expect(p.text()).toContain(`${LESSON_DRAFT_MAX + 5} of ${LESSON_DRAFT_MAX} characters`);
    await p.press('KEEP AS EDITED');
    await p.page().get('form').trigger('submit');
    expect(p.page().get('.card__said').text()).toContain('at most 400 characters');
    await p.write('lesson', 'Lesson 1');
    await p.write('paths', '/etc/**');
    await p.page().get('.lesson-card__form [data-act="try-scope"]').trigger('click');
    expect(p.page().get('.card__said').text()).toContain('A path is a glob');
    expect(p.bridge.actions).toEqual([]);
    await p.write('paths', 'store/**\npages/*.html');
    await p.page().get('form').trigger('submit');
    await settle();
    expect(p.bridge.actions).toEqual([{ action: 'keep', id: id_of(1), if_rev: 1, scope }]);
    expect(p.told()).toBe('Kept: When cue 1: Lesson 1');
});

test('a scope that could not be tried says so, and TRY SCOPE tries it again', async () => {
    p.bridge.store = [draft(1)];
    const read = p.bridge.routes['/lessons']!;
    p.bridge.routes['/lessons'] = (query) => (query.has('preview') ? status(500) : read(query));
    await p.open();
    expect(fold('fits').text()).toContain('Could not try it on past steps');
    await p.key('e');
    expect(p.page().get('.lesson-card__form').text()).toContain('Could not try it on past steps');
    p.bridge.routes['/lessons'] = read;
    await p.page().get('.lesson-card__form [data-act="try-scope"]').trigger('click');
    await settle();
    expect(p.page().get('.lesson-card__form').text()).toContain('Fits 1 of 9 past steps');
    await p.press('cancel');
    expect(p.card().get('.lesson-card__numbers li').text()).toBe('1 of 9 past steps fit');
});

test('a kept lesson is tried only on a press', async () => {
    p.bridge.store = [kept(1)];
    await p.open();
    expect(p.bridge.tried).toEqual([]);
    expect(fold('fits').text()).toContain('Not tried on past steps yet');
    await p.press('try-scope');
    expect(p.bridge.tried).toHaveLength(1);
    expect(fold('fits').get('summary').text()).toBe('WHERE IT FITS · 1 OF 9 PAST STEPS');
});

test('a lesson that changed while it was edited stops the form, keeps what was typed and undoes nothing else', async () => {
    p.bridge.store = [paused(1)];
    await p.open();
    await p.key('e');
    await p.write('cue', 'a step moves a column');
    p.bridge.change(1, { lesson: 'Lesson 1, and more' });
    await p.page().get('form').trigger('submit');
    await settle();
    expect(p.card().get('.card__said').text()).toContain('what you typed is kept');
    expect(p.card().get('.card__said').text()).toContain('This is how it stands now, under what you typed.');
    const value = (field: string) => p.page().get<HTMLTextAreaElement>(`[data-field="${field}"]`).element.value;
    expect([value('cue'), value('lesson')]).toEqual(['a step moves a column', 'Lesson 1, and more']);
    await p.page().get('form').trigger('submit');
    await settle();
    expect(p.bridge.actions).toEqual([]);
    await p.press('accept');
    expect(focused().dataset.field).toBe('cue');
    await p.page().get('form').trigger('submit');
    await settle();
    expect(p.bridge.actions).toEqual([{ action: 'keep', id: id_of(1), if_rev: p.bridge.lesson(1).rev - 1, cue: 'a step moves a column' }]);
});

test('retired in another window, KEEP is not a decision about it any more', async () => {
    p.bridge.store = [paused(1)];
    await p.open();
    await p.key('e');
    p.bridge.change(1, { state: 'retired' });
    await p.poll();
    expect(p.card().get('.card__said').text()).toContain('KEEP does not apply to it as it stands now.');
    await p.press('accept');
    expect(p.button('KEEP AS EDITED').attributes('disabled')).toBeDefined();
});

test('what was typed stays while another card is open, and after a refusal', async () => {
    p.bridge.store = [draft(1), draft(2)];
    await p.open();
    await p.key('d');
    await p.write('reason', 'Too narrow.');
    p.bridge.instead = [() => status(507, { ok: false, code: 'full', error: 'the store is full' })];
    await p.page().get('form').trigger('submit');
    await settle();
    expect(p.card().get('.card__said').text()).toContain('the store is full');
    for (const seq of [1, 2]) {
        await p.page().get(`[data-item="${id_of(seq)}"]`).trigger('click');
        await settle();
    }
    expect(p.page().get<HTMLTextAreaElement>('[data-field="reason"]').element.value).toBe('Too narrow.');
});

// ── what it rests on ─────────────────────────────────────────────────────────

test('it lists the steps that got it and those held back, with why, whether the brief was read, and each wrong report', async () => {
    const { assignments, given, held_out, history } = WHOLE;
    p.bridge.store = [WHOLE.lesson!];
    const steps = { assignments: [{ ...assignments[0]!, read_at: null }, ...assignments.slice(1)], given, held_out };
    p.bridge.details[WHOLE.lesson!.id] = { ...steps, history };
    await open_card(WHOLE.lesson!.id);
    expect(folds()).toContain('GIVEN TO 2 STEPS · HELD BACK FROM 1');
    const rows = (arm: string) => fold('given').findAll(`[data-arm=${arm}] > li`).map((row) => row.text());
    const [unread, read] = rows('given');
    for (const part of ['Drop the shelf column', 'R0415-1b1b S1', 'r4', 'Matched: store/*.py fits store/shelf.py', 'Brief not read', 'Reported it wrong: r9, r7']) expect(unread).toContain(part);
    expect(read).toMatch(/Brief read \d+d ago.*Reported it wrong: r6, r3/);
    const [held] = rows('held_out');
    expect(held).toContain('Matched: says “rename column”');
    // Nothing was shown to it, so there is nothing to have read or reported; and no row says how its step ended.
    expect(held).not.toMatch(/Brief|Reported/);
    expect(fold('given').text()).not.toMatch(/\b(corrected|clean)\b/i);
    expect(p.text()).not.toContain('older wrong report');
    p.bridge.details[WHOLE.lesson!.id] = { ...steps, history: history.slice(0, 1), next_before: history[0]!.rev };
    await p.press('skip');
    await p.page().get('[data-view="all"]').trigger('click');
    await p.page().get(`[data-item="${WHOLE.lesson!.id}"]`).trigger('click');
    await settle();
    expect(p.text()).toContain('3 older wrong reports not read yet');
});

test('a kept lesson that no step got says so, and a draft says nothing of steps', async () => {
    p.bridge.store = [draft(1), kept(2)];
    await p.open();
    expect(p.card().find('[data-fold="given"]').exists()).toBe(false);
    await p.press('skip');
    expect(fold('given').text()).toContain('No step was given it, and none was held back.');
});

test('steps that started with no choice of lessons are counted', async () => {
    p.bridge.unassigned = 2;
    await p.open();
    expect(p.text()).toContain('2 steps started with no choice of lessons');
    p.bridge.unassigned = 0;
    await p.poll();
    expect(p.text()).not.toContain('no choice of lessons');
});

test('a lesson of a problem says so, and leads to every problem it is about', async () => {
    const lesson = DRAFT_OF_A_PROBLEM.lesson!;
    p.bridge.store = [lesson];
    p.bridge.details[lesson.id] = { source: DRAFT_OF_A_PROBLEM.source, history: DRAFT_OF_A_PROBLEM.history };
    await p.open();
    expect(p.card().get('.origin').text()).toContain(`From the reported problem ${lesson.problem} in ${lesson.repository}`);
    expect(folds().some((name) => name.startsWith('WHAT WAS TRIED'))).toBe(true);
    expect(p.text()).not.toContain('null');
    expect(p.page().findAll('[data-act="show-problem"]')).toHaveLength(1);
});

test('one that a problem taught again, or brought back, says which', async () => {
    p.bridge.store = [TAUGHT_AGAIN];
    p.bridge.details[TAUGHT_AGAIN.id] = { source: DRAFT_OF_A_PROBLEM.source };
    await p.open();
    expect(p.card().get('.origin').text()).toContain('taught again by 1 reported problem');
    expect(p.button('show-again').exists()).toBe(true);
    p.bridge.store = [{ ...CAME_BACK, rev: TAUGHT_AGAIN.rev + 1 }];
    await p.poll();
    expect(p.shown()[0]).toBe('came_back');
    expect(p.card().get('.lessons__note--bad').text()).toContain('Its problem was reported again');
});

test('each problem it names is a press away', async () => {
    const press = (lesson: object, act: string) => {
        const origin = mount(LessonOrigin, { props: { lesson: { ...TAUGHT_AGAIN, ...lesson }, has_findings: true } });
        void origin.get(`[data-act="${act}"]`).trigger('click');
        return origin.emitted('show_finding');
    };
    expect(press({}, 'show-again')).toEqual([[TAUGHT_AGAIN.again_problems!.problem]]);
    expect(press({ ...CAME_BACK, problem: null }, 'show-came-back')).toEqual([[CAME_BACK.came_back_problems!.problem]]);
});

// ── a run ────────────────────────────────────────────────────────────────────

test('the queue, card and history show the lead and the card explains reflection', async () => {
    const context = { lead_name: 'spring-menu', lead_session: 'vc-12', report: 'Served <b>soup</b>.', steps: 3, merges: 2, questions: 1, failed_checks: 2 };
    const run = run_of(1, { friction: true, context });
    p.bridge.runs = [run, run_of(2, { context: { ...context, lead_name: 'winter', inferred: true, report: undefined, first_step: 'Stock shelves', merges: 1, merged_pr: pull(12) } })];
    await p.open();
    expect(p.card().text()).toContain('LEAD winter (from title)');
    expect(p.card().text()).toContain('First step · Stock shelves');
    expect(p.card().get('a').attributes('href')).toBe(pull(12));
    await p.press('skip');
    await p.open_fold('runs');
    for (const row of [p.page().get(`[data-item="${run.run}"]`), p.card(), p.page().get(`[data-run="${run.run}"]`)]) {
        expect(row.text()).toContain('LEAD spring-menu');
        expect(row.text()).not.toContain(run.run);
    }
    expect(p.card().text()).toContain('Served <b>soup</b>.');
    expect(p.card().text()).toContain('3 steps · 2 merged PRs · 1 worker question · 2 failed checks');
    expect(p.card().text()).toContain('No lesson yet');
    expect(p.bridge.actions).toEqual([]);
});

test('a run says when it ended and what a press starts', async () => {
    p.bridge.runs = [run_of(1, { friction: false }), run_of(2, { ended_at: Math.floor(Date.now() / 1000) - 2 * 86_400 })];
    await p.open();
    expect(p.card().text()).toContain('ended 2d ago');
    expect(p.card().text()).toContain('Starts one session, on your plan');
    await p.press('skip');
    expect(p.card().text()).toContain('starts no session');
});

test('one that failed says why and what fixes it, and one at its cap is stopped, not failed', async () => {
    const after = (note: string, n: number, more: Partial<LessonReflection> = {}): LessonRun => {
        const reflection = { ...reply<LessonReflection>(note), run: run_of(n).run, ...more };
        return run_of(n, { rev: reflection.attempt, reflection });
    };
    p.bridge.runs = [after('There is no login', 5, { reason: 'canary_failed' }), after('It is stopped at its cap', 4), after('The model says why there is nothing new', 2)];
    await p.open();
    expect(p.card().get('.lessons__note--bad').text()).toContain('Not read');
    expect(p.card().text()).toContain('tldrack review prove');
    await p.press('skip');
    expect(p.card().find('.lessons__note--bad').exists()).toBe(false);
    expect(p.card().text()).toMatch(/Stopped: it reached its cap.*\$2\.01 at list price/);
    expect(p.acts()).toContain('reflect');
    await p.open_fold('runs');
    await p.page().get(`[data-run="${run_of(2).run}"]`).trigger('click');
    await settle();
    expect(p.card().text()).toContain(p.bridge.runs[2]!.reflection!.said!);
    expect(p.acts()).toEqual(['skip']);
});

// ── text ─────────────────────────────────────────────────────────────────────

test('markup in any text stays text', async () => {
    const hostile = '<img src=x onerror="alert(1)"><b>bold</b>';
    const words = { cue: hostile, lesson: hostile, scope: { paths: ['store/**'], terms: [hostile] } };
    const step = { ...WHOLE.assignments[0]!, title: hostile, lessons: [{ id: id_of(1), rev: 1, match: { paths: [], terms: [hostile] } }] };
    p.bridge.store = [{ ...paused(1, hostile), ...words, why: hostile, evidence: ['e1'] }];
    p.bridge.details[id_of(1)] = {
        source: {
            attempt: 1,
            tried: [{ what: hostile, verdict: 'helped', why: hostile, evidence: ['e1'] }],
            cited: [{ id: 'e1', kind: 'tell', step: 'S1', at: 1, text: hostile, cut: true }],
        },
        history: [
            { kind: 'decided', rev: 2, at: 1, decision: 'retire', from: 'kept', to: 'retired', reason: hostile, words: null, expires_at: 1 },
            { kind: 'drafted', rev: 1, at: 1, words },
        ],
        assignments: [step], given: 1, held_out: 0,
    } as Partial<LessonDetailReply>;
    p.bridge.preview = { steps: 9, matched: 1, shown: [{ run: run_of(1).run, step: 'S1', title: hostile, match: { paths: [], terms: [hostile] } }] };
    p.bridge.runs = [run_of(1, { title: hostile })];
    await p.open();
    const clean = () => {
        const drawn = p.section().element;
        expect(drawn.querySelector('img')).toBeNull();
        expect([...drawn.querySelectorAll('b')].map((one) => one.textContent)).not.toContain('bold');
    };
    clean();
    expect(p.text().split(hostile).length - 1).toBeGreaterThan(15);
    await p.press('edit');
    expect(p.page().get<HTMLTextAreaElement>('[data-field="cue"]').element.value).toBe(hostile);
    clean();
    await p.press('cancel');
    p.bridge.instead = [() => status(507, { ok: false, code: 'full', error: hostile })];
    await p.press('keep');
    expect(p.card().get('.card__said').text()).toContain(hostile);
    clean();
    await p.page().get('[data-view="to_read"]').trigger('click');
    expect(p.shown()).toEqual(['to_read', hostile]);
    clean();
});

test('a claim that waits is an address, and one that was reported wrong says both', async () => {
    p.bridge.store = [{ ...paused(1), claim: claim(3) }];
    await p.open();
    expect(p.shown()[0]).toBe('ready');
    expect(p.card().get('.lesson-card__now').text()).toContain('Pull request example/shop#3');
    expect(p.card().get('.lesson-card__now').text()).toContain('The view is gone');
});
