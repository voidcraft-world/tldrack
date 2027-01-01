import { readFileSync } from 'node:fs';

import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { h, type Component } from 'vue';

import type { ReviewAuto, ReviewAutoNeed } from '@tldrack/schemas/reviews.ts';

import { FUI_MOTION_FLAGS } from '../../src/config/fui-motion-flags.ts';
import { DEFAULT_RACK_PREFS, LITE_RACK_PREFS, RACK_PREFS_KEY, load_rack_prefs } from '../../src/config/rack-prefs.ts';
import DirectoriesTab from '../../src/settings/DirectoriesTab.vue';
import FeaturesTab from '../../src/settings/FeaturesTab.vue';
import BridgeDown from '../../src/settings/BridgeDown.vue';
import LaunchModelsCard from '../../src/settings/LaunchModelsCard.vue';
import LayaCard from '../../src/settings/LayaCard.vue';
import OptionalParts from '../../src/settings/OptionalParts.vue';
import ProfilesTab from '../../src/settings/ProfilesTab.vue';
import { ARMED_READ_MS } from '../../src/settings/armed-notes.ts';
import { AUTO_POLL_MS } from '../../src/settings/use-auto-reviews.ts';
import { LAYA_POLL_MS } from '../../src/settings/laya-install-client.ts';
import { provide_page_bridge } from '../../src/settings/page-bridge.ts';
import type { ProfileLaunch } from '../../src/settings/profile-launch-client.ts';

const original_motion = FUI_MOTION_FLAGS.enabled;

afterEach(() => {
    localStorage.clear();
    FUI_MOTION_FLAGS.enabled = original_motion;
    vi.unstubAllGlobals();
    vi.useRealTimers();
});

// Keep the page's real retry path and the clients' schema checks. Only the HTTP boundary is simulated.
function open_tab(component: Component, routes: Record<string, () => Response | Promise<Response>>) {
    const writes: Array<[string, unknown]> = [];
    vi.stubGlobal('fetch', async (url: string, options: RequestInit) => {
        const { pathname, search } = new URL(url);
        const method = options.method ?? 'GET';
        if (method === 'POST') writes.push([pathname, JSON.parse(String(options.body))]);
        if (pathname === '/decision-secret') return Response.json({ secret: 's'.repeat(32) });
        const handler = routes[method + ' ' + pathname + search];
        return handler ? handler() : Response.json({ error: 'Route missing' }, { status: 404 });
    });
    const page = mount({
        setup() {
            const bridge = provide_page_bridge();
            return () => [bridge.down.value && h(BridgeDown, { failure: bridge.down.value, onRetry: bridge.retry }), h(component)];
        },
    });
    return { page, writes };
}

const coder: ProfileLaunch = {
    id: 'code',
    label: 'Code',
    kind: 'codex',
    profile_model_label: null,
    model: 'big',
    reasoning_effort: 'high',
    models: [
        { id: 'big', efforts: ['low', 'high'] },
        { id: 'small', efforts: ['low'] },
    ],
};
const writer: ProfileLaunch = {
    id: 'writer',
    label: 'Writer',
    kind: 'claude',
    profile_model_label: 'Default',
    model: null,
    reasoning_effort: null,
    models: [],
    efforts: ['low', 'high'],
};

function models(...profiles: ProfileLaunch[]) {
    return Response.json({ profiles, reasoning_efforts: ['low', 'high'], error: null });
}

test('a model change requires compatible effort and saving one account preserves the other draft', async () => {
    const { page, writes } = open_tab(LaunchModelsCard, {
        'GET /profile-launch-settings': () => models(coder, writer),
        'POST /profile-launch-settings': () => models({ ...coder, model: 'small', reasoning_effort: 'low' }, writer),
    });
    await flushPromises();
    const [code, write] = page.findAll('form');
    const [pick_code, pick_writer] = page.findAll('.st-picks button');
    await pick_writer.trigger('click');
    await write.get('select').setValue('@custom');
    expect(write.get('button[type=submit]').attributes('disabled')).toBeDefined();
    await write.get('input').setValue('  draft-model  ');
    await pick_code.trigger('click');
    const [model, effort] = code.findAll('select');
    await model.setValue('small');
    expect(code.get('[role=alert]').text()).toContain('effort');
    await code.trigger('submit');
    expect(writes).toEqual([]);
    await effort.setValue('low');
    expect(code.get('.st-sample').text()).toMatch(/small\s+· low/);
    await code.trigger('submit');
    await flushPromises();
    expect(writes).toEqual([['/profile-launch-settings', { profile: 'code', model: 'small', reasoning_effort: 'low' }]]);
    expect(page.get('[role=status]').text()).toContain('Code: saved');
    expect(code.text()).not.toContain('Unsaved changes');
    await pick_writer.trigger('click');
    expect(write.get('input').element.value).toBe('  draft-model  ');
    expect(write.text()).toContain('Unsaved changes');
});

test('a refused reset keeps the change pending and refreshing a missing route explains how to recover', async () => {
    let available = true;
    const { page, writes } = open_tab(LaunchModelsCard, {
        'GET /profile-launch-settings': () => (available ? models(coder) : Response.json({}, { status: 404 })),
        'POST /profile-launch-settings': () => Response.json({ error: 'Profile unavailable' }, { status: 409 }),
    });
    await flushPromises();
    await page.get('form button[type=button]').trigger('click');
    await page.get('form').trigger('submit');
    await flushPromises();
    expect(writes).toEqual([['/profile-launch-settings', { profile: 'code', model: null, reasoning_effort: null }]]);
    expect(page.get('[role=alert]').text()).toContain('Profile unavailable');
    expect(page.text()).toContain('Unsaved changes');
    available = false;
    await page.get('button').trigger('click');
    await flushPromises();
    expect(page.get('[role=alert]').text()).toContain('Update the bridge');
});

test('dragging a settings row previews the destination and saves only on drop', async () => {
    const { page, writes } = open_tab(ProfilesTab, {
        'GET /snapshot': () => Response.json({ profiles: [coder, writer].map(profile => ({ ...profile, cli_found: true })) }),
        'GET /profile-availability': () => Response.json({ paused: [], order: [coder.id, writer.id], error: null }),
        'POST /profile-availability': () => Response.json({ paused: [], order: [writer.id, coder.id], error: null }),
    });
    await flushPromises();
    const source = page.get<HTMLElement>('[data-profile-id="code"]');
    const target = page.get(`[data-profile-id="${writer.id}"]`);
    source.element.setPointerCapture = vi.fn();
    const original = document.elementFromPoint;
    document.elementFromPoint = () => target.element;
    try {
        const pointer = { pointerId: 1, button: 0, isPrimary: true, clientX: 0, clientY: 0 };
        await source.trigger('pointerdown', pointer);
        await source.trigger('pointermove', { ...pointer, clientY: 70 });
        expect(page.get('.profile-after strong').text()).toContain(writer.label);
        await source.trigger('keydown', { key: 'Escape' });
        await source.trigger('pointerup', { ...pointer, clientY: 70 });
        expect(writes).toEqual([]);
        await source.trigger('pointerdown', pointer);
        await source.trigger('pointerup', { ...pointer, clientY: 70 });
        await flushPromises();
        expect(writes).toEqual([['/profile-availability', { profile: 'code', position: 2 }]]);
        expect(page.get('.st-account strong').text()).toBe(`P1 · ${writer.label}`);
    } finally {
        document.elementFromPoint = original;
        page.unmount();
    }
});

test('setting a display position follows the saved order and restores the selection on failure', async () => {
    let moved = false;
    const { page, writes } = open_tab(ProfilesTab, {
        'GET /snapshot': () => Response.json({ profiles: [coder, writer].map(profile => ({ ...profile, cli_found: true })) }),
        'GET /profile-availability': () => Response.json({ paused: [], order: [coder.id, writer.id], error: null }),
        'POST /profile-availability': () => {
            if (moved) return Response.json({ error: 'Save failed' }, { status: 400 });
            moved = true;
            return Response.json({ paused: [], order: [writer.id, coder.id], error: null });
        },
    });
    await flushPromises();
    const select = () => page.get<HTMLSelectElement>('[data-setting="profile.code.position"]');
    await select().setValue('2');
    await flushPromises();
    expect(writes).toEqual([['/profile-availability', { profile: 'code', position: 2 }]]);
    expect(page.findAll('.st-account strong').map(label => label.text())).toEqual([`P1 · ${writer.label}`, 'P2 · Code']);
    await select().setValue('1');
    await flushPromises();
    expect(page.get('[role=alert]').text()).toBe('Save failed');
    expect(select().element.value).toBe('2');
    page.unmount();
});

test('pause removes only the active account from launch and a refused resume leaves it paused', async () => {
    let paused = false;
    const { page, writes } = open_tab(ProfilesTab, {
        'GET /snapshot': () =>
            Response.json({
                profiles: [
                    { ...coder, cli_found: true, usage: { seven_day: { used_percentage: 31.7 } } },
                    { ...writer, cli_found: false, standing: { state: 'out' } },
                ],
            }),
        'GET /profile-availability': () => Response.json({ paused: [], error: null }),
        'POST /profile-availability': () => {
            if (paused) return Response.json({ error: 'Cannot resume' }, { status: 409 });
            paused = true;
            return Response.json({ paused: [coder.id], error: null });
        },
    });
    await flushPromises();
    const [active, missing] = page.findAll('.st-account');
    expect(active.get('strong').text()).toBe('P1 · Code');
    expect(missing.get('strong').text()).toContain('P2 · ');
    expect(active.text()).toContain('32% used this week');
    expect(missing.text()).toContain('CLI missing');
    expect(missing.text()).toContain('Account unavailable');
    expect(page.get('.st-picks').text()).toBe('Code');
    const [model, toggle] = active.findAll('button');
    await model.trigger('click');
    expect(page.getComponent(ProfilesTab).emitted('models')).toEqual([['code']]);
    await toggle.trigger('click');
    await flushPromises();
    expect(page.get('.st-picks').text()).toContain('No active profiles');
    expect(toggle.text()).toBe('Resume');
    expect(active.get('strong').text()).toBe('P2 · Code');
    expect(missing.get('strong').text()).toContain('P1 · ');
    await toggle.trigger('click');
    await flushPromises();
    expect(page.get('[role=alert]').text()).toContain('Cannot resume');
    expect(active.text()).toContain('Paused');
    expect(writes).toEqual([
        ['/profile-availability', { profile: 'code', paused: true }],
        ['/profile-availability', { profile: 'code', paused: false }],
    ]);
});

test('optional tools update independently and explain why a lost push topic disables the switch', async () => {
    const { page, writes } = open_tab(OptionalParts, {
        'GET /next-step?days=1': () => Response.json({ mode: 'off', model: 'local' }),
        'GET /notify': () => Response.json({ configured: true, enabled: false, server: 'https://push.example' }),
        'GET /rack-metrics': () => Response.json({ enabled: true }),
        'POST /next-step/settings': () => Response.json({ mode: 'shadow' }),
        'POST /notify': () => Response.json({ configured: false, enabled: false }, { status: 409 }),
        'POST /rack-metrics/settings': () => Response.json({ error: 'Read only' }, { status: 403 }),
    });
    await flushPromises();
    const [step, pushes, metrics] = page.findAll('.sd-cell');
    expect(pushes.text()).toContain('push.example');
    await step.get('input[value=shadow]').setValue();
    await flushPromises();
    await step.get('button').trigger('click');
    expect(page.get('#st-next-step-detail').text()).toContain('Shadow');
    expect(page.get('#st-next-step-detail').text()).toContain('local');
    await pushes.get('input').setValue(true);
    await flushPromises();
    expect(pushes.get('input').element.disabled).toBe(true);
    expect(pushes.get('code').text()).toBe('tldrack notify --init');
    await pushes.get('button').trigger('click');
    expect(page.find('#st-next-step-detail').exists()).toBe(false);
    expect(page.get('#st-notify-detail code').text()).toBe('tldrack notify --init');
    await metrics.get('input').setValue(false);
    await flushPromises();
    expect(metrics.get('[role=alert]').text()).toContain('Read only');
    expect(metrics.get('input').element.checked).toBe(true);
    expect(writes).toEqual([
        ['/next-step/settings', { mode: 'shadow' }],
        ['/notify', { enabled: true }],
        ['/rack-metrics/settings', { enabled: false }],
    ]);
});

test('retry dismisses a single bridge warning when only the metrics route comes back', async () => {
    let online = false;
    function offline(): never {
        throw new TypeError('offline');
    }
    const { page } = open_tab(OptionalParts, {
        'GET /next-step?days=1': offline,
        'GET /notify': () => (online ? Response.json({}, { status: 404 }) : offline()),
        'GET /rack-metrics': () => (online ? Response.json({ enabled: false }) : offline()),
    });
    await flushPromises();
    expect(page.findAll('[role=alert]')).toHaveLength(1);
    online = true;
    await page.get('[role=alert] button').trigger('click');
    await flushPromises();
    expect(page.find('[role=alert]').exists()).toBe(false);
    expect(page.text()).toContain('NOT ON THIS BRIDGE');
    expect(page.get('input').element.disabled).toBe(false);
});

test('Laya install requires a fresh confirmation, then polls until ready and stops', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    let reads = 0;
    const { page, writes } = open_tab(LayaCard, {
        'GET /plugin/laya/status': () => Response.json(++reads === 1 ? { state: 'not_installed' } : { state: 'ready', device: 'cpu' }),
        'POST /plugin/laya/install': () => Response.json({ state: 'installing' }, { status: 202 }),
    });
    await flushPromises();
    const install = page.get('button.board-btn');
    await install.trigger('click');
    expect(page.get('[role=status]').text()).toContain('Downloads');
    await vi.advanceTimersByTimeAsync(ARMED_READ_MS);
    expect(install.text()).toBe('INSTALL');
    await install.trigger('click');
    expect(writes).toEqual([]);
    await install.trigger('click');
    await flushPromises();
    expect(writes).toEqual([['/plugin/laya/install', {}]]);
    expect(page.get('.ly-tag').text()).toBe('INSTALLING');
    await vi.advanceTimersByTimeAsync(LAYA_POLL_MS);
    await flushPromises();
    expect(page.get('.ly-tag').text()).toBe('READY');
    await page.get('.ly-tag').trigger('click');
    expect(page.get('#st-laya-line').text()).toContain('on cpu');
    await vi.advanceTimersByTimeAsync(2 * LAYA_POLL_MS);
    expect(reads).toBe(2);
});

test('a failed start refreshes Laya status and exposes the plugin error', async () => {
    let started = false;
    const { page, writes } = open_tab(LayaCard, {
        'GET /plugin/laya/status': () => Response.json(started ? { state: 'failed', error: 'Model unavailable' } : { state: 'stopped' }),
        'POST /plugin/laya/start': () => {
            started = true;
            return Response.json({ error: 'Start refused' }, { status: 409 });
        },
    });
    await flushPromises();
    await page.get('button.board-btn').trigger('click');
    await flushPromises();
    expect(writes).toEqual([['/plugin/laya/start', {}]]);
    expect(page.get('[role=status]').text()).toContain('Start refused');
    expect(page.get('pre').text()).toContain('Model unavailable');
});

const watch = {
    key: 'code_watch',
    title: 'Code watch',
    group: 'bridge',
    does: 'Watches changes.',
    cost: 'Polls.',
    without: 'Manual refresh.',
    applies: 'now',
    pending: false,
    on: true,
    lite: true,
};

test('a preset previews both halves, cancels cleanly, and never silently enables auto-update', async () => {
    const updates = { ...watch, key: 'auto_update', title: 'Update', on: false, default: false, lite: false };
    const { page, writes } = open_tab(FeaturesTab, {
        'GET /features': () => Response.json({ features: [watch, updates] }),
        'POST /features': () =>
            writes.length === 1
                ? Response.json({ features: [{ ...watch, on: false }, updates] })
                : Response.json({ error: 'Locked' }, { status: 409 }),
    });
    await flushPromises();
    const [lite, defaults] = page.findAll('.sd-bar > button');
    await lite.trigger('click');
    expect(page.get('.st-sample').text()).toContain('Bridge off · Code watch');
    await page.get('.st-sample button').trigger('click');
    expect(page.find('.st-sample').exists()).toBe(false);
    expect(writes).toEqual([]);
    expect(load_rack_prefs()).toEqual(DEFAULT_RACK_PREFS);

    await lite.trigger('click');
    await lite.trigger('click');
    await flushPromises();
    expect(load_rack_prefs()).toEqual(LITE_RACK_PREFS);
    expect(page.get<HTMLInputElement>('[aria-label="Code watch"]').element.checked).toBe(false);
    await defaults.trigger('click');
    await defaults.trigger('click');
    await flushPromises();
    expect(writes).toEqual([
        ['/features', { set: { code_watch: false } }],
        ['/features', { set: { code_watch: true, auto_update: false } }],
    ]);
    expect(page.text()).toContain('HALF SET');
    expect(page.text()).toContain('Locked');
    expect(page.get<HTMLInputElement>('[aria-label="Code watch"]').element.checked).toBe(false);
    expect(load_rack_prefs()).toEqual(DEFAULT_RACK_PREFS);
});

test('the automatic cleanup shows its wait, saves a new one and puts back a refused one', async () => {
    const row = { ...watch, key: 'auto_cleanup', title: 'Automatic cleanup', on: false, default: false };
    const { page, writes } = open_tab(FeaturesTab, {
        'GET /features': () => Response.json({ features: [watch, row] }),
        'GET /plugin/worktree/auto-cleanup': () => Response.json({ on: false, wait_hours: 24 }),
        'POST /plugin/worktree/auto-cleanup': () =>
            writes.length === 1
                ? Response.json({ ok: true, wait_hours: 48 })
                : Response.json({ error: '`wait_hours` is a whole number from 1 to 720' }, { status: 400 }),
    });
    await flushPromises();
    const fields = page.findAll<HTMLInputElement>('input[type=number]');
    expect(fields.length).toBe(1);
    expect(fields[0].element.value).toBe('24');
    await fields[0].setValue('48');
    await flushPromises();
    expect(fields[0].element.value).toBe('48');
    await fields[0].setValue('0');
    await flushPromises();
    expect(fields[0].element.value).toBe('48');
    expect(page.get('[role=alert]').text()).toContain('whole number');
    expect(writes).toEqual([
        ['/plugin/worktree/auto-cleanup', { wait_hours: 48 }],
        ['/plugin/worktree/auto-cleanup', { wait_hours: 0 }],
    ]);
});

const auto_views = (JSON.parse(readFileSync('../schemas/tests/fixtures/reviews-auto.json', 'utf8')) as { views: { reply: ReviewAuto }[] }).views;
const [unused, , idle, no_login, busy] = auto_views.map(({ reply }) => reply);

/** FEATURES over a bridge whose three switches are `on`. Both routes read them, as the bridge's do, and `auto` is the rest. */
async function open_auto_reviews(on: Record<ReviewAutoNeed | 'auto_reviews', boolean>, auto: () => Partial<ReviewAuto> | Response) {
    const features = () => Response.json({ features: Object.entries(on).map(([key, value]) => ({ ...watch, key, title: key, on: value, default: false })) });
    const { page, writes } = open_tab(FeaturesTab, {
        'GET /features': features,
        'GET /reviews/auto': () => {
            const rest = auto();
            if (rest instanceof Response) return rest;
            const needs = (['adversarial_review', 'shared_memory'] as const).filter((need) => !on[need]);
            return Response.json({ ...idle, ...rest, on: on.auto_reviews, needs });
        },
        'POST /features': () => {
            Object.assign(on, (writes.at(-1)![1] as { set: object }).set);
            return features();
        },
    });
    await flushPromises();
    await vi.dynamicImportSettled();
    await flushPromises();
    return {
        page,
        writes,
        word: () => page.get('.st-switch__word--own').text(),
        is_held: () => page.find('.st-switch--held').exists(),
        row: () => page.get('.auto-setting').text(),
        turn_on: () => page.findAll('.auto-setting button').find((one) => one.text() === 'TURN ON'),
    };
}

test('automatic reviews that another page paused, ran or took a switch from read so here too, with no press and no reload', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const on = { auto_reviews: true, adversarial_review: true, shared_memory: true };
    const tab = await open_auto_reviews(on, () => ({}));
    const later = async () => {
        await vi.advanceTimersByTimeAsync(AUTO_POLL_MS);
        await flushPromises();
    };
    expect(tab.word()).toBe('RUNNING');
    on.auto_reviews = false;
    await later();
    expect(tab.word()).toBe('PAUSED');
    on.auto_reviews = true;
    await later();
    expect(tab.word()).toBe('RUNNING');
    on.shared_memory = false;
    await later();
    expect(tab.word()).toBe('WAITING');
    expect(tab.page.get<HTMLInputElement>('input[aria-label="shared_memory"]').element.checked).toBe(false);
    expect(tab.writes).toEqual([]);
});

test('automatic reviews that are held never read RUNNING, and TURN ON turns on what they need', async () => {
    const free = { auto_reviews: true, adversarial_review: true, shared_memory: true };
    const held = await open_auto_reviews({ ...free }, () => ({ waits: no_login.waits }));
    expect([held.word(), held.is_held()]).toEqual(['WAITING', true]);
    expect(held.row()).toContain('WAITING · Needs a login');
    expect(held.turn_on()).toBeUndefined();
    const tab = await open_auto_reviews({ ...free, shared_memory: false }, () => ({}));
    expect([tab.word(), tab.is_held()]).toEqual(['WAITING', true]);
    expect(tab.row()).toContain('WAITING · Needs Shared memory');
    await tab.turn_on()!.trigger('click');
    await vi.waitFor(() => expect(tab.word()).toBe('RUNNING'));
    expect(tab.is_held()).toBe(false);
    expect(tab.turn_on()).toBeUndefined();
    expect(tab.writes).toEqual([['/features', { set: { auto_reviews: true, shared_memory: true } }]]);
});

test('with the automatic reviews unread, the row still says what RUN turns on, and that it could not read them', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    let broken = true;
    const answer = () => (broken ? Response.json({ error: 'the review store cannot be used right now' }, { status: 500 }) : { limit: 25 });
    const tab = await open_auto_reviews({ auto_reviews: false, adversarial_review: false, shared_memory: false }, answer);
    expect(tab.row()).toContain('RUN also turns on Adversarial review and Shared memory.');
    expect(tab.row()).toContain('Could not read them: the review store cannot be used right now');
    for (broken of [false, true]) {
        await vi.advanceTimersByTimeAsync(AUTO_POLL_MS);
        await flushPromises();
        expect(tab.row().includes('Could not read them again')).toBe(broken);
        expect(tab.page.find('[data-setting=auto_review_limit]').exists()).toBe(true);
    }
});

test('automatic reviews: RUN turns on what they need in one press, and the row has today’s numbers and the limit', async () => {
    const on = { auto_reviews: false, adversarial_review: true, shared_memory: false };
    const rows = () => Object.entries(on).map(([key, value]) => ({ ...watch, key, title: key, on: value, default: false }));
    let limit = 40;
    const { page, writes } = open_tab(FeaturesTab, {
        'GET /features': () => Response.json({ features: rows() }),
        'GET /reviews/auto': () => Response.json(on.auto_reviews ? { ...busy, limit } : { ...unused, needs: ['shared_memory'], limit }),
        'POST /features': () => {
            Object.assign(on, (writes.at(-1)![1] as { set: object }).set);
            return Response.json({ features: rows() });
        },
        'POST /reviews/action': () => {
            limit = 60;
            return Response.json({ ok: true, limit });
        },
    });
    await flushPromises();
    await vi.dynamicImportSettled();
    await flushPromises();
    const row = page.get('.auto-setting');
    expect(row.text()).toContain('RUN also turns on Shared memory.');
    expect(row.get('a').attributes('href')).toMatch(/findings\.html#reviews$/);
    const lamp = page.get<HTMLInputElement>('input[aria-label="auto_reviews"]');
    expect(page.findAll('.st-switch__word--own').map((one) => one.text())).toEqual(['PAUSED']);
    await lamp.setValue(true);
    await flushPromises();
    await vi.waitFor(() => expect(row.text()).toContain('4/40 today'));
    expect(page.get('.st-switch__word--own').text()).toBe('RUNNING');
    await row.get('[data-setting=auto_review_limit]').setValue('60');
    await vi.waitFor(() => expect(row.text()).toContain('4/60 today'));
    await lamp.setValue(false);
    await flushPromises();
    expect(writes).toEqual([
        ['/features', { set: { auto_reviews: true, shared_memory: true } }],
        ['/reviews/action', { action: 'auto_limit', limit: 60 }],
        ['/features', { set: { auto_reviews: false } }],
    ]);
});

test('a bridge without the worktree plugin has the switch and no wait to set', async () => {
    const row = { ...watch, key: 'auto_cleanup', title: 'Automatic cleanup', on: false, default: false };
    const { page } = open_tab(FeaturesTab, { 'GET /features': () => Response.json({ features: [row] }) });
    await flushPromises();
    expect(page.find('[aria-label="Automatic cleanup"]').exists()).toBe(true);
    expect(page.find('input[type=number]').exists()).toBe(false);
    expect(page.find('[role=alert]').exists()).toBe(false);
});

test('older bridges still allow local feature changes and show the restart command', async () => {
    const { page, writes } = open_tab(FeaturesTab, {});
    await flushPromises();
    expect(page.get('code').text()).toBe('tldrack kill && tldrack up');
    const browser = page.get('[aria-labelledby=st-browser-title]');
    await browser.get('button').trigger('click');
    expect(page.get('#st-office-detail').text()).toContain('3D library');
    const lite = page.get('.sd-bar > button');
    await lite.trigger('click');
    expect(page.get('.st-sample').text()).toContain('Only this browser');
    await lite.trigger('click');
    expect(page.text()).toContain('HALF SET');
    expect(load_rack_prefs()).toEqual(LITE_RACK_PREFS);
    expect(writes).toEqual([]);
});

test('a directory refresh after retry uses the new bridge default before saving', async () => {
    const sources = { label: 'Sources', path: '/work/sources' };
    const docs = { label: 'Docs', path: '/work/docs' };
    const state = { directories: [sources, docs], default_path: docs.path, bridge_path: '/work' };
    let connected = false;
    const { page, writes } = open_tab(DirectoriesTab, {
        'GET /launch-directories': () => {
            if (!connected) throw new TypeError('offline');
            return Response.json(state);
        },
        'POST /launch-directories': () => Response.json({ ...state, default_path: sources.path }),
    });
    await flushPromises();
    connected = true;
    await page.getComponent(BridgeDown).get('button').trigger('click');
    await flushPromises();
    await page.get('[aria-label="Set default to Sources"]').trigger('click');
    await flushPromises();
    expect(writes).toEqual([['/launch-directories', { directories: state.directories, default_path: sources.path }]]);
    expect(page.find('[aria-label="Set default to Docs"]').exists()).toBe(true);
});

test('browser switches follow a storage refresh and a bridge switch sends only its own change', async () => {
    const { page, writes } = open_tab(FeaturesTab, {
        'GET /features': () => Response.json({ features: [watch] }),
        'POST /features': () => Response.json({ features: [{ ...watch, on: false }] }),
    });
    await flushPromises();
    const browser = page.get('[aria-labelledby=st-browser-title]');
    const [, quality, motion, effects] = browser.findAll('button');
    await quality.trigger('click');
    await browser.get('input[value=light]').setValue();
    expect(quality.attributes('aria-expanded')).toBe('true');
    await motion.trigger('click');
    expect(quality.attributes('aria-expanded')).toBe('false');
    const [office_switch, motion_switch, effects_switch] = browser.findAll<HTMLInputElement>('input[role=switch]');
    await effects.trigger('click');
    expect(page.get('#st-effects-detail').text()).toContain('Merge Singularity');
    await effects_switch.setValue(false);
    expect(load_rack_prefs().effects).toBe(false);
    await motion_switch.setValue(false);
    await office_switch.setValue(false);
    expect(load_rack_prefs()).toEqual(LITE_RACK_PREFS);
    window.dispatchEvent(new StorageEvent('storage', { key: RACK_PREFS_KEY, newValue: JSON.stringify(DEFAULT_RACK_PREFS) }));
    await flushPromises();
    expect(office_switch.element.checked).toBe(true);
    expect(motion_switch.element.checked).toBe(true);
    expect(effects_switch.element.checked).toBe(true);
    expect(writes).toEqual([]);
    const group = page.get('[aria-labelledby=st-group-0]');
    await group.get('button').trigger('click');
    expect(group.get('.sd-detail').text()).toContain(watch.does);
    await group.get('input').setValue(false);
    await flushPromises();
    expect(writes).toEqual([['/features', { set: { code_watch: false } }]]);
    expect(group.get('input').element.checked).toBe(false);
});

test('a slow optional-tools reload cannot undo a later metrics change', async () => {
    let reads = 0;
    let release!: (reply: Response) => void;
    const pending = new Promise<Response>((resolve) => {
        release = resolve;
    });
    const { page } = open_tab(OptionalParts, {
        'GET /next-step?days=1': () => Response.json({ mode: 'unrecognized' }),
        'GET /notify': () => Response.json({ configured: true, enabled: true, server: 'invalid server' }),
        'GET /rack-metrics': () => (++reads > 1 ? pending : Response.json({ enabled: false })),
        'POST /rack-metrics/settings': () => Response.json({ ok: true }),
    });
    await flushPromises();
    expect(page.get('[role=alert]').text()).toContain('next-step');
    expect(page.text()).not.toContain('invalid server');
    document.dispatchEvent(new Event('visibilitychange'));
    expect(reads).toBe(2);
    const metrics = page.findAll('.sd-cell')[2];
    await metrics.get('button').trigger('click');
    expect(page.get('#st-metrics-detail').text()).toContain('Names and counts');
    await metrics.get('input').setValue(true);
    await flushPromises();
    expect(metrics.get('input').element.checked).toBe(true);
    release(Response.json({ enabled: false }));
    await flushPromises();
    expect(metrics.get('input').element.checked).toBe(true);
});
