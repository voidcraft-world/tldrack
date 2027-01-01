import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import SettingsPage from '../../src/settings/SettingsPage.vue';
import { LAST_TAB } from '../../src/settings/settings-tabs.ts';

const original_url = location.href;

afterEach(() => {
    vi.unstubAllGlobals();
    history.replaceState(null, '', original_url);
    localStorage.clear();
});

const update = {
    supported: true,
    branch: 'main',
    head: '1c169f8',
    behind: 1,
    available: true,
    incoming: [{ sha: 'abcdef0', subject: 'Fix launch menu' }],
};

async function open_settings(tab: string, handlers: Record<string, () => Response | Promise<Response>> = {}) {
    const writes: [string, unknown][] = [];
    vi.stubGlobal('fetch', async (url: string, options: RequestInit) => {
        const path = new URL(url).pathname;
        const method = options.method ?? 'GET';
        // The page's own report of this browser's settings is no write of the operator's.
        if (path === '/settings/browser') return handlers['POST ' + path]?.() ?? Response.json({ ok: true, settings: 1 });
        if (method === 'POST') writes.push([path, JSON.parse(String(options.body))]);
        const reply = handlers[method + ' ' + path];
        if (reply) return reply();
        if (path === '/update') return Response.json(update);
        if (path === '/features') return Response.json({ features: [] });
        if (path === '/decision-secret') return Response.json({ secret: 's'.repeat(32) });
        return Response.json({}, { status: 404 });
    });
    history.replaceState(null, '', '/settings.html#' + tab);
    const page = mount(SettingsPage, { attachTo: document.body });
    await vi.dynamicImportSettled();
    await flushPromises();
    return { page, writes };
}

test('another bridge process hears this browser’s settings again, also after one that had no such routes', async () => {
    let process = 'one';
    const said: string[] = [];
    const route = (name: string, reply: object) => () => {
        said.push(`${process} ${name}`);
        return process === 'one' ? Response.json({}, { status: 404 }) : Response.json(reply);
    };
    const { page } = await open_settings('plugins', {
        'GET /update': () => Response.json({ ...update, boot_id: process }),
        'POST /settings/browser': route('report', { ok: true, settings: 1 }),
        'GET /settings/requests': route('list', { requests: [] }),
    });
    await vi.waitFor(() => expect(said.length).toBeGreaterThan(0));
    process = 'two';
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => expect(said).toContain('two list'));
    expect(said.indexOf('two report')).toBeGreaterThan(-1);
    expect(said.indexOf('two report')).toBeLessThan(said.indexOf('two list'));
    page.unmount();
});

test('opening Profiles from the rack shows the code beside the configured name', async () => {
    const { page } = await open_settings('profiles', {
        'GET /snapshot': () => Response.json({ profiles: [{ id: 'first', label: 'Writing', kind: 'claude', cli_found: true }] }),
        'GET /profile-availability': () => Response.json({ paused: [], error: null }),
    });
    expect(page.get('.st-account strong').text()).toBe('P1 · Writing');
    page.unmount();
});

test('keyboard search, tab focus and mobile navigation follow the same selected section', async () => {
    const { page, writes } = await open_settings('help');
    const search = page.get<HTMLInputElement>('input[type=search]');
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '/' }));
    expect(document.activeElement).toBe(search.element);
    await search.setValue('no-such-control');
    expect(page.get('[role=status]').text()).toContain('Searching');
    await flushPromises();
    expect(page.get('[role=status]').text()).toContain('No matches');
    await search.trigger('keydown', { key: 'Escape' });
    expect(search.element.value).toBe('');
    await search.setValue('font');
    await search.trigger('keydown', { key: 'Enter' });
    const panel = page.get('[role=tabpanel]');
    expect(document.activeElement).toBe(panel.element);
    expect(panel.attributes('aria-label')).toBe('Terminal');
    await page.get('#st-tab-appearance').trigger('keydown', { key: 'ArrowUp' });
    expect(document.activeElement).toBe(page.get('#st-tab-layout').element);
    expect(location.hash).toBe('#layout');
    expect(localStorage.getItem(LAST_TAB)).toBe('layout');
    await page.get('select[aria-label="Settings section"]').setValue('help');
    expect(panel.text()).toContain('Keyboard shortcuts');
    expect(writes).toEqual([]);
});

const capture = {
    group: 'bridge', key: 'capture', title: 'Incident capture',
    does: '', cost: '', without: '', applies: 'now', pending: false, on: false, lite: false,
};

test('search finds switch titles before their sections have opened', async () => {
    const features = [capture, { ...capture, group: 'plugins', key: 'plugin:calendar', title: 'Calendar' }];
    const read = vi.fn(() => Response.json({ features }));
    const { page, writes } = await open_settings('help', { 'GET /features': read });
    const search = page.get('input[type=search]');
    const matches = () => page.findAll('[role=tab]').map((tab) => tab.text());
    await search.setValue('calendar');
    await flushPromises();
    expect(matches()).toEqual(['Plugins']);
    await search.setValue('  CAPTURE  incident ');
    expect(matches()).toEqual(['Features']);
    expect(read).toHaveBeenCalledTimes(1);
    await search.trigger('keydown', { key: 'Enter' });
    await vi.dynamicImportSettled();
    await flushPromises();
    expect(location.hash).toBe('#features');
    expect(page.find('[role=switch][aria-label="Incident capture"]').exists()).toBe(true);
    expect(writes).toEqual([]);
});

test.each([false, true])('Enter waits for switch titles unless cancelled (Escape pressed = %s)', async (cancel) => {
    let reply!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => { reply = resolve; });
    const { page } = await open_settings('help', { 'GET /features': () => pending });
    const search = page.get('input[type=search]');
    await search.setValue('incident');
    await search.trigger('keydown', { key: 'Enter' });
    if (cancel) await search.trigger('keydown', { key: 'Escape' });
    expect(location.hash).toBe('#help');
    reply(Response.json({ features: [capture] }));
    await flushPromises();
    expect(location.hash).toBe(cancel ? '#help' : '#features');
});

test('doctor expands passing checks, confirms a hook repair, and re-reads the verdict', async () => {
    let fixed = false;
    const { page, writes } = await open_settings('setup', {
        'GET /doctor': () =>
            Response.json({
                exit: 0,
                verdict: fixed ? 'Ready' : 'Review hooks',
                sections: [
                    {
                        title: 'Tools',
                        checks: [
                            { name: 'Terminal', level: 'ok' },
                            {
                                name: 'Hooks',
                                level: fixed ? 'ok' : 'warn',
                                detail: 'Profile setup',
                                action: { kind: 'install-hooks', profile: 'writer' },
                            },
                        ],
                    },
                ],
            }),
        'POST /profiles/install-hooks': () => {
            fixed = true;
            return Response.json({ ok: true, changed: true, message: 'Hooks installed' });
        },
    });
    const card = page.get('[aria-labelledby=st-doctor-title]');
    expect(card.text()).toContain('One check needs attention');
    expect(card.findAll('.sd-check')).toHaveLength(1);
    await card.get('.st-picks button').trigger('click');
    expect(card.findAll('.sd-check')).toHaveLength(2);
    const install = card.get('.sd-check--warn button');
    await install.trigger('click');
    expect(install.text()).toBe('INSTALL?');
    expect(writes).toEqual([]);
    await install.trigger('click');
    await flushPromises();
    expect(writes).toEqual([['/profiles/install-hooks', { profile: 'writer' }]]);
    expect(card.text()).toContain('Hooks installed');
    expect(card.text()).toContain('No outstanding warnings');
});

test('checking for updates and changing automatic checks do not apply a pending update', async () => {
    const { page, writes } = await open_settings('setup', {
        'POST /update': () => Response.json({ ...update, checked_at: Math.floor(Date.now() / 1000) }),
        'POST /features': () => Response.json({ error: 'Updates disabled' }, { status: 403 }),
    });
    const card = page.get('[aria-labelledby=st-update-title]');
    expect(card.get('.st-commit').text()).toContain('Fix launch menu');
    const [check, apply] = card.findAll('.st-card__head button');
    await apply.trigger('click');
    expect(apply.text()).toContain('?');
    expect(writes).toHaveLength(0);
    await check.trigger('click');
    await flushPromises();
    expect(writes).toEqual([['/update', { action: 'check' }]]);
    await card.get('.sd-cell__name').trigger('click');
    expect(card.find('#st-update-auto-detail').exists()).toBe(true);
    const auto = card.get('input');
    await auto.setValue(true);
    await flushPromises();
    expect(writes[1]).toEqual(['/features', { set: { auto_update: true } }]);
    expect(auto.element.checked).toBe(false);
    expect(card.text()).toContain('Updates disabled');
});

test('discarding a pending plugin change restores only the saved switch and never restarts the bridge', async () => {
    const plugin = {
        key: 'plugin:devices',
        group: 'plugins',
        title: 'Devices',
        does: 'Lists devices.',
        cost: 'Local polling.',
        without: 'No device list.',
        applies: 'restart',
        pending: true,
        on: false,
        lite: false,
        state: 'loaded',
    };
    const { page, writes } = await open_settings('plugins', {
        'GET /features': () => Response.json({ builtins: ['history'], features: [plugin] }),
        'POST /features': () => Response.json({ builtins: ['history'], features: [{ ...plugin, pending: false, on: true }] }),
    });
    expect(page.text()).toContain('BUILT IN');
    const discard = page.get('.st-sample button');
    await discard.trigger('click');
    expect(discard.text()).toBe('Confirm discard');
    await page.get('.st-sample button:last-child').trigger('click');
    expect(writes).toEqual([]);
    await discard.trigger('click');
    await discard.trigger('click');
    await flushPromises();
    expect(writes).toEqual([['/features', { set: { 'plugin:devices': true } }]]);
    expect(page.find('.st-sample').exists()).toBe(false);
    expect(page.get('input[role=switch]').attributes('aria-label')).toBe('Devices');
});

test('Terminal FX saves custom levels across preset switches and resets without bridge writes', async () => {
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
    const context = vi.spyOn(HTMLCanvasElement.prototype,'getContext').mockReturnValue(null);
    try {
        const { page, writes } = await open_settings('terminal-fx');
        const preset = page.get('select[aria-label="Terminal FX preset"]');
        const choose = (label:string) => page.findAll('.fx-presets button').find(b=>b.text() === label)!.trigger('click');
        expect(page.find('.terminal-fx').exists()).toBe(false);
        await choose('Precision');
        expect(page.get('#fx-heat').element).toHaveProperty('value','68');
        expect(context).not.toHaveBeenCalled();
        await page.get('#fx-heat').setValue(19);
        await page.get('#fx-intensity').setValue(40);
        expect(preset.element).toHaveProperty('value','custom');
        await preset.setValue('retro');
        expect(page.find('.fx-scan').exists()).toBe(true);
        expect(page.get('pre').element.style.filter).toContain('url');
        await choose('Custom');
        expect(page.get('#fx-heat').element).toHaveProperty('value','19');
        expect(page.get('pre').element.style.filter).toBe('');
        await page.get('select[aria-label="Preview state"]').setValue('error');
        expect(page.text()).toContain('Layout check failed');
        await page.get('.fx-caption button').trigger('click');
        await page.get('.fx-tab .fx-heading button').trigger('click');
        expect(page.find('.terminal-fx').exists()).toBe(false);
        expect(writes).toEqual([]);
    } finally { context.mockRestore(); }
});
