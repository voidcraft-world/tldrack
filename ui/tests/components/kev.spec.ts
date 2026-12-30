/** Kev beside Laya, drawn: the rack's switch, and the KEV ≠ LAYA view with its grades, undo and score. Every turn is invented. */
import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { KevDifferenceRow, KevScore } from '@tldrack/schemas/laya-review.ts';
import fixture from '../../../schemas/tests/fixtures/kev-votes.json';
import KevSwitch from '../../src/agent-rack/KevSwitch.vue';
import type { KevView } from '../../src/agent-rack/kev-client.ts';
import { relock_local_access, unlock_local_access } from '../../src/engine/terminal/local-network-gate.ts';
import LayaKevList from '../../src/laya-review/LayaKevList.vue';
import LayaReviewDeck from '../../src/laya-review/LayaReviewDeck.vue';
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

// ── the switch ───────────────────────────────────────────────────────────────

const view_of = (state: KevView['status']['state'], more: Partial<KevView> = {}): KevView => ({
    status: { state, why: null, memory_bytes: null },
    ungraded: 0,
    pressing: null,
    ...more,
});

test('the switch asks for the other state, waits while a press is out, and is gone where Kev cannot run', async () => {
    const view = mount(KevSwitch, { props: { kev: view_of('off') } });
    expect(view.text()).toBe('Kev off');
    expect(view.get('button').attributes('aria-pressed')).toBe('false');
    await view.get('button').trigger('click');
    await view.setProps({ kev: view_of('off', { pressing: true }) });
    expect(view.text()).toBe('Kev starting');
    expect(view.get('button').element.disabled).toBe(true);
    await view.setProps({ kev: view_of('on') });
    await view.get('button').trigger('click');
    expect(view.emitted('press')).toEqual([['on'], ['off']]);
    await view.setProps({ kev: view_of('unavailable') });
    expect(view.find('button').exists()).toBe(false);
});

test('the count opens the view in Laya Review', async () => {
    const popup = { location: { origin: 'null', pathname: 'blank', href: '' }, focus: vi.fn(), postMessage: vi.fn() };
    vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window);
    const view = mount(KevSwitch, { props: { kev: view_of('on', { ungraded: 3 }) } });
    const count = view.findAll('button')[1]!;
    expect(count.text()).toBe('≠3');
    await count.trigger('click');
    expect(popup.location.href).toMatch(/\/review\.html\?view=kev$/);
    expect(view.emitted('press')).toBeUndefined();
});

// ── the view ─────────────────────────────────────────────────────────────────

const first = fixture.list_reply.rows[0] as unknown as KevDifferenceRow;
const turn = (n: number, text: string, laya: boolean, kev: boolean): KevDifferenceRow => ({
    ...first,
    key: `${n}`.padStart(16, '0'),
    decision_id: `20261230T1710${`${n}`.padStart(2, '0')}-${`${n}`.padStart(12, '0')}`,
    text,
    text_chars: text.length,
    laya_checked: laya,
    kev: { ...first.kev, checked: kev },
});
const TURNS = [
    turn(1, 'The export works. Its help page is next.', true, false),
    turn(2, 'All three checks passed.', true, true),
    turn(3, 'Shall I rename the column?', false, true),
];
const envelope = { v: 1, ok: true, message: 'ok' };

/** A bridge that keeps the grades it is sent, and scores them as the plugin does (`kev_votes.py` `score`). */
function bridge(state = 'on', rows = TURNS) {
    const grades = new Map<string, KevDifferenceRow['operator']>();
    const calls: { route: string; body: unknown }[] = [];
    const live = () => rows.map((row) => ({ ...row, operator: grades.get(row.key) ?? null }));
    const right = (agree: boolean, who: (row: KevDifferenceRow) => boolean, want = true): number =>
        live().filter((r) => (r.laya_checked === r.kev.checked) === agree && r.operator && (who(r) !== r.operator.open) === want).length;
    const score = (): KevScore => ({
        turns: 9,
        differ: { turns: 2, laya_right: right(false, (r) => r.laya_checked), kev_right: right(false, (r) => r.kev.checked) },
        agreed: { turns: 1, both_right: right(true, (r) => r.kev.checked), both_wrong: right(true, (r) => r.kev.checked, false) },
    });
    const bridge_state = { down: false };
    vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
        const route = new URL(input).pathname.replace('/plugin/laya/', '');
        const body = init?.body ? JSON.parse(String(init.body)) : null;
        calls.push({ route, body });
        if (route === 'kev') {
            const ungraded = live().filter((r) => !r.operator && r.laya_checked !== r.kev.checked).length;
            return Response.json({ ...envelope, status: { state, why: null, memory_bytes: null }, ungraded });
        }
        if (route === 'review/kev') {
            if (bridge_state.down) return Response.json({ error: 'broken' }, { status: 500 });
            return Response.json({ ...envelope, rows: live(), total: rows.length, score: score(), sources: {}, generated_at: first.at });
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
            grades.set(body.key, answer as KevDifferenceRow['operator']);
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

async function list(state?: string, rows?: KevDifferenceRow[]) {
    const { calls, bridge_state } = bridge(state, rows);
    const status = { state: (state ?? 'on') as 'on', why: null, memory_bytes: null };
    const view = mount(LayaKevList, { props: { status, refresh: 0, explain: false, embedded: true }, attachTo: document.body });
    await flushPromises();
    const key = async (code: string) => {
        window.dispatchEvent(new KeyboardEvent('keydown', { code }));
        await flushPromises();
    };
    const lines = () => view.findAll('.lr-turn').map((row) => row.text());
    const on = () => view.findAll('.lr-turn').findIndex((row) => row.classes('lr-turn--on'));
    const writes = () => calls.filter(({ body }) => body !== null);
    return { view, calls, bridge_state, key, lines, on, writes };
}

test('each turn shows both answers, and an agreed one is not named before its grade', async () => {
    const { view, lines, on, key } = await list();
    expect(view.text()).toContain('Nothing graded yet · 9 turns compared, 2 differ');
    expect(on()).toBe(0);
    expect(lines()[0]).toMatch(/Laya\s*✅.*Kev\s*not ✅/s);
    expect(lines()[1]).toMatch(/Laya ✅.*Kev ✅/s);
    expect(lines()[2]).toMatch(/Laya not ✅.*Kev ✅/s);
    expect(view.text()).not.toMatch(/agree/i);
    await key('KeyJ');
    await key('KeyD');
    expect(lines()[1]).toContain('both agreed · both right');
});

test('the page’s keys grade, the score follows, and undo takes the last one back', async () => {
    const { view, key, on, writes, lines } = await list();
    await key('KeyN'); // the first turn was open: Kev's "not ✅" was right
    expect(on()).toBe(1);
    expect(view.text()).toContain('Kev right 1 · Laya right 0');
    expect(lines()[0]).toContain('Kev right');
    await key('KeyR');
    expect(view.text()).toContain('both right 0 · both wrong 1');
    expect(on()).toBe(2);
    await key('KeyU');
    expect(on()).toBe(1);
    expect(view.text()).not.toContain('both wrong');
    await key('KeyS');
    await key('KeyB');
    expect(view.text()).toContain('Kev right 2 · Laya right 0');
    expect(view.text()).toContain('Every turn here is graded');
    const [one, two] = TURNS.map(({ key: k }) => k);
    expect(writes().slice(0, 3)).toEqual([
        { route: 'review/answer', body: { surface: 'agent_open_work', key: one, answer: 'flip', reference_open: false, needs: 'you' } },
        { route: 'review/answer', body: { surface: 'agent_open_work', key: two, answer: 'flip', reference_open: false, needs: 'running' } },
        { route: 'review/undo', body: { surface: 'agent_open_work', answer_id: `a_${two}` } },
    ]);
    expect(view.emitted('graded')).toHaveLength(5);
});

test('a press grades too, a changed mind takes the first answer back, and a refresh keeps the turn being read', async () => {
    const { view, on, writes, calls } = await list();
    await view.get('[data-verdict="done"].lr-grade').trigger('click');
    await flushPromises();
    await view.findAll('.kl-row')[0]!.trigger('click');
    await flushPromises();
    expect(on()).toBe(0);
    await view.get('[data-verdict="you"].lr-grade').trigger('click');
    await flushPromises();
    expect(writes().map(({ route }) => route)).toEqual(['review/answer', 'review/undo', 'review/answer']);
    const before = { at: on(), reads: calls.length };
    await view.setProps({ refresh: 1 });
    await flushPromises();
    expect(calls.length).toBeGreaterThan(before.reads);
    expect(on()).toBe(before.at);
});

test('an empty list is plain, and a list that cannot be read offers a retry', async () => {
    const none = await list('off', []);
    expect(none.view.text()).toContain('NOTHING LEFT TO SHOW');
    none.view.unmount();
    const { view, bridge_state } = await list();
    bridge_state.down = true;
    await view.setProps({ refresh: 1 });
    await flushPromises();
    expect(view.findAll('button').some((b) => b.text() === 'RETRY')).toBe(true);
    expect(view.find('.lr-turn').exists()).toBe(false);
});

// ── the page around it ───────────────────────────────────────────────────────

async function page(state: string) {
    window.history.replaceState(null, '', '/review.html?view=kev');
    const { calls } = bridge(state);
    const view = mount(LayaReviewDeck);
    await vi.dynamicImportSettled();
    await flushPromises();
    const tab = () => view.findAll('.lr-views button').find((b) => b.text().includes('KEV'));
    return { view, calls, tab };
}

test('the view opens by its own link, with its count, and the count follows a grade', async () => {
    const { view, tab } = await page('on');
    expect(tab()?.text()).toBe('KEV ≠ LAYA2');
    expect(tab()?.attributes('aria-pressed')).toBe('true');
    window.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyD' }));
    await flushPromises();
    expect(tab()?.text()).toBe('KEV ≠ LAYA1');
    expect(window.location.search).toContain('view=kev');
    expect(view.text()).toContain('Laya right 1');
});

test('where Kev cannot run there is no such view, and its link opens the deck', async () => {
    const { view, tab } = await page('unavailable');
    expect(tab()).toBeUndefined();
    expect(view.findAll('.lr-views button')[0]!.attributes('aria-pressed')).toBe('true');
    expect(window.location.search).not.toContain('kev');
});
