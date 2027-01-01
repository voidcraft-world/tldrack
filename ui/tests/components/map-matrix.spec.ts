import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import fixture from '../../../schemas/tests/fixtures/map-cases.json';
import { map_goals_reply_schema, map_revise_goal_request_schema } from '@tldrack/schemas/map-goals.ts';
import GoalMatrix from '../../src/project-map/GoalMatrix.vue';

const reply_of = (note: string) => fixture.exchange.find((step) => step.note === note)!.reply as any;
const cases = reply_of('Bugs are switched off');
const both = reply_of('One for it and one against it');
const left = reply_of('What is left of a bug');
const late = reply_of('A page that is late');
const project = cases.project.id;
const BUSY = 2;
const QUEUED = 4;

let sent: any[];
/** What the bridge answers each op with, the last one again and again. */
let answers: Record<string, Array<() => Response>>;
const json = (value: unknown, status = 200) => () => Response.json(value, { status });

beforeEach(() => {
    sent = [];
    answers = { cases_at: [json(cases)], case_evidence: [json(both)], read_case: [] };
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_, init) => {
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        const request = JSON.parse(String(init.body));
        sent.push(request);
        const queue = answers[request.op]!;
        return (queue.length > 1 ? queue.shift()! : queue[0]!)();
    });
});
afterEach(() => vi.restoreAllMocks());

async function open(known_at: number | null = null) {
    const view = mount(GoalMatrix, { props: { project, known_at }, attachTo: document.body });
    await view.get('[aria-controls=map-goal-cases]').trigger('click');
    await flushPromises();
    return view;
}
const cell = (view: VueWrapper, row: number, column: number) => view.get<HTMLButtonElement>(`[data-cell="${row}-${column}"]`);
async function drill(view: VueWrapper, row: number, column: number) {
    await cell(view, row, column).trigger('click');
    await flushPromises();
    return view.get('[aria-label="Evidence of the case"]');
}
const ops = () => sent.map(({ op }) => op);

test('nothing is read until the section is opened, and every case says what it comes to', async () => {
    const view = mount(GoalMatrix, { props: { project, known_at: null }, attachTo: document.body });
    await flushPromises();
    expect(sent).toHaveLength(0);
    await view.get('[aria-controls=map-goal-cases]').trigger('click');
    await flushPromises();
    expect(sent).toEqual([{ op: 'cases_at', project }]);
    expect(view.findAll('.state').map((each) => each.text())).toEqual([
        'Supported', 'Unmeasured', 'Contradicted', 'Unmeasured', 'Unavailable', 'Excluded',
    ]);
    expect(view.text()).toContain('not that work is needed');
    expect(view.text()).toContain('findings · unavailable · off');
    expect(view.text()).toContain('Conflicting evidence');
    expect(view.findAll('[role=columnheader]')).toHaveLength(6);
});

test('the keys walk the table with one stop, open a cell and come back to it', async () => {
    const view = await open();
    expect(view.findAll('[data-cell][tabindex="0"]')).toHaveLength(1);
    cell(view, 0, 0).element.focus();
    await cell(view, 0, 0).trigger('keydown', { key: 'ArrowDown' });
    await cell(view, 1, 0).trigger('keydown', { key: 'ArrowDown' });
    await cell(view, 2, 0).trigger('keydown', { key: 'ArrowRight' });
    expect(document.activeElement).toBe(cell(view, BUSY, 1).element);
    expect(view.findAll('[data-cell][tabindex="0"]')).toHaveLength(1);
    const evidence = await drill(view, BUSY, 1);
    expect(document.activeElement?.textContent).toContain('Contradicts · 1');
    await evidence.trigger('keydown', { key: 'Escape' });
    await flushPromises();
    expect(view.find('[aria-label="Evidence of the case"]').exists()).toBe(false);
    expect(document.activeElement).toBe(cell(view, BUSY, 1).element);
});

test('the drill-down keeps the record against the case beside the one for it, and says what a near one is', async () => {
    const view = await open();
    const evidence = await drill(view, BUSY, 0);
    const [against, good, near] = both.evidence;
    const said = (row: { ref: string }) => evidence.get(`[data-ref="${row.ref}"]`).text();
    expect(evidence.findAll('article')).toHaveLength(3);
    expect(said(against)).toContain(against.reading.reason);
    expect(said(good)).toContain(good.reading.reason);
    expect(said(near)).toContain('Nobody has said whether it covers this case');
    expect(said(near)).toContain('busy, 3D on, nobody scrolled');
    await evidence.get(`[data-ref="${good.ref}"] button`).trigger('click');
    expect(view.emitted('select')).toEqual([[good.ref]]);
    await evidence.findAll(`[data-ref="${good.ref}"] button`)[1]!.trigger('click');
    expect(view.emitted('inspect')![0]![0]).toBe(good.source);
});

test('a record that is switched off says so, shows no words of it and can only be taken back', async () => {
    answers.case_evidence = [json(left)];
    const view = await open();
    const evidence = await drill(view, QUEUED, 3);
    const gone = evidence.get(`[data-ref="${left.evidence[0].ref}"]`);
    expect(gone.text()).toContain('Cannot be shown now');
    expect(gone.text()).toContain('unavailable · off');
    expect(gone.find('a').exists()).toBe(false);
    expect(gone.findAll('button').map((each) => each.text())).toEqual(['Take back']);
    answers.read_case = [json({ ok: true, rev: 30, case: left.case.id, ref: left.evidence[0].ref, replayed: false })];
    await gone.get('button').trigger('click');
    expect(gone.findAll('input[type=radio]').map((each) => each.attributes('value'))).toEqual(['elsewhere']);
    await gone.get('form label:last-of-type input').setValue('It was another bug.');
    await gone.get('form').trigger('submit');
    await flushPromises();
    const taken = { ref: left.evidence[0].ref, verdict: 'elsewhere', reason: 'It was another bug.', if_read: left.evidence[0].reading.rev };
    expect(sent.find(({ op }) => op === 'read_case')).toMatchObject(taken);
});

async function write(view: VueWrapper, ref: string) {
    const row = view.get(`[data-ref="${ref}"]`);
    await row.findAll('button').find((each) => each.text() === 'Read against this case')!.trigger('click');
    expect(row.get<HTMLInputElement>('form label:last-of-type input').element.value).toBe('busy, 3D on, nobody scrolled');
    await row.get('input[value=elsewhere]').setValue();
    await row.get('form label:nth-of-type(4) input').setValue('It is processor time.');
    await row.get('form').trigger('submit');
    await flushPromises();
}

test('a reading needs a reason, and a lost answer repeats the press', async () => {
    const near = both.evidence[2];
    answers.read_case = [
        () => {
            throw new Error('lost');
        },
        json({ ok: true, rev: 30, case: both.case.id, ref: near.ref, replayed: true }),
    ];
    const view = await open();
    await drill(view, BUSY, 4);
    await write(view, near.ref);
    expect(view.text()).toContain('Unconfirmed');
    await view.get('form').trigger('submit');
    await flushPromises();
    const [lost, again] = sent.filter(({ op }) => op === 'read_case');
    expect(again).toEqual(lost);
    expect(lost).toMatchObject({ verdict: 'elsewhere', reason: 'It is processor time.', if_read: 0, goal_rev: both.goal_rev });
    expect(view.text()).toContain('Reading saved.');
    expect(view.find('form').exists()).toBe(false);
    expect(ops().filter((op) => op === 'cases_at')).toHaveLength(2);
});

test('a goal that changed meanwhile is read again and what was typed stays', async () => {
    const near = both.evidence[2];
    const rev = both.goal_rev + 1;
    answers.read_case = [json({ ...late, current: { ...late.current, goal_rev: rev } }, 409)];
    answers.case_evidence = [json(both), json(late, 409), json({ ...both, goal_rev: rev })];
    answers.cases_at = [json(cases), json({ ...cases, goals: [{ ...cases.goals[0], rev }] })];
    const view = await open();
    await drill(view, BUSY, 4);
    await write(view, near.ref);
    await flushPromises();
    expect(view.text()).toContain('Your words are kept');
    expect(view.get<HTMLInputElement>('form label:nth-of-type(4) input').element.value).toBe('It is processor time.');
    expect(sent.at(-1)).toMatchObject({ op: 'case_evidence', goal_rev: rev });
});

test('a page of the past reads that moment and writes nothing', async () => {
    const at = 5;
    answers.cases_at = [json({ ...cases, as_of: at })];
    answers.case_evidence = [json({ ...both, as_of: at })];
    const view = await open(at);
    await drill(view, BUSY, 0);
    expect(sent.map(({ known_at }) => known_at)).toEqual([at, at]);
    expect(view.findAll('button').some((each) => /Read against|Change reading|Take back/.test(each.text()))).toBe(false);
    await view.setProps({ known_at: null });
    await flushPromises();
    expect(sent.at(-1)).toEqual({ op: 'cases_at', project });
});

test('a map that is switched off takes the page away, and any other failure can be tried again', async () => {
    answers.cases_at = [json({ ok: false, code: 'full', error: 'No room' }, 507), json({ ok: false, code: 'off', error: 'Off' }, 503)];
    const view = await open();
    expect(view.get('[role=alert]').text()).toContain('Could not read the cases');
    expect(view.emitted('failed')).toBeUndefined();
    await view.get('[role=alert] button').trigger('click');
    await flushPromises();
    expect(view.emitted('failed')).toHaveLength(1);
});

async function open_roadmap() {
    const { default: RoadmapPanel } = await import('../../src/project-map/RoadmapPanel.vue');
    const { default: goals } = await import('../../../schemas/tests/fixtures/map-goals.json');
    const page = map_goals_reply_schema.parse(goals.exchange.find((step) => step.note === 'All of it now')!.reply);
    const goal = page.goals[0];
    const later = { ...cases, goal: goal.id, goals: [{ ...cases.goals[0], id: goal.id, rev: goal.rev + 1 }] };
    const edits: unknown[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
        if (String(url).endsWith('/features')) return Response.json({ features: [{ key: 'project_map', on: true }] });
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        const request = JSON.parse(String(init.body));
        if (request.op === 'goals') return Response.json(page);
        if (request.op === 'cases_at') return Response.json(later);
        if (request.op === 'revise_goal') {
            edits.push(map_revise_goal_request_schema.parse(request));
            throw new Error('lost answer');
        }
        return Response.json({ project: page.project, rev: page.rev, read_at: goal.at, notices: [], more: 0, unavailable: 0 });
    });
    const view = mount(RoadmapPanel, { props: { project, selected: goal.id, known_at: null, feature: goal.features[0] } });
    await flushPromises();
    return { view, goal, edits };
}

test('a goal draft blocks switching and reloading until Escape cancels the edit', async () => {
    const { view } = await open_roadmap();
    const choice = view.get<HTMLSelectElement>('select');
    const reload = view.findAll('button').find((button) => button.text() === 'Reload goals')!;
    await view.get('.intent button').trigger('click');
    expect(view.get('form').text()).toContain('Leaving this tab discards the draft.');
    for (const control of [choice, reload]) {
        expect(control.element.disabled).toBe(true);
        expect(control.attributes('title')).toBe('Save or cancel the draft first.');
    }
    await view.get('form input').trigger('keydown', { key: 'Escape' });
    expect(view.find('form').exists()).toBe(false);
    expect(view.emitted('close')).toBeUndefined();
    for (const control of [choice, reload]) {
        expect(control.element.disabled).toBe(false);
        expect(control.attributes('title')).toBeUndefined();
    }
    view.unmount();
});

test('the roadmap withholds evidence for a different revision and keeps the links on a retried edit', async () => {
    const { view, goal, edits } = await open_roadmap();
    expect(view.text()).toContain('Goal changed elsewhere');
    expect(view.find('[role=grid]').exists()).toBe(false);
    await view.get('.intent button').trigger('click');
    await view.get('form select').setValue('parked');
    await view.findAll('form textarea')[1].setValue('Waiting for wind');
    await view.get('form').trigger('submit');
    await view.get('form').trigger('keydown', { key: 'Escape' });
    await flushPromises();
    expect(view.text()).toContain('Save unconfirmed');
    await view.get('form').trigger('submit');
    await flushPromises();
    expect(edits).toHaveLength(2);
    expect(edits[0]).toEqual(edits[1]);
    expect(edits[0]).toMatchObject({
        project, goal: goal.id, if_rev: goal.rev, state: 'parked', reason: 'Waiting for wind',
        says: { cases: goal.cases, exclusions: goal.exclusions, decisions: goal.decisions, plans: goal.plans, features: goal.features },
    });
    view.unmount();
});
