import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { map_questions_reply_schema } from '@tldrack/schemas/map-questions.ts';
import catch_up from '../../../schemas/tests/fixtures/map-catch-up.json';
import points from '../../../schemas/tests/fixtures/map-return.json';
import questions from '../../../schemas/tests/fixtures/map-questions.json';
import fixture from '../../../schemas/tests/fixtures/map-revisit.json';
import NextQuestions from '../../src/project-map/NextQuestions.vue';
import ProjectReturn from '../../src/project-map/ProjectReturn.vue';
import RevisitNotice from '../../src/project-map/RevisitNotice.vue';

const reply_of = (note: string) => fixture.exchange.find((step) => step.note === note)!.reply as any;
const list = reply_of('One decision and one parked idea');
const [decision, parked] = list.notices;
const project = list.project.id;
const asked = map_questions_reply_schema.parse(questions.exchange.find((step) => step.note.startsWith('A parked idea'))!.reply);

let sent: any[];
let answers: Array<() => Response>;
const json = (value: unknown, status = 200) => () => Response.json(value, { status });
const refused = (code: string, status: number) => json({ ok: false, code, error: 'No.' }, status);
const receipt = (notice: any, dismissed = true) => json({ ok: true, rev: 20, branch: notice.branch.id, dismissed, replayed: false });

beforeEach(() => {
    sent = [];
    answers = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        sent.push(JSON.parse(String(init.body)));
        return answers.shift()!();
    });
});
afterEach(() => vi.restoreAllMocks());
const show = (notice: any) => mount(RevisitNotice, { props: { project, notice }, attachTo: document.body });

test('a notice has the old reason, the new fact, what is missing and the next check', async () => {
    const view = show(decision);
    const [before, came, missing, check] = view.findAll('.part').map((part) => part.text());
    expect(before).toContain('Decided');
    expect(before).toContain('still so');
    expect(before).toContain(decision.branch.answer);
    expect(came).toContain(decision.facts[0].said);
    expect(came).toContain('busy, 3D off');
    expect(missing).toContain('contradicted');
    expect(missing).toContain('unmeasured');
    expect(check).toContain('Repeat it under these conditions · busy, 3D off');
    expect(check).toContain('consider replacing it');
    expect(sent).toEqual([]);
    await view.get('[data-fact] button').trigger('click');
    await view.get('.check').trigger('click');
    expect(view.emitted('open')!.map(([id]) => id)).toEqual([decision.facts[0].ref, decision.check.ref]);
});

test('a bug opens on its own page, a stale fact says why, and nobody’s words are made up', () => {
    const bug = parked.facts.find((fact: any) => fact.kind === 'finding');
    const facts = [{ ...bug, said: null, conditions: null, revision: null, stale: ['record'], repeats: 2 }];
    const branch = { ...parked.branch, reason: null, revisit: null };
    const check = { kind: 'weakest', text: null, ref: bug.ref };
    const more = { also: 1, facts: 3, missing: 2 };
    const view = show({ ...parked, branch, facts, check, more, also: [decision.branch] });
    expect(view.get('[data-fact] a').attributes('href')).toContain('#finding=' + bug.owner);
    expect(view.get('a.check').attributes('href')).toContain('#finding=' + bug.owner);
    for (const words of ['No reason was written down.', 'no conditions recorded', 'no revision recorded', 'Stale', '2 other records',
        'Not specified', '3 more are not shown.', '2 more are not listed.', decision.branch.title, 'and 1 more'])
        expect(view.text()).toContain(words);
});

test('a dismissal stays in sight, and the same button brings it back', async () => {
    answers = [receipt(decision), receipt(decision, false)];
    const view = show(decision);
    const button = view.get<HTMLButtonElement>('.dismiss');
    button.element.focus();
    await button.trigger('click');
    await button.trigger('click');
    await flushPromises();
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatchObject({ op: 'dismiss_revisit', project, branch: decision.branch.id, key: decision.key, dismissed: true });
    expect(view.get('[role=status]').text()).toContain('A different test would.');
    expect(document.activeElement).toBe(button.element);
    expect(button.text()).toBe('Bring it back');
    await button.trigger('click');
    await flushPromises();
    expect(sent[1].dismissed).toBe(false);
    expect(button.text()).toBe('Dismiss this evidence');
});

test('a refused dismissal says what to do, and a map that is off takes the page', async () => {
    answers = [refused('bad_transition', 422), refused('full', 507), refused('fault', 500), refused('off', 503)];
    const view = show(decision);
    for (const words of ['The evidence changed since', 'all the dismissals', 'Unconfirmed']) {
        await view.get('.dismiss').trigger('click');
        await flushPromises();
        expect(view.get('[role=status]').text()).toContain(words);
        expect(view.get('.dismiss').text()).toBe('Dismiss this evidence');
    }
    await view.get('.dismiss').trigger('click');
    await flushPromises();
    expect(view.emitted('failed')).toHaveLength(1);
});

test('the recap says it once, with the controls of the idea', async () => {
    const view = mount(NextQuestions, { props: { reply: asked }, attachTo: document.body });
    expect(view.findAll('article')).toHaveLength(1);
    expect(view.findAll('.notice')).toHaveLength(1);
    expect(view.get('article small').text()).toContain('Closed, and something came since');
    const words = view.text();
    expect(words.split('It costs an hour a boat')).toHaveLength(2);
    expect(words).not.toContain('Dismiss for this visit');
    expect(view.findAll('button').map((each) => each.text())).toContain('Reopen');
    expect(view.find('.revisits').exists()).toBe(false);
    await view.get('.check').trigger('click');
    expect(view.emitted('open')![0]![0]).toBe(asked.revisits!.notices[0]!.check.ref);
});

test('only the operator at work is invited, and a measured reading has the questions that it had', async () => {
    const overnight = { ...(questions.exchange[1]!.reply as any), rev: 53 };
    const changes = { ...catch_up.reply, project: overnight.project, rev: 52, since: 29, reviewed_rev: 2, changes: [], total: 0, next_after: null };
    for (const reading of [true, false]) {
        sent = [];
        answers = [json(changes), json(points.exchange[8]!.reply), json(overnight)];
        mount(ProjectReturn, { props: { project: overnight.project.id, reading } });
        await flushPromises();
        expect(sent.at(-1)).toEqual({ op: 'next_questions', project: overnight.project.id, since: 52, ...(!reading && { revisits: true }) });
    }
});

test('what found no slot, and what was dismissed, is in a list on a press', async () => {
    const quiet = { ...asked, questions: [], revisits: { notices: [], more: 1, dismissed: 1, unavailable: 0 } };
    const view = mount(NextQuestions, { props: { reply: quiet }, attachTo: document.body });
    expect(view.text()).not.toContain('No next question yet');
    expect(mount(NextQuestions, { props: { reply: quiet, reading: true } }).find('.revisits').exists()).toBe(false);
    const open = view.get('.revisits > button');
    expect(open.text()).toContain('· 2');
    expect(sent).toEqual([]);
    const own = { ...list, project: asked.project };
    answers = [refused('fault', 500), json({ ...own, notices: [decision, { ...parked, dismissed: true, facts: parked.facts.map((fact: any) => ({ ...fact, known: true })) }] })];
    await open.trigger('click');
    await flushPromises();
    expect(view.get('.revisits [role=status]').text()).toContain('Could not read');
    await open.trigger('click');
    await open.trigger('click');
    await flushPromises();
    expect(sent.at(-1)).toEqual({ op: 'revisits', project: asked.project.id });
    expect(view.findAll('.revisits article')).toHaveLength(2);
    expect(view.findAll('.dismiss').map((each) => each.text())).toEqual(['Dismiss this evidence', 'Bring it back']);
    await view.get('.revisits [data-fact] button').trigger('click');
    expect(view.emitted('open')).toHaveLength(1);
    answers = [refused('off', 503)];
    await open.trigger('click');
    await open.trigger('click');
    await flushPromises();
    expect(view.emitted('failed')).toHaveLength(1);
});
