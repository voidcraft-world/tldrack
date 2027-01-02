import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { map_followup_reply_schema } from '@tldrack/schemas/map-followup.ts';
import { map_questions_reply_schema } from '@tldrack/schemas/map-questions.ts';
import catch_up from '../../../schemas/tests/fixtures/map-catch-up.json';
import fixture from '../../../schemas/tests/fixtures/map-followup.json';
import questions from '../../../schemas/tests/fixtures/map-questions.json';
import points from '../../../schemas/tests/fixtures/map-return.json';
import FollowupResult from '../../src/project-map/FollowupResult.vue';
import NextQuestions from '../../src/project-map/NextQuestions.vue';
import ProjectReturn from '../../src/project-map/ProjectReturn.vue';
import { SHOW_GOAL } from '../../src/project-map/selection.ts';

const reply_of = (note: string) => structuredClone(fixture.exchange.find((step) => step.note === note)!.reply) as any;
const [nothing, waiting, two, read, disputed, gone] = [
    'Nothing was approved', 'Nobody ran it', 'Two workers and a merge, and nobody read them', 'One was read', 'They contradict each other', 'One is stale and one is gone',
].map(reply_of);
const another = reply_of('It was read against another case');
const came_back = () => map_questions_reply_schema.parse(structuredClone(questions.exchange.find((step) => step.note === 'An approved check came back')!.reply));
const project = nothing.project.id;

let sent: any[];
let answers: Array<() => Response>;
const json = (value: unknown, status = 200) => () => Response.json(value, { status });
const refused = (code: string, status: number) => json({ ok: false, code, error: 'No.' }, status);
/** A trail that a bridge could send: what a test changes of it is held to the wire too. */
const looked = (reply: unknown) => json(map_followup_reply_schema.parse(reply));

beforeEach(() => {
    sent = [];
    answers = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        sent.push(JSON.parse(String(init.body)));
        return answers.shift()!();
    });
});
afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

async function show(...replies: Array<() => Response>) {
    answers = replies;
    const show_goal = vi.fn();
    const view = mount(FollowupResult, { props: { project }, attachTo: document.body, global: { provide: { [SHOW_GOAL as symbol]: show_goal } } });
    await flushPromises();
    return { view, show_goal };
}
type View = Awaited<ReturnType<typeof show>>['view'];
const button = (view: View, name: string) => view.findAll('button').find((each) => each.text() === name)!;

test('nothing is drawn while nothing was approved', async () => {
    const { view } = await show(looked(nothing));
    expect(sent).toEqual([{ op: 'trace_followup', project }]);
    expect(view.text()).toBe('');
    view.unmount();
});

test('the question, what was to be observed and that nobody ran it are together', async () => {
    const { view, show_goal } = await show(looked(waiting));
    const { says } = waiting.trail.approval;
    for (const words of [says.question, says.check, 'No run of this is known yet', 'An approved text starts nothing.', 'The same one, still', 'No LEAD run delivers its step yet', 'PLAYBOOKS is off'])
        expect(view.text()).toContain(words);
    expect(view.get('pre').text()).toBe(says.text);
    expect(view.findAll('article')).toHaveLength(0);
    await button(view, 'Open the goal and its cases').trigger('click');
    expect(show_goal.mock.calls[0]![1]).toBe(waiting.trail.goal.id);
    view.unmount();
});

test('work, a merge and an unread result are never called an answer', async () => {
    const { view } = await show(looked(two));
    expect(view.get('[data-state]').text()).toBe('A result waits for you');
    expect(view.findAll('article > small').map((each) => each.text())).toEqual(['Not read yet', 'Not read yet', 'Delivered, measured nothing']);
    expect(view.text()).not.toContain('The answer supports');
    expect(view.findAll('article').every((each) => each.attributes('data-shown'))).toBe(true);
    await view.get('article button').trigger('click');
    await button(view, 'Read its source').trigger('click');
    expect(view.emitted('open')!.map(([id]) => id)).toEqual([two.trail.results[0].ref, two.trail.results[0].source]);
    view.unmount();
});

test('the operator says whether work came of the text, and nothing else is pressed for them', async () => {
    const rest = structuredClone(read);
    const at = rest.trail.work.findIndex((each: any) => each.standing === 'suggested');
    const { link } = rest.trail.work[at];
    const sure = structuredClone(rest);
    Object.assign(sure.trail.work[at], { standing: 'confirmed', link: { ...link, event: 1 } });
    const { view } = await show(looked(rest), json({ ok: true, event: 1 }), looked(sure), refused('bad_transition', 422));
    expect(view.findAll('details').at(-1)!.attributes('open')).toBeDefined();
    await button(view, 'Yes, it came of this').trigger('click');
    await flushPromises();
    expect(sent[1]).toMatchObject({ op: 'correct_link', record: link.record, link: link.link, action: 'confirm', if_event: 0 });
    expect(sent.map(({ op }) => op)).toEqual(['trace_followup', 'correct_link', 'trace_followup']);
    expect(view.text()).toContain('Confirmed by you');
    expect(view.get('[role=status]').text()).toContain('No result and no idea changed.');
    expect(document.activeElement).toBe(view.get('[role=status]').element);
    await button(view, 'Undo your answer').trigger('click');
    await flushPromises();
    expect(sent[3]).toMatchObject({ action: 'undo', if_event: 1 });
    expect(view.get('[role=status]').text()).toContain('changed since');
    expect(view.findAll('article').length).toBeGreaterThan(0);
    view.unmount();
});

test('both answers stay when they disagree, and only the operator settles the idea', async () => {
    const { view } = await show(looked(disputed));
    expect(view.get('[data-state]').text()).toBe('Results disagree');
    expect(view.text()).toContain('2 different sessions stand behind it.');
    expect(view.findAll('article.answer > small').map((each) => each.text()).sort()).toEqual(['You read it · Contradicts', 'You read it · Supports']);
    expect(view.text()).toContain('still open. Only you settle it.');
    expect(view.text()).toMatch(/Speaks against the case · Ten pushes on a train/);
    expect(view.findAll('button').map((each) => each.text()).filter((name) => /settle|decline|approve/i.test(name))).toEqual([]);
    view.unmount();
});

test('an answer says which side it is on', async () => {
    const { view } = await show(looked(read));
    expect(view.get('[data-state]').text()).toBe('The answer supports this case');
    view.unmount();
    const against = structuredClone(read);
    against.trail.results[0].reading.verdict = 'contradicts';
    const other = (await show(looked(against))).view;
    expect(other.get('[data-state]').text()).toBe('The answer speaks against this case');
    other.unmount();
});

test('what went stale or was removed answers nothing, and no words of it are left', async () => {
    const { view } = await show(looked(gone));
    expect(view.get('[data-state]').text()).toBe('The answer no longer holds');
    const lost = view.get('article.lost');
    expect(lost.text()).toContain('Cannot be read now');
    expect(lost.find('button').exists()).toBe(false);
    expect(view.text()).not.toContain('Ten pushes on a train');
    expect(lost.text(), 'the operator keeps their own reason').toContain('Your reading · Three never came.');
    expect(view.text()).toContain('Changed since you read it');
    view.unmount();
});

test('the end of a goal, its playbooks and a cited result of another case read as what they are', async () => {
    const over = structuredClone(read);
    const book = { id: 'PB-1', draft: null, title: 'Evening check', rev: 2, state: 'superseded', standing: 'exact',
        runs: [{ run: 'RUN-1', rev: 2, state: 'open', step: 'running', at: 1, ended_at: null }] };
    Object.assign(over.trail, { next: null, stop: true, record: null, case: null, nearby: 1, more: 2, gap: true,
        books: [book, { ...book, id: null, draft: 'DRAFT-1', state: 'draft', standing: 'suggested', runs: [] }] });
    const { view } = await show(looked(over));
    for (const words of ['Nothing of this goal is left to check.', 'The case is not in the goal any more.', 'a later version is without it', 'approved for another question too',
        '1 later result beside this case was not read against it', '2 more results are not listed', 'Some of this could not be read now.'])
        expect(view.text()).toContain(words);
    expect(view.findAll('.work a').map((each) => each.attributes('href'))).toEqual(['playbooks.html#playbook=PB-1', 'playbooks.html#run=RUN-1', 'playbooks.html#draft=DRAFT-1']);
    view.unmount();
    const elsewhere = structuredClone(read);
    elsewhere.trail.next.cites = ['f-' + '0'.repeat(12)];
    const other = (await show(looked(elsewhere))).view;
    expect(other.text()).toContain('Follows from another result you read');
    other.unmount();
});

test('another approval is followed by its name, and one that is gone falls back to the newest', async () => {
    const both = structuredClone(read);
    both.followed.push({ ...both.followed[0], version: both.followed[0].version + 1, asks: null, target: null });
    const { view } = await show(looked(both), refused('unknown_ref', 422), looked(both));
    await view.get('select').setValue(view.findAll('option')[1]!.attributes('value'));
    await flushPromises();
    expect(sent[1].follow).toEqual({ question: both.followed[0].question, proposal: both.followed[0].proposal, version: both.followed[1].version });
    expect(view.get('[role=status]').text()).toContain('Could not read what came of it.');
    await button(view, 'Read it again').trigger('click');
    await flushPromises();
    expect(sent[2]).not.toHaveProperty('follow');
    expect(view.find('article').exists()).toBe(true);
    view.unmount();
});

test('the trail of another project or another approval is no answer, and a map that is off takes the page', async () => {
    const abroad = structuredClone(read);
    abroad.project.id = 'proj-' + 'f'.repeat(12);
    const first = await show(json(abroad));
    expect(first.view.text()).toContain('Could not read what came of it.');
    expect(first.view.text()).not.toContain('The answer supports');
    first.view.unmount();
    const { view } = await show(refused('off', 503));
    expect(view.emitted('failed')).toHaveLength(1);
    view.unmount();
});

test('the morning view follows it for the operator at work, and a measured reading never asks', async () => {
    vi.stubGlobal('ResizeObserver', class {
        told: (sizes: unknown[]) => void;
        constructor(told: (sizes: unknown[]) => void) { this.told = told; }
        observe() { this.told([{ contentRect: { width: 390 } }]); }
        disconnect() {}
    });
    const overnight = { ...(questions.exchange[1]!.reply as any), rev: 53 };
    const changes = { ...catch_up.reply, project: overnight.project, rev: 52, since: 29, reviewed_rev: 2, changes: [], total: 0, next_after: null };
    for (const reading of [true, false]) {
        sent = [];
        answers = [json(changes), json(points.exchange[8]!.reply), json(overnight), looked({ ...read, project: overnight.project })];
        const view = mount(ProjectReturn, { props: { project: overnight.project.id, reading }, global: { stubs: { DirectionGrid: true, DirectionPreview: true } } });
        await vi.dynamicImportSettled();
        await flushPromises();
        expect(sent.some(({ op }) => op === 'trace_followup')).toBe(!reading);
        expect(view.find('.followup').exists()).toBe(!reading);
        if (!reading) {
            await view.get('.followup article button').trigger('click');
            expect(view.emitted('select')![0]![0]).toBe(read.trail.results[0].ref);
        }
        view.unmount();
    }
});

test('a result that was read against another case says which case and how, and is no answer', async () => {
    const { view } = await show(looked(another));
    expect(view.get('[data-state]').text()).toBe('You read it against another case');
    const row = view.get('article.other_case');
    expect(row.get('small').text()).toBe('Read against another case');
    expect(row.text()).toContain('Supports “Confirm the ending · Queued input” · One queued was timed.');
    expect(view.text()).toContain('Still contradicted');
    for (const words of ['A result waits for you', 'Not read yet', 'The answer', 'of another goal']) expect(view.text()).not.toContain(words);
    expect(view.text()).toContain('Check that came back · ' + another.trail.next.asks.check);
    view.unmount();
    const moved = structuredClone(another);
    moved.trail.results[0].others[0].goal = 'goal-' + 'f'.repeat(12);
    moved.trail.results[0].others[0].reading.stale = ['case'];
    const other = (await show(looked(moved))).view;
    expect(other.get('article.other_case').text()).toContain('Queued input” of another goal');
    expect(other.get('article.other_case').text()).toContain('The case was reworded after this was read.');
    other.unmount();
});

test('the recap says that the check came back and what was read, and recommends it no more', async () => {
    const reply = came_back();
    const view = mount(NextQuestions, { props: { reply } });
    const first = view.get('article');
    expect(first.get('small').text()).toBe('First choice · Open idea · its check came back');
    for (const words of ['The check you approved came back', 'Supports “Confirm the ending · Queued input” · One queued was timed.', 'nothing to run again', 'Check that came back · ' + reply.questions[0]!.check.text])
        expect(first.text()).toContain(words);
    expect(first.text()).not.toContain('Check once, then stop.');
    expect(first.findAll('button').map((each) => each.text()), 'the idea is as open as it was').toContain('Settle');
    await first.get('.back button').trigger('click');
    expect(view.emitted('open')![0]![0]).toBe(reply.questions[0]!.came_back!.results[0]!.ref);
    view.unmount();
});

test('a result that waits is to be read first, and one that went stale leaves the check open', () => {
    const waits = came_back();
    waits.questions[0]!.came_back!.results[0]!.readings = [];
    const unread = mount(NextQuestions, { props: { reply: waits } });
    expect(unread.get('.back').text()).toContain('Not read yet');
    expect(unread.get('.back').text()).toContain('Read it against a case before you run the check again.');
    expect(unread.text()).toContain('Check that came back');
    unread.unmount();
    const old = came_back();
    old.questions[0]!.came_back!.results[0]!.readings[0]!.reading.stale = ['record'];
    const open = mount(NextQuestions, { props: { reply: old } });
    expect(open.get('.back').text()).toContain('the check is still open');
    expect(open.text()).not.toContain('Check that came back');
    expect(open.text()).toContain('Check once, then stop.');
    open.unmount();
});

test('a result that came back is not listed as newer too, and a measured reading has nothing new', () => {
    const reply = came_back();
    const [question] = reply.questions;
    const { ref } = question!.came_back!.results[0]!;
    question!.newer = { count: 1, results: [{ ref, by: 'session' }] };
    const working = mount(NextQuestions, { props: { reply } });
    expect(working.text()).not.toContain('newer result');
    working.unmount();
    const measured = mount(NextQuestions, { props: { reply, reading: true } });
    const before = structuredClone(reply);
    delete before.questions[0]!.came_back;
    const plain = mount(NextQuestions, { props: { reply: before, reading: true } });
    expect(measured.html()).toBe(plain.html());
    expect(measured.text()).toContain('1 newer result');
    measured.unmount();
    plain.unmount();
});
