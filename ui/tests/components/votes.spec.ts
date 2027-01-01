/** The votes beside Laya, drawn: the rack's button and its panel, and the MODELS DISAGREE view with its grades, undo and score.
 *  Every turn is invented. */
import { flushPromises, mount, type DOMWrapper } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { VotesRow, VotesScore } from '@tldrack/schemas/laya-review.ts';
import fixture from '../../../schemas/tests/fixtures/votes.json';
import VotesSwitch from '../../src/agent-rack/VotesSwitch.vue';
import type { VoterStatuses, VotesView } from '../../src/agent-rack/votes-client.ts';
import { on_votes_graded } from '../../src/agent-rack/votes-channel.ts';
import { relock_local_access, unlock_local_access } from '../../src/engine/terminal/local-network-gate.ts';
import LayaReviewDeck from '../../src/laya-review/LayaReviewDeck.vue';
import LayaVotesList from '../../src/laya-review/LayaVotesList.vue';
import { NO_THREADS } from '../../src/laya-review/turn-context.ts';

beforeEach(() => {
    HTMLElement.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    relock_local_access();
    window.history.replaceState(null, '', '/');
});

// ── the button and its panel ─────────────────────────────────────────────────

const QUIET = { why: null, since: null, waiting: null, dropped: null, last_vote_at: null };
type Kev = VoterStatuses['kev']['state'];
type Opus = VoterStatuses['opus']['state'];
const voters_of = (kev: Kev, opus: Opus): VoterStatuses => ({
    kev: { state: kev, ...QUIET, memory_bytes: null },
    opus: { state: opus, ...QUIET, calls_today: 0, votes_today: 0 },
});
const view_of = (kev: Kev, opus: Opus, more: Partial<VotesView> = {}): VotesView => ({
    voters: voters_of(kev, opus),
    ungraded: 0,
    pressing: { kev: null, opus: null },
    stale: false,
    ...more,
});

test('the button opens the panel and flips nothing; each switch asks for one voter', async () => {
    const view = mount(VotesSwitch, { props: { votes: view_of('off', 'off') }, attachTo: document.body });
    const button = view.get('.votes__button');
    const panel = view.get('#rack-votes');
    expect(button.attributes('aria-label')).toBe('Votes off');
    expect(panel.isVisible()).toBe(false);
    await button.trigger('click');
    expect(button.attributes('aria-expanded')).toBe('true');
    expect(panel.isVisible()).toBe(true);
    expect(view.emitted('press')).toEqual([['read']]);
    expect(panel.text()).toMatch(/^Extra votes for training\. Laya still sets every mark\./);

    const [kev, opus] = panel.findAll<HTMLInputElement>('[role="switch"]');
    expect([kev!.element.checked, opus!.element.checked]).toEqual([false, false]);
    expect(panel.findAll('.st-switch__word').map((word) => word.text())).toEqual(['OFF', 'OFF']);
    expect(document.getElementById(opus!.attributes('aria-describedby')!)?.textContent).toMatch(/to Anthropic/);
    await opus!.setValue(true);
    expect(view.emitted('press')?.[1]).toEqual(['{"voter":"opus","on":true}']);
    expect(opus!.element.checked, 'it moves only when the bridge says so').toBe(false);
    await view.setProps({ votes: view_of('off', 'off', { pressing: { kev: null, opus: true } }) });
    expect(panel.text()).toContain('Turning on.');
    await view.setProps({ votes: view_of('off', 'waiting_for_batch') });
    expect([kev!.element.checked, opus!.element.checked]).toEqual([false, true]);
    expect(button.attributes('aria-label')).toBe('Opus');
    await kev!.setValue(true);
    expect(view.emitted('press')?.[2]).toEqual(['{"voter":"kev","on":true}']);

    await kev!.trigger('keydown', { key: 'Escape' });
    expect(panel.isVisible()).toBe(false);
    expect(document.activeElement).toBe(button.element);
    view.unmount();
});

test('a voter that cannot run has no row, and with neither there is nothing', async () => {
    const view = mount(VotesSwitch, { props: { votes: view_of('unavailable', 'off') } });
    expect(view.findAll('[role="switch"]').map((each) => each.attributes('aria-label'))).toEqual(['Opus 5.6']);
    expect(view.text()).not.toContain('Kev');
    await view.setProps({ votes: view_of('off', 'off', { stale: true }) });
    expect(view.text()).toContain('did not answer');
    await view.setProps({ votes: view_of('unavailable', 'unavailable') });
    expect(view.find('button').exists()).toBe(false);
    expect(view.find('#rack-votes').exists()).toBe(false);
});

test('the count opens the view in Laya Review', async () => {
    const popup = { location: { origin: 'null', pathname: 'blank', href: '' }, focus: vi.fn(), postMessage: vi.fn() };
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window);
    const view = mount(VotesSwitch, { props: { votes: view_of('voting', 'off', { ungraded: 3 }) } });
    const count = view.get('.votes__count');
    expect(count.text()).toBe('≠3');
    await count.trigger('click');
    expect(popup.location.href).toMatch(/\/review\.html\?view=votes$/);
    expect(view.emitted('press')).toBeUndefined();
});

// ── the view ─────────────────────────────────────────────────────────────────

const first = fixture.list_reply.rows[0] as unknown as VotesRow;
const turn = (n: number, text: string, group: VotesRow['group'], [laya, kev, opus]: [boolean, boolean, boolean | null]): VotesRow => ({
    ...first,
    key: `${n}`.padStart(16, '0'),
    decision_id: `20261230T1710${`${n}`.padStart(2, '0')}-${`${n}`.padStart(12, '0')}`,
    text,
    text_chars: text.length,
    laya_checked: laya,
    kev: { ...first.kev!, checked: kev },
    opus: opus === null ? null : { ...first.opus!, checked: opus },
    waiting: opus === null ? ['opus'] : [],
    group,
});
const TURNS = [
    turn(1, 'The export works. Its help page is next.', 'missed', [true, true, false]),
    turn(2, 'All three checks passed.', 'agreed', [true, true, true]),
    turn(3, 'Shall I rename the column?', 'differ', [false, true, null]),
];
const envelope = { v: 1, ok: true, message: 'ok' };

/** A bridge that keeps the grades it is sent, and scores them as the plugin does (`votes.py` `score`). */
function bridge(voters = voters_of('waiting_for_batch', 'waiting_for_batch'), rows = TURNS) {
    const grades = new Map<string, VotesRow['operator']>();
    const calls: { route: string; body: unknown }[] = [];
    const live = () => rows.map((row) => ({ ...row, operator: grades.get(row.key) ?? null }));
    const said = (row: VotesRow) => [row.laya_checked, row.kev?.checked, row.opus?.checked];
    const right = (names: number[], who: number, agree = false, want = true): number =>
        live().filter((row) => {
            const answers = names.map((name) => said(row)[name]);
            if (answers.includes(undefined) || typeof row.operator?.open !== 'boolean') return false;
            return (new Set(answers).size === 1) === agree && (said(row)[who] !== row.operator.open) === want;
        }).length;
    const score = (): VotesScore => ({
        kev: {
            turns: 9,
            differ: { turns: 1, laya_right: right([0, 1], 0), kev_right: right([0, 1], 1) },
            agreed: { turns: 2, both_right: right([0, 1], 0, true), both_wrong: right([0, 1], 0, true, false) },
        },
        opus: {
            turns: 7,
            differ: { turns: 1, laya_right: right([0, 2], 0), opus_right: right([0, 2], 2) },
            agreed: { turns: 1, both_right: right([0, 2], 0, true), both_wrong: right([0, 2], 0, true, false) },
        },
        all: {
            turns: 7,
            differ: { turns: 1, laya_right: right([0, 1, 2], 0), kev_right: right([0, 1, 2], 1), opus_right: right([0, 1, 2], 2) },
            agreed: { turns: 1, all_right: right([0, 1, 2], 0, true), all_wrong: right([0, 1, 2], 0, true, false) },
        },
    });
    /** `held`: the next write waits for it. `refuses`: the next write is refused with these words. */
    const bridge_state: { down: boolean; held: Promise<void> | null; refuses: string | null } = { down: false, held: null, refuses: null };
    vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
        const route = new URL(input).pathname.replace('/plugin/laya/', '');
        const body = init?.body ? JSON.parse(String(init.body)) : null;
        calls.push({ route, body });
        if (route === 'votes') {
            const ungraded = live().filter((row) => !row.operator && row.group !== 'agreed').length;
            return Response.json({ ...envelope, voters, ungraded });
        }
        if (route === 'review/votes') {
            if (bridge_state.down) return Response.json({ error: 'broken' }, { status: 500 });
            return Response.json({ ...envelope, rows: live(), total: rows.length, score: score(), sources: {}, generated_at: first.at });
        }
        if (body) await bridge_state.held;
        if (body && bridge_state.refuses) {
            return Response.json({ v: 1, ok: false, message: bridge_state.refuses, code: 'busy', answer: null, card: null }, { status: 503 });
        }
        if (route === 'review/answer') {
            const open = body.answer === 'skip' ? null : (body.answer === 'agree') === body.reference_open;
            const answer = {
                answer_id: `a_${body.key}`,
                key: body.key,
                answer: body.answer,
                open,
                ...(body.needs ? { needs: body.needs } : {}),
            };
            grades.set(body.key, answer as VotesRow['operator']);
            return Response.json({ ...envelope, answer, stats: null, card: null });
        }
        if (route === 'review/undo') {
            grades.delete(body.answer_id.slice(2));
            return Response.json({ ...envelope, answer: null, stats: null, card: null });
        }
        if (route.endsWith('threads')) return Response.json(NO_THREADS);
        return Response.json({ error: 'Unknown route' }, { status: 404 });
    });
    unlock_local_access();
    return { calls, bridge_state };
}

async function list(voters = voters_of('waiting_for_batch', 'waiting_for_batch'), rows?: VotesRow[]) {
    const { calls, bridge_state } = bridge(voters, rows);
    const view = mount(LayaVotesList, { props: { voters, refresh: 0, explain: false, embedded: true }, attachTo: document.body });
    await flushPromises();
    const key = async (code: string) => {
        window.dispatchEvent(new KeyboardEvent('keydown', { code }));
        await flushPromises();
    };
    const lines = () => view.findAll('.kl-turn').map((row) => row.text());
    const on = () => view.findAll('.kl-turn').findIndex((row) => row.classes('kl-turn--open'));
    const writes = () => calls.filter(({ body }) => body !== null);
    return { view, calls, bridge_state, key, lines, on, writes };
}

test('each turn shows all three answers, what Laya called done and Opus did not stands first, and an agreed one is not named before its grade', async () => {
    const { view, lines, on, key } = await list();
    expect(view.text()).toContain('No score yet');
    expect(view.findAll('.kl-head').map((head) => head.text())).toEqual(['LAYA SAID ✅, OPUS DID NOT', 'MORE TURNS TO GRADE']);
    expect(view.findAll('.kl-part').map((part) => part.findAll('.kl-turn').length)).toEqual([1, 2]);
    expect(on()).toBe(0);
    expect(lines()[0]).toMatch(/Laya\s*✅.*Kev\s*✅.*Opus\s*not ✅/s);
    expect(lines()[1]).toMatch(/Laya ✅.*Kev ✅.*Opus ✅/s);
    expect(lines()[2]).toMatch(/Laya not ✅.*Kev ✅.*Opus waiting/s);
    expect(view.text()).not.toMatch(/\bagreed?\b/i);
    await key('KeyJ');
    await key('KeyD');
    expect(lines()[1]).toContain('all agreed · all right');
});

test('the page’s keys grade, the score follows, and undo takes the last one back', async () => {
    const { view, key, on, writes, lines } = await list();
    await key('KeyN'); // the first turn was open: Opus's "not ✅" was right
    expect(on()).toBe(1);
    expect(view.text()).toContain('Right: Laya 0 · Kev 0 · Opus 1');
    expect(lines()[0]).toContain('Opus right');
    expect(view.findAll('.kl-part')[0]!.findAll('.kl-turn'), 'it keeps its place').toHaveLength(1);
    await key('KeyR');
    expect(lines()[1]).toContain('all agreed · all wrong');
    expect(on()).toBe(2);
    await key('KeyU');
    expect(on()).toBe(1);
    expect(view.text()).not.toContain('all wrong');
    await key('KeyS');
    await key('KeyB');
    expect(view.get('.kl-score').text(), 'one line at the top').toBe('Right: Laya 0 · Kev 0 · Opus 1');
    await view.setProps({ explain: true });
    expect(view.get('.lr-explain').text(), 'the others behind EXPLAIN').toContain('Right: Laya 0 · Kev 1.');
    expect(view.text()).toContain('Every turn here is graded');
    const [one, two] = TURNS.map(({ key: k }) => k);
    const answer = { surface: 'agent_open_work', answer: 'flip', reference_open: false, via: 'votes' };
    expect(writes().slice(0, 3)).toEqual([
        { route: 'review/answer', body: { ...answer, key: one, needs: 'you' } },
        { route: 'review/answer', body: { ...answer, key: two, needs: 'running' } },
        { route: 'review/undo', body: { surface: 'agent_open_work', answer_id: `a_${two}` } },
    ]);
    expect(view.emitted('graded')).toHaveLength(5);
    await view.setProps({ refresh: 1 });
    await flushPromises();
    expect(view.findAll('.kl-part'), 'read again, they are all one graded run').toHaveLength(1);
});

test('a press grades too, a changed mind takes the first answer back, and a refresh keeps the turn being read', async () => {
    let now = 5000;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const { view, on, writes, calls } = await list();
    await view.get('[data-verdict="done"].lr-grade').trigger('click');
    await flushPromises();
    await view.findAll('.kl-row')[0]!.trigger('click');
    await flushPromises();
    expect(on()).toBe(0);
    await view.get('[data-verdict="you"].lr-grade').trigger('click');
    expect(writes(), 'the second tap of a double tap on the header is no grade').toHaveLength(1);
    now += 1000;
    await view.get('[data-verdict="you"].lr-grade').trigger('click');
    await flushPromises();
    expect(writes().map(({ route }) => route)).toEqual(['review/answer', 'review/undo', 'review/answer']);
    const reading = () => view.get('.kl-turn--open').attributes('data-id');
    const before = { at: reading(), reads: calls.length };
    await view.setProps({ refresh: 1 });
    await flushPromises();
    expect(calls.length).toBeGreaterThan(before.reads);
    expect(reading()).toBe(before.at);
});

const chip = (row: DOMWrapper<Element>) => row.get('.kl-row__state').text();

test('one button opens a turn and closes it, and stays the same button in the same place', async () => {
    const { view, on, key, writes, lines } = await list();
    const header = view.findAll<HTMLButtonElement>('.kl-row')[0]!;
    const said = header.text();
    expect([on(), header.attributes('aria-expanded')]).toEqual([0, 'true']);
    expect(view.find(`#${header.attributes('aria-controls')}`).exists()).toBe(true);
    header.element.focus();
    await header.trigger('click');
    await flushPromises();
    expect([on(), header.attributes('aria-expanded'), header.attributes('aria-controls')]).toEqual([-1, 'false', undefined]);
    expect(view.findAll('.kl-row')[0]!.element, 'never drawn anew').toBe(header.element);
    expect(header.text(), 'the same words').toBe(said);
    expect(document.activeElement).toBe(header.element);
    expect(view.find('.lr-grades').exists(), 'no grade bar').toBe(false);
    for (const code of ['KeyD', 'KeyB', 'KeyR', 'KeyN', 'KeyS']) await key(code);
    expect(writes(), 'and no grade key').toEqual([]);

    await view.setProps({ refresh: 1 });
    await flushPromises();
    expect(on(), 'a re-read opens none').toBe(-1);
    expect(lines()).toHaveLength(3);
    await header.trigger('click');
    await flushPromises();
    expect(on()).toBe(0);
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape' }));
    await flushPromises();
    expect([on(), document.activeElement]).toEqual([-1, header.element]);
    view.unmount();
});

test('with every turn closed J and K go on from the last one, and focus goes along', async () => {
    const { view, on, key } = await list();
    const headers = view.findAll<HTMLButtonElement>('.kl-row');
    await headers[1]!.trigger('click');
    await headers[1]!.trigger('click');
    headers[1]!.element.focus();
    expect(on()).toBe(-1);
    await key('KeyJ');
    expect([on(), document.activeElement]).toEqual([2, headers[2]!.element]);
    await key('Enter');
    expect(on(), 'Enter closes too').toBe(-1);
    await key('KeyK');
    expect([on(), document.activeElement]).toEqual([1, headers[1]!.element]);
    view.unmount();
});

test('the header says a grade is on its way, then takes it before any re-read, and gives it back on undo', async () => {
    const { view, on, key, bridge_state, calls } = await list();
    const turns = view.findAll('.kl-turn');
    expect(turns.map(chip)).toEqual(['To grade', 'To grade', 'To grade']);
    expect(view.get('.kl-counts').text()).toBe('0 graded · 3 to grade');
    let let_go = (): void => {};
    bridge_state.held = new Promise((resolve) => (let_go = resolve));
    await key('KeyN');
    expect(chip(turns[0]!)).toBe('Sending NEEDS YOU…');
    expect([on(), view.get('.kl-counts').text()], 'nothing is claimed yet').toEqual([0, '0 graded · 3 to grade']);
    await turns[2]!.get('.kl-row').trigger('click');
    expect(on(), 'and no other turn opens meanwhile').toBe(0);
    const scrolled = vi.mocked(HTMLElement.prototype.scrollIntoView).mock;
    const reads = calls.filter(({ route }) => route === 'review/votes').length;
    let_go();
    await flushPromises();
    expect(chip(turns[0]!)).toMatch(/^✓ You: NEEDS YOU\s*Opus right$/);
    expect(turns[0]!.get('.kl-row').classes()).toContain('kl-row--graded');
    expect(turns[0]!.get('.kl-row').attributes('data-verdict')).toBe('you');
    expect(view.get('.kl-counts').text()).toBe('1 graded · 2 to grade');
    expect(calls.filter(({ route }) => route === 'review/votes'), 'only the score is read again').toHaveLength(reads + 1);
    expect(on()).toBe(1);
    expect(scrolled.instances[0], 'the graded turn comes into view first').toBe(turns[0]!.get('.kl-row').element);

    bridge_state.held = new Promise((resolve) => (let_go = resolve));
    await key('KeyU');
    expect(chip(turns[0]!)).toBe('Taking it back…');
    let_go();
    await flushPromises();
    expect(chip(turns[0]!)).toBe('To grade');
    expect(view.get('.kl-counts').text()).toBe('0 graded · 3 to grade');
    view.unmount();
});

test('a grade that fails says so on the header, and the next one that lands clears it', async () => {
    const { view, on, key, bridge_state } = await list();
    const turns = view.findAll('.kl-turn');
    bridge_state.refuses = 'The log is busy';
    await key('KeyD');
    expect(on()).toBe(0);
    expect(turns[0]!.get('.kl-row__failed').text()).toMatch(/^Not graded: .*The log is busy/);
    expect([chip(turns[0]!), view.get('.kl-counts').text()]).toEqual(['To grade', '0 graded · 3 to grade']);
    bridge_state.refuses = null;
    await key('KeyD');
    expect(view.find('.kl-row__failed').exists()).toBe(false);
    expect(chip(turns[0]!)).toMatch(/^✓ You: DONE\s*Laya and Kev right$/);
    bridge_state.refuses = 'The log is busy';
    await key('KeyU');
    expect(turns[0]!.get('.kl-row__failed').text()).toMatch(/^Not taken back: /);
    expect(chip(turns[0]!), 'the grade still stands').toContain('✓ You: DONE');
    view.unmount();
});

test('an undo with every turn closed opens none', async () => {
    const { view, on, key } = await list();
    await key('KeyN');
    await view.findAll('.kl-row')[1]!.trigger('click');
    await key('KeyU');
    expect([on(), chip(view.findAll('.kl-turn')[0]!)]).toEqual([-1, 'To grade']);
    view.unmount();
});

test('a next turn too far below waits until the grade was seen', async () => {
    const { view, on, key } = await list();
    await key('KeyJ');
    await key('KeyD');
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    await key('KeyN'); // the last turn: what is left stands above it
    expect([on(), chip(view.findAll('.kl-turn')[2]!)]).toEqual([2, expect.stringContaining('✓ You: NEEDS YOU')]);
    vi.advanceTimersByTime(600);
    vi.useRealTimers();
    await flushPromises();
    expect(on()).toBe(0);
    view.unmount();
});

test('an empty list is plain, and a list that cannot be read offers a retry', async () => {
    const none = await list(voters_of('off', 'off'), []);
    expect(none.view.text()).toContain('NOTHING LEFT TO SHOW');
    none.view.unmount();
    const { view, bridge_state } = await list();
    bridge_state.down = true;
    await view.setProps({ refresh: 1 });
    await flushPromises();
    expect(view.findAll('button').some((b) => b.text() === 'RETRY')).toBe(true);
    expect(view.find('.kl-turn').exists()).toBe(false);
});

// ── the page around it ───────────────────────────────────────────────────────

async function page(voters: VoterStatuses) {
    window.history.replaceState(null, '', '/review.html?view=kev'); // a link from before Opus voted too
    const { calls } = bridge(voters);
    const view = mount(LayaReviewDeck);
    await vi.dynamicImportSettled();
    await flushPromises();
    const tab = () => view.findAll('.lr-views button').find((b) => b.text().includes('DISAGREE'));
    return { view, calls, tab };
}

test('the view opens by its old link too, with its count, and the count follows a grade', async () => {
    const heard = vi.fn();
    const stop = on_votes_graded(heard);
    const { view, tab } = await page(voters_of('unavailable', 'voting'));
    expect(tab()?.text()).toBe('MODELS DISAGREE2');
    expect(tab()?.attributes('aria-pressed')).toBe('true');
    window.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyD' }));
    await flushPromises();
    expect(tab()?.text()).toBe('MODELS DISAGREE1');
    await vi.waitFor(() => expect(heard, 'and the rack is told').toHaveBeenCalledOnce());
    stop();
    expect(window.location.search).toContain('view=kev');
    expect(view.text()).toContain('Right: Laya 1 · Kev 1 · Opus 0');
});

test('where no voter can run there is no such view, and its link opens the deck', async () => {
    const { view, tab } = await page(voters_of('unavailable', 'unavailable'));
    expect(tab()).toBeUndefined();
    expect(view.findAll('.lr-views button')[0]!.attributes('aria-pressed')).toBe('true');
    expect(window.location.search).not.toContain('kev');
});
