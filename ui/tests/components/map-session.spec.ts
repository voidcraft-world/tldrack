import { flushPromises, mount } from '@vue/test-utils';
import { ref } from 'vue';
import ResultDigest from '../../src/agent-rack/ResultDigest.vue';
import AgentCanvasPane from '../../src/agent-rack/AgentCanvasPane.vue';
import { RACK_SWITCHES } from '../../src/agent-rack/use-feature-switch.ts';
import { afterEach, expect, test, vi } from 'vitest';
import { map_card_reply_schema } from '@tldrack/schemas/map-cards.ts';
import { map_idea_reply_schema, map_select_reply_schema } from '@tldrack/schemas/project-map.ts';
import digest from '../../../schemas/tests/fixtures/map-digest.json';
import cards from '../../../schemas/tests/fixtures/map-cards.json';
import fixture from '../../../schemas/tests/fixtures/project-map.json';
import { map_hash } from '../../src/project-map/address.ts';
import CardList from '../../src/project-map/CardList.vue';
import IdeaActions from '../../src/project-map/IdeaActions.vue';
import ProjectMapPage from '../../src/project-map/ProjectMapPage.vue';
import ResultCard from '../../src/project-map/ResultCard.vue';
import { NO_FILTER } from '../../src/project-map/selection.ts';
import SourceDrawer from '../../src/project-map/SourceDrawer.vue';

const { card: record, sources, absent } = map_card_reply_schema.parse(cards.values.reply);
const { session_reply, words_reply, cards_reply } = cards.values;
const sample = map_select_reply_schema.parse(fixture.exchange.find((step) => step.request.op === 'select' && step.status === 200)!.reply);
const pinned = map_idea_reply_schema.parse(fixture.exchange.find((step) => step.request.op === 'pin' && step.status === 200)!.reply).idea;
const project = record.project;
const turn = sources[0]!;
const settled = { standing: 'settled', by: 'merge', source: sources[1]!.id, wait: null, doubt: null };
const page = {
    ...sample,
    project: session_reply.project,
    selection: { project, ref: record.id, known_at: null as number | null },
    records: [record],
    sources,
    absent,
    edges: [],
};

type Asked = { op: string } & Record<string, unknown>;
/** The bridge of a test. Every op that it was asked, in order. */
function bridge(answers: Record<string, unknown>) {
    const asked: Asked[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => {
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        const body = JSON.parse(String(init.body)) as Asked;
        asked.push(body);
        const answer = answers[body.op];
        if (answer instanceof Response) return answer;
        if (answer === undefined) return Response.json({ ok: false, code: 'unsupported', error: 'No' }, { status: 501 });
        return Response.json(typeof answer === 'function' ? answer(body) : answer);
    });
    return asked;
}
async function open(answers: Record<string, unknown>, more = {}) {
    const asked = bridge(answers);
    const view = mount(ResultCard, { props: { record, page, checked: new Map(), ...more }, attachTo: document.body });
    await flushPromises();
    return { asked, view };
}

afterEach(() => {
    history.replaceState(null, '', '/');
    vi.restoreAllMocks();
});

test('a turn with its words removed keeps the unknown fields without a report pointer', async () => {
    const { view } = await open({}, { record: { ...record, outcome: null, limits: null, card: null } });
    for (const text of ['no outcome recorded', 'no method recorded', 'no limits recorded', 'no linked question'])
        expect(view.text()).toContain('Unknown · ' + text);
    expect(view.text()).not.toMatch(/saved report|Open report/i);
});

test('a comparison keeps the turn’s own fields without loading its neighbours or offering to pin ideas', async () => {
    const idea = { ...pinned, origin: turn.id };
    const { view, asked } = await open({}, { reading: true, page: { ...page, records: [record, idea] } });
    expect(asked).toEqual([]);
    expect(view.text()).toContain(record.card!.how);
    expect(view.text()).not.toContain(idea.title);
    expect(view.find('button, a, .session, .idea-actions').exists()).toBe(false);
});

test('an ordinary turn says why it is provisional, where its session is, and that nothing else of it was captured', async () => {
    const { asked, view } = await open({ session: session_reply });
    expect(asked).toEqual([{ op: 'session', project, card: record.id }]);
    const session = view.get('.session');
    for (const words of ['provisional', 'Nothing shows yet that its turn is over', 'Turn 2 of 3', 'resumed 1×', 'not searched for ideas'])
        expect(session.text()).toContain(words);
    expect(session.findAll('.other').map((row) => row.text())).toEqual(['Which paper holds · words removed']);
    await session.get('.other').trigger('click');
    expect(view.emitted('select')).toEqual([['result-0000000000c2']]);
    await session.findAll('button').find((button) => button.text().startsWith('Open the turn'))!.trigger('click');
    expect(view.emitted('inspect')![0]![0]).toEqual(session_reply.source);
});

test('a card that settles is still a claim, and a later doubt does not take it back', async () => {
    const { view } = await open({ session: { ...session_reply, ending: { ...settled, doubt: 'changed' } } });
    for (const words of ['settled', 'verified as merged', "still the session's own claim", 'has changed since', 'kept as it was'])
        expect(view.get('.session').text()).toContain(words);
    expect(view.text()).toContain('Unverified claim');
    await view.findAll('button').find((button) => button.text() === 'Show the updated card')!.trigger('click');
    expect(view.emitted('refresh')).toHaveLength(1);
});

test('with no ledger the card is shown alone, and a failed check can be tried again', async () => {
    const answers: Record<string, unknown> = {};
    const { asked, view } = await open(answers);
    expect(view.get('.session [role=alert]').text()).toContain('Could not check');
    expect(view.text()).toContain(record.title);
    answers.session = {
        ...session_reply,
        ending: { ...session_reply.ending, wait: 'ledger' },
        coverage: { state: 'unavailable', reason: 'unreadable' },
        turns: 0,
        place: null,
        resumed: 0,
        cards: session_reply.cards.slice(0, 1),
    };
    await view.get('.session button').trigger('click');
    await flushPromises();
    expect(asked).toHaveLength(2);
    expect(view.get('.session').text()).toContain('The session ledger is unavailable. Only this card can be shown.');
    expect(view.find('.other').exists()).toBe(false);
});

test('a view of the past asks for nothing and offers no draft', async () => {
    const { asked, view } = await open({}, { page: { ...page, selection: { ...page.selection, known_at: 1000 } } });
    expect(asked).toEqual([]);
    expect(view.text()).toContain('provisional at that time');
    expect(view.find('[data-action=pin]').exists()).toBe(false);
});

test('a next decision stays a draft until the operator saves it', async () => {
    const idea = { ...pinned, project, origin: turn.id };
    const { asked, view } = await open({ session: session_reply, pin: { ok: true, idea, replayed: false } });
    expect(view.text()).toContain('It is in no plan');
    const start = view.get('[data-action=pin]');
    expect(start.text()).toBe('Draft as idea');
    await start.trigger('click');
    expect(view.get<HTMLInputElement>('form input').element.value).toBe(record.card!.next!.decision);
    await view.get('form').trigger('keydown', { key: 'Escape' });
    expect(view.find('form').exists()).toBe(false);
    expect(asked.map(({ op }) => op)).toEqual(['session']);
    await view.get('[data-action=pin]').trigger('click');
    await view.get('form').trigger('submit');
    await flushPromises();
    expect(asked.at(-1)).toMatchObject({ op: 'pin', project, origin: turn.id, evidence: [record.id], title: record.card!.next!.decision });
});

test('an omitted point is pinned from the chosen message, and its words are not copied', async () => {
    HTMLDialogElement.prototype.showModal = function () {
        this.open = true;
    };
    const idea = { ...pinned, project, origin: turn.id };
    const asked = bridge({
        source: { project: session_reply.project, source: turn, excerpt: null },
        words: words_reply,
        pin: { ok: true, idea, replayed: false },
    });
    const view = mount(SourceDrawer, { props: { project, id: turn.id, cited: turn, record, result: record.id }, attachTo: document.body });
    await flushPromises();
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(asked.map(({ op }) => op)).toEqual(['source']);
    const words = () => view.get('[aria-label="Messages of this turn"]');
    await words().get('button').trigger('click');
    await flushPromises();
    const message = words_reply.messages[1]!;
    expect(words().text()).toContain(message.text);
    await words().findAll('li button')[1]!.trigger('click');
    await flushPromises();
    expect(words().findAll('[aria-pressed=true]')).toHaveLength(1);
    const pin = view.get('[data-action=pin]');
    expect(document.activeElement).toBe(pin.element);
    await pin.trigger('click');
    await view.get('form input').setValue('Does tape stop the leak?');
    await view.get('form').trigger('submit');
    await flushPromises();
    const sent = asked.at(-1)!;
    expect(sent).toMatchObject({ op: 'pin', origin: turn.id, evidence: [record.id], detail: `From message ${message.seq} of this turn.` });
    expect(JSON.stringify(sent)).not.toContain(message.text);
});

test('the operator settles an open question with a reason and where it holds', async () => {
    const asked = bridge({ decide: { ok: true, idea: { ...pinned, rev: pinned.rev + 1 }, replayed: false } });
    const view = mount(IdeaActions, { props: { project: pinned.project, idea: pinned }, attachTo: document.body });
    await view.get('[data-action=settle]').trigger('click');
    const [reason, holds] = view.findAll<HTMLTextAreaElement>('textarea');
    expect([reason!.element.required, holds!.element.required]).toEqual([true, true]);
    await reason!.setValue('Ten floated.');
    await holds!.setValue('Still water');
    await view.get('form').trigger('submit');
    await flushPromises();
    const scope = { paths: [], revision: null, conditions: 'Still water' };
    expect(asked.at(-1)).toMatchObject({ op: 'decide', decision: 'settle', idea: pinned.id, reason: 'Ten floated.', scope });
});

test('the cards are filtered by title, date and evidence, and an older page keeps the filter it began with', async () => {
    const asked = bridge({ cards: (body: Asked) => ('before' in body ? { ...cards_reply, cards: [], next_before: null } : cards_reply) });
    const view = mount(CardList, { props: { project, selected: record.id, modelValue: { ...NO_FILTER } }, attachTo: document.body });
    await flushPromises();
    const blank = { op: 'cards', project, title: null, evidence: null, since: null, until: null };
    expect(asked).toEqual([blank]);
    expect(view.findAll('.map-run')).toHaveLength(2);
    expect(view.get('[aria-current=true]').text()).toContain(record.title);
    const [title, since, until, evidence] = view.findAll('input');
    await title!.setValue(' hull ');
    await since!.setValue('2026-03-02');
    await until!.setValue('2026-03-02');
    await evidence!.setValue('S1');
    expect(asked).toHaveLength(1);
    await view.get('form').trigger('submit');
    await flushPromises();
    const filtered = asked[1]!;
    expect(filtered).toMatchObject({ title: 'hull', evidence: 'S1' });
    expect(Number(filtered.until)).toBeGreaterThan(Number(filtered.since));
    await title!.setValue('kite');
    await view.get('.more').trigger('click');
    await flushPromises();
    expect(asked[2]).toEqual({ ...filtered, rev: cards_reply.rev, before: cards_reply.next_before });
    expect(view.find('.more').exists()).toBe(false);
    await view.findAll('.map-run')[1]!.trigger('click');
    expect(view.emitted('select')).toEqual([[record.id, cards_reply.rev]]);
});

test('the page lists cards only once they are asked for, and opens one that no run leads to', async () => {
    const here = { project, ref: null, known_at: null };
    history.replaceState(null, '', map_hash(here));
    const asked = bridge({
        projects: { projects: [session_reply.project] },
        runs: { project: session_reply.project, runs: [], next_before: null },
        select: (body: Asked) => ({ ...page, selection: { project, ref: body.ref, known_at: null }, next_before: null }),
        cards: cards_reply,
        mark_seen: { ok: true, card: record.id, seen_at: 1100, replayed: false },
        session: session_reply,
    });
    const view = mount(ProjectMapPage, { attachTo: document.body });
    await flushPromises();
    expect(asked.some(({ op }) => op === 'cards')).toBe(false);
    await view.get('[aria-controls=map-cards]').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    await view.findAll('#map-cards .map-run')[1]!.trigger('click');
    await flushPromises();
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(location.hash).toBe(map_hash({ ...here, ref: record.id }));
    expect(view.get('article h2').text()).toBe(record.title);
    expect(asked).toContainEqual({ op: 'mark_seen', project, card: record.id, rev: cards_reply.rev });
    expect(view.find('#map-cards').exists()).toBe(true);
});

test('a completed run reads only on demand, keeps its selection through pushes and clears on a new identity', async () => {
    const agent = { session: 'reader', live: true, state: 'free' as const, lead: { run: null, last_run: 'R0402-0a1b', open_decisions: 0 } };
    const project_map_on = ref(true);
    const asked = bridge({
        projects: { projects: [sample.project] },
        digest: { project: sample.project, rev: sample.rev, day: '2030-03-17', limit: 3, entries: [] },
        runs: fixture.exchange.find((step) => step.request.op === 'runs' && step.status === 200)!.reply,
        select: { ...sample, selection: { project: sample.project.id, ref: 'result-000000000001', known_at: null }, next_before: null },
    });
    const pane = mount(AgentCanvasPane, {
        props: { src: null, rack: null, agent, session: agent.session, layout: 'column', scene_held: true,
            grip: { now: 400, min: 280, max: 800 }, bridge_origin: location.origin },
        global: { provide: { [RACK_SWITCHES]: { project_map_on } }, stubs: { AgentActivityMap: true } },
    });
    const toggle = () => pane.findAll('button').find((item) => item.text().includes('Result digest'))!;
    expect(asked).toEqual([]);
    await toggle().trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(pane.findAll('.summary')).toHaveLength(3);
    await pane.findAll('.summary')[1]!.trigger('click');
    for (let i = 0; i < 3; i++) await pane.setProps({ agent: { ...agent, context_left: 55 - i } });
    expect(pane.get('.detail').text()).toContain('Evidence');
    expect(asked.map(({ op }) => op)).toEqual(['projects', 'runs', 'select', 'digest']);
    await pane.setProps({ agent: { ...agent, lead: { ...agent.lead, last_run: 'R0329-0c0d' } } });
    expect(pane.find('.detail').exists()).toBe(false);
    expect(toggle().attributes('aria-expanded')).toBe('false');
    await toggle().trigger('click');
    await flushPromises();
    expect(pane.text()).toContain('No match');
    project_map_on.value = false;
    await flushPromises();
    expect(pane.find('.results').exists()).toBe(false);
});

test('a hidden digest drops every word and restores without taking another slot or marking anything read', async () => {
    history.replaceState(null, '', map_hash({ project, ref: null, known_at: null }));
    const today = digest.exchange.find((entry) => entry.request.op === 'allocate_slots')!.reply;
    const asked = bridge({
        projects: { projects: [sample.project] },
        runs: { project: sample.project, runs: [], next_before: null },
        allocate_slots: today,
        digest: today,
    });
    const view = mount(ProjectMapPage);
    await flushPromises();
    await view.get('[aria-controls=map-digest]').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(view.get('#map-digest').text()).toContain('The criterion changed');
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(view.find('#map-digest').exists()).toBe(false);
    hidden.mockReturnValue(false);
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(view.get('#map-digest').text()).toContain('The criterion changed');
    expect(asked.map(({ op }) => op)).toEqual(['projects', 'runs', 'allocate_slots', 'projects', 'runs', 'digest']);
});

test('a session waits for a project and never reuses another project’s results', async () => {
    const other = { id: 'prj-0b0b0b0b0b0b', label: 'Kites' };
    const today = { project: session_reply.project, rev: sample.rev, day: '2030-03-17', limit: 0, entries: [] };
    const asked = bridge({
        projects: { projects: [session_reply.project, other] },
        digest: today,
        select: { ...page, selection: { project, ref: null, known_at: null }, next_before: null },
        mark_seen: { ok: true, card: record.id, seen_at: 1100, replayed: false },
    });
    if (record.actor.kind !== 'session') throw new Error('the session fixture needs a writer');
    const view = mount(ResultDigest, { props: { lineage: record.actor.lineage, run: null } });
    await flushPromises();
    expect(asked.map(({ op }) => op)).toEqual(['projects']);
    await view.get('select').setValue(project);
    await flushPromises();
    expect(view.get('.summary').text()).toContain(record.title);
    await view.get('.summary').trigger('click');
    await flushPromises();
    expect(asked.at(-1)).toEqual({ op: 'mark_seen', project, card: record.id, rev: sample.rev });
    expect(view.get('.detail').text()).toContain(record.limits);
    await view.get('select').setValue(other.id);
    expect(view.text()).not.toContain(record.title);
    await flushPromises();
    expect(view.text()).toContain('Results unavailable');
    expect(view.text()).not.toContain(record.title);
});

for (const surface of ['map', 'session'] as const) {
    test.each([
        { code: 'full', status: 507, keep: true },
        { code: 'unknown_ref', status: 422, keep: false },
    ])(`${surface} handles a failed seen receipt · $code`, async ({ code, status, keep }) => {
        if (record.actor.kind !== 'session') throw new Error('the session fixture needs a writer');
        const why = { kind: 'trade_off', text: 'A leak changes the choice.', ref: null };
        const entries = [{ card: record, why, shown_at: 1000, seen_at: null }];
        const today = { project: session_reply.project, rev: sample.rev, day: '2030-03-17', limit: 3, entries };
        const asked = bridge({
            projects: { projects: [session_reply.project] },
            runs: { project: session_reply.project, runs: [], next_before: null },
            allocate_slots: today,
            digest: today,
            select: (body: Asked) => ({ ...page, selection: { project, ref: body.ref, known_at: null }, next_before: null }),
            session: session_reply,
            mark_seen: Response.json({ ok: false, code, error: 'Refused' }, { status }),
        });
        history.replaceState(null, '', map_hash({ project, ref: null, known_at: null }));
        const view = surface === 'map' ? mount(ProjectMapPage) : mount(ResultDigest, { props: { lineage: record.actor.lineage, run: null } });
        await flushPromises();
        if (surface === 'map') await view.get('[aria-controls=map-digest]').trigger('click');
        await vi.dynamicImportSettled();
        await flushPromises();
        await view.get('.summary').trigger('click');
        await vi.dynamicImportSettled();
        await flushPromises();
        expect(asked).toContainEqual({ op: 'mark_seen', project, card: record.id, rev: sample.rev });
        expect(view.text()).not.toContain('· Seen');
        if (keep) {
            expect(view.get(surface === 'map' ? 'article' : '.detail').text()).toContain(record.limits);
        } else {
            expect(view.text()).not.toContain(record.title);
            expect(view.text()).not.toContain(record.limits);
            expect(view.text()).toContain(surface === 'map' ? 'Selection unavailable' : 'Results unavailable');
        }
    });
}

test('an empty digest with a positive limit says only what surfaced here', async () => {
    history.replaceState(null, '', map_hash({ project, ref: null, known_at: null }));
    bridge({
        projects: { projects: [session_reply.project] },
        runs: { project: session_reply.project, runs: [], next_before: null },
        allocate_slots: { project: session_reply.project, rev: sample.rev, day: '2030-03-17', limit: 3, entries: [] },
    });
    const view = mount(ProjectMapPage);
    await flushPromises();
    await view.get('[aria-controls=map-digest]').trigger('click');
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(view.get('#map-digest [role=status]').text()).toBe('No card surfaced here today. All results are under TURN CARDS.');
});
