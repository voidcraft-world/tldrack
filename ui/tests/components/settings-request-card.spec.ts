/** The card of an agent's request to change settings, drawn: what one press sends, and that no press lands on what has just
 *  changed. Its words: tests/unit/settings-requests-view.test.ts. Every setting is invented. */
import type { SettingsRequest, SettingsRequestLine } from '@tldrack/schemas/settings.ts';
import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import SettingsRequestCard from '../../src/agent-rack/SettingsRequestCard.vue';
import type { SettingsRequestsView, ShownRequest } from '../../src/agent-rack/settings-requests-client.ts';
import SettingsPage from '../../src/settings/SettingsPage.vue';

beforeEach(() => void vi.useFakeTimers());
afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

const line = (key: string, over: Partial<SettingsRequestLine> = {}): SettingsRequestLine => ({
    key, seen: false, asked: true, gone: false, now: false, title: key, does: `What ${key} does.`, cost: `What ${key} costs.`, marks: [],
    applies: 'now', pending: false, scope: 'bridge', client: null, device: null, outcome: null, note: null, ...over,
});
const lamp = line('lamp');
const opus = line('opus', { marks: ['spends'] });
const shown = (id: string, lines: SettingsRequestLine[], over: Partial<SettingsRequest> = {}): ShownRequest => ({
    request: {
        id, session: 'vc-3', lineage: 'l', reason: '<b>The shelf</b> is dark', state: 'open', created_at: 1, expires_at: 2, closed_at: null,
        lines, settled: false, restart_due: false, ...over,
    },
    pressing: null,
    problem: null,
});
const view_of = (...requests: ShownRequest[]): SettingsRequestsView => ({ client: null, requests });
const draw = (view: SettingsRequestsView, more: object = {}) =>
    mount(SettingsRequestCard, { props: { view, restart_href: '#plugins', ...more }, attachTo: document.body });
type Card = ReturnType<typeof draw>;
const button = (card: Card, text: string) => card.findAll('button').find((each) => each.text() === text)!;
const pressed = (card: Card) => (card.emitted('press') ?? []).map(([value]) => JSON.parse(String(value)));
async function settled(card: Card): Promise<void> {
    vi.advanceTimersByTime(1_000);
    await card.vm.$nextTick();
}

test('one change is one named press; the reason is plain text; a row opens to its owner’s words', async () => {
    const card = draw(view_of(shown('r1', [lamp])), { names: { l: { session: 'vc-3', title: 'Shelf work' }, other: { session: 'vc-3', title: 'Not it' } } });
    await settled(card);
    expect(card.find('input[type=checkbox]').exists()).toBe(false);
    expect(card.get('q').text()).toBe('<b>The shelf</b> is dark');
    expect(card.get('.asks__who').text()).toContain('Shelf work');
    expect(card.get('[role=status]').text()).toContain('vc-3: Asks to change 1 setting');
    await card.get('.sd-cell__name').trigger('click');
    expect(card.get('.sd-detail').text()).toContain('What lamp costs.');
    await card.get('.sd-cell__name').trigger('click');
    expect(card.find('.sd-detail').exists()).toBe(false);
    await button(card, 'Turn on lamp').trigger('click');
    await button(card, 'Dismiss').trigger('click');
    expect(pressed(card)).toEqual([{ id: 'r1', accept: ['lamp'] }, { id: 'r1', dismiss: true }]);
});

test('several have a tick each; the marked one starts without, its cost in sight', async () => {
    const card = draw(view_of(shown('r1', [lamp, opus])));
    await settled(card);
    const ticks = card.findAll<HTMLInputElement>('input[type=checkbox]');
    expect(ticks.map((tick) => [tick.attributes('aria-label'), tick.element.checked])).toEqual([['lamp', true], ['opus', false]]);
    expect(card.get('.asks__cost').text()).toBe('What opus costs.');
    await ticks[1]!.setValue(true);
    await button(card, 'Apply 2').trigger('click');
    expect(pressed(card)).toEqual([{ id: 'r1', accept: ['lamp', 'opus'] }]);
    await ticks[0]!.setValue(false);
    await ticks[1]!.setValue(false);
    await button(card, 'Apply 0').trigger('click');
    expect(pressed(card)).toHaveLength(1);
});

test('no button takes a press for a moment after anything changed by itself', async () => {
    const card = draw(view_of(shown('r1', [lamp])));
    await button(card, 'Turn on lamp').trigger('click');
    expect(pressed(card)).toEqual([]);
    await settled(card);
    expect(button(card, 'Turn on lamp').attributes('aria-disabled')).toBe('false');
    // Replaced by another request, whose button is where the first one's was.
    await card.setProps({ view: view_of(shown('r2', [opus])) });
    await button(card, 'Turn on opus').trigger('click');
    expect(pressed(card)).toEqual([]);
    await settled(card);
    await button(card, 'Turn on opus').trigger('click');
    expect(pressed(card)).toEqual([{ id: 'r2', accept: ['opus'] }]);
    // The value of a line moved.
    await card.setProps({ view: view_of(shown('r2', [{ ...opus, now: true }])) });
    await button(card, 'Dismiss').trigger('click');
    expect(pressed(card)).toHaveLength(1);
});

test('no tick takes one either: a tap that was meant for the old card leaves the new one’s marked row unticked', async () => {
    const card = draw(view_of(shown('r1', [lamp, line('fan')])));
    await settled(card);
    await card.setProps({ view: view_of(shown('r2', [lamp, opus])) });
    const box = card.findAll<HTMLInputElement>('input[type=checkbox]')[1]!;
    expect(box.attributes('aria-disabled')).toBe('true');
    await box.setValue(true);
    expect(box.element.checked).toBe(false);
    await settled(card);
    await button(card, 'Apply 1').trigger('click');
    expect(pressed(card)).toEqual([{ id: 'r2', accept: ['lamp'] }]);
    await box.setValue(true);
    expect(button(card, 'Apply 2').exists()).toBe(true);
});

test('the card has the name its session has now, and nothing of another session that took the old one', async () => {
    const card = draw(view_of(shown('r1', [lamp])), { names: { l: { session: 'billing', title: null }, new: { session: 'vc-3', title: 'Not it' } } });
    expect(card.get('.asks__who').text()).toBe('billing');
    await card.setProps({ names: { new: { session: 'vc-3', title: 'Not it' } } });
    expect(card.get('.asks__who').text()).toBe('vc-3');
});

test('the keyboard is on CLOSE also when the card lost the focus on the way, but is not taken from elsewhere', async () => {
    const elsewhere = document.body.appendChild(document.createElement('input'));
    for (const taken of [false, true]) {
        const card = draw(view_of(shown('r1', [lamp])));
        await settled(card);
        const accept = card.get<HTMLButtonElement>('.asks__btn--accept');
        accept.element.focus();
        await accept.trigger('click');
        accept.element.blur(); // as when the canvas moves the card to its other pane
        if (taken) elsewhere.focus();
        await card.setProps({ view: view_of(shown('r1', [line('lamp', { outcome: 'applied' })], { state: 'decided' })) });
        await settled(card);
        expect(document.activeElement).toBe(taken ? elsewhere : button(card, 'Close').element);
        card.unmount();
    }
    elsewhere.remove();
});

test('once over, each row says how it went, the keyboard is on CLOSE, and the restart is a door', async () => {
    const card = draw(view_of(shown('r1', [lamp, opus])));
    await settled(card);
    button(card, 'Apply 1').element.focus();
    await card.setProps({ view: view_of({ ...shown('r1', [lamp, opus]), pressing: 'accept' }) });
    expect(button(card, 'Applying…').attributes('aria-disabled')).toBe('true');
    const over = [line('lamp', { outcome: 'applied', applies: 'restart', pending: true }), { ...opus, outcome: 'failed' as const, note: 'read-only' }];
    await card.setProps({ view: view_of({ ...shown('r1', over, { state: 'decided', restart_due: true }), problem: 'It was not told.' }) });
    await settled(card);
    expect(card.findAll('.asks__state').map((state) => state.text())).toEqual([
        'WAITS FOR A RESTART Saved. It applies at the bridge’s next start.',
        'FAILED read-only',
    ]);
    expect(card.get('[role=alert]').text()).toBe('It was not told.');
    expect(card.get('.asks__restart').attributes('href')).toBe('#plugins');
    expect(document.activeElement?.textContent?.trim()).toBe('Close');
    await button(card, 'Close').trigger('click');
    expect(pressed(card)).toEqual([{ id: 'r1', close: true }]);
});

test('the Settings page draws it above every tab, and a decision makes the open tab read the bridge again', async () => {
    vi.useRealTimers();
    const said: string[] = [];
    let open = true;
    vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
        const { pathname } = new URL(url);
        said.push(`${init.method ?? 'GET'} ${pathname}`);
        if (pathname === '/decision-secret') return Response.json({ secret: 's'.repeat(43) });
        if (pathname === '/settings/requests') return Response.json({ requests: open ? [shown('r1', [lamp]).request] : [] });
        if (pathname === '/settings/browser') return Response.json({ ok: true, settings: 1 });
        if (pathname === '/settings/decide') {
            open = false;
            return Response.json({ ok: true, request: shown('r1', [{ ...lamp, outcome: 'applied' }], { state: 'decided' }).request });
        }
        if (pathname === '/features') return Response.json({ features: [] });
        return Response.json({}, { status: 404 });
    });
    history.replaceState(null, '', '/settings.html#features');
    const page = mount(SettingsPage, { attachTo: document.body });
    await vi.waitFor(() => expect(page.find('#st-panel .asks').exists()).toBe(true));
    await vi.waitFor(() => expect(page.get('.asks__btn--accept').attributes('aria-disabled')).toBe('false'), { timeout: 3_000 });
    const before = said.filter((each) => each === 'GET /features').length;
    await page.get('.asks__btn--accept').trigger('click');
    await vi.waitFor(() => expect(page.get('.asks').text()).toContain('APPLIED'));
    await flushPromises();
    expect(said.filter((each) => each === 'GET /features').length).toBeGreaterThan(before);
    expect(said).toContain('POST /settings/browser');
    page.unmount();
});
