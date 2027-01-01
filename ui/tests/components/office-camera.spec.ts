import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { Raycaster, Vector2, Vector3, type Object3D, type PerspectiveCamera } from 'three';
import { SCENE_KEY } from '../../src/agent-office/agent-scenery.ts';
import { RACK_PREFS_KEY } from '../../src/config/rack-prefs.ts';
import { FUI_MOTION_FLAGS } from '../../src/config/fui-motion-flags.ts';
import AgentOfficeView from '../../src/agent-office/AgentOfficeView.vue';
import { surface_hit } from '../../src/agent-office/office-surface.ts';

let view: PerspectiveCamera;
let drawn: Object3D;
/** Frames drawn, and animation frames asked for that did not run yet. */
let draws = 0;
let pending = false;
vi.mock('three', async (original) => ({
    ...(await original<typeof import('three')>()),
    WebGLRenderer: class {
        domElement = document.createElement('canvas');
        getContext() {
            return { getParameter: () => [4096, 4096] };
        }
        setDrawingBufferSize() {}
        clearDepth() {}
        render(object: Object3D, camera: PerspectiveCamera) {
            draws++;
            drawn = object;
            view = camera;
            camera.updateMatrixWorld();
            object.updateMatrixWorld();
        }
        dispose() {}
    },
}));

afterEach(() => {
    localStorage.removeItem(SCENE_KEY);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

function setup_camera(floating = true) {
    if (!floating) localStorage.setItem(SCENE_KEY, 'desks');
    let frame: FrameRequestCallback;
    vi.stubGlobal('requestAnimationFrame', (fn: FrameRequestCallback) => {
        frame = fn;
        pending = true;
        return 1;
    });
    vi.stubGlobal('cancelAnimationFrame', () => {
        pending = false;
    });
    vi.stubGlobal(
        'ResizeObserver',
        class {
            observe() {}
            disconnect() {}
        }
    );
    vi.stubGlobal(
        'IntersectionObserver',
        class {
            start: () => void;
            constructor(cb: IntersectionObserverCallback) {
                this.start = () => cb([{ isIntersecting: true } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
            }
            observe() {
                this.start();
            }
            disconnect() {}
        }
    );
    vi.stubGlobal('matchMedia', () => new EventTarget());
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(800);
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(600);
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
        measureText: (text: string) => ({ width: text.length * 20 }),
        fillRect() {},
        fillText() {},
        strokeText() {},
        scale() {},
    } as unknown as CanvasRenderingContext2D);
    return (now: number) => frame(now);
}

const machine = { label: 'LOCAL', tone: 'ok' as const, status: null, cpu: 20, ram: 41, battery: null, flow: null,
    temp: null, disk: null, lease: null, alarm: null, graphs: null };

function mount_office(embedded = false, floating = false) {
    const frame = setup_camera(floating);
    const rack = { sessions: [{ session: 'alpha', state: 'busy' as const, live: true }], focused: null, reachable: true, frozen: false };
    const page = mount(AgentOfficeView, { attachTo: document.body, props: { rack, embedded } });
    const canvas = page.get('canvas').element;
    const rect = new DOMRect(25, 10, 800, 600);
    vi.spyOn(canvas, 'getBoundingClientRect').mockReturnValue(rect);
    const capture = vi.fn();
    Object.assign(canvas, { setPointerCapture: capture, releasePointerCapture() {}, hasPointerCapture: () => false });
    const hint = () => page.get('.office__stage').attributes('data-orbit-pan');
    const right = (type: string, x: number, y: number) =>
        canvas.dispatchEvent(
            new PointerEvent(type, {
                pointerId: 1,
                pointerType: 'mouse',
                button: 2,
                clientX: rect.left + x,
                clientY: rect.top + y,
                bubbles: true,
            })
        );
    let now = performance.now();
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const tick = () => frame((now += 50));
    return { page, rack, canvas, capture, hint, right, tick };
}

test('the canvas owns flight, stops on blur and returns from screen focus without selecting a session', async () => {
    const { page, rack, canvas, capture, hint, right, tick } = mount_office(true);
    const start = view.position.clone();
    const key = (code: string, target: EventTarget = canvas, ctrlKey = false) =>
        target.dispatchEvent(new KeyboardEvent('keydown', { code, ctrlKey, bubbles: true, cancelable: true }));
    expect(key('KeyW', document.body)).toBe(true);
    expect(key('KeyW', canvas, true)).toBe(true);
    expect(key('KeyW')).toBe(false);
    tick();
    expect(view.position.z).toBeLessThan(start.z);
    canvas.dispatchEvent(new Event('blur'));
    const rest = view.position.clone();
    tick();
    expect(view.position.distanceTo(rest)).toBeLessThan(1e-8);
    key('Space');
    tick();
    expect(view.position.y).toBeGreaterThan(rest.y);
    canvas.dispatchEvent(new KeyboardEvent('keyup', { code: 'Space', bubbles: true }));
    key('ShiftRight');
    for (let i = 0; i < 100; i++) tick();
    expect(view.position.y).toBeCloseTo(0.25);
    window.dispatchEvent(new Event('blur'));
    await page.get('button.office__fit[title]').trigger('click');
    tick();
    expect(view.position.distanceTo(start)).toBeLessThan(1e-8);
    const screen = drawn.getObjectByName('board-screen')!;
    const centre = screen.getWorldPosition(new Vector3()).project(view);
    right('pointermove', (centre.x + 1) * 400, (1 - centre.y) * 300);
    const input = document.createElement('input');
    document.body.appendChild(input);
    expect(key('KeyF', input)).toBe(true);
    input.remove();
    key('KeyF');
    tick();
    expect(drawn.name).toBe('board-screen');
    expect(view.getWorldDirection(new Vector3()).z).toBeCloseTo(-1);

    right('pointermove', 400, 300);
    tick();
    expect(hint()).toBe('ready');
    const reading = view.position.clone();
    right('pointerdown', 400, 300);
    expect(capture).toHaveBeenCalledWith(1);
    right('pointermove', 402, 301);
    tick();
    expect(view.position.distanceTo(reading)).toBeLessThan(1e-8);
    right('pointermove', 460, 345);
    tick();
    expect(hint()).toBe('dragging');
    expect(view.position.x).toBeLessThan(reading.x);
    expect(view.position.y).toBeGreaterThan(reading.y);
    expect(view.position.z).toBeCloseTo(reading.z);
    const panned = view.position.clone();
    right('lostpointercapture', 460, 345);
    expect(hint()).toBeUndefined();
    right('pointermove', 500, 350);
    tick();
    expect(view.position.distanceTo(panned)).toBeLessThan(1e-8);
    expect(page.find('[role=menu]').exists()).toBe(false);
    key('Escape');
    tick();
    expect(drawn.type).toBe('Scene');
    expect(view.position.distanceTo(start)).toBeLessThan(1e-8);
    right('pointermove', (centre.x + 1) * 400, (1 - centre.y) * 300);
    key('KeyF');
    await page.setProps({ rack: { ...rack, sessions: [] } });
    tick();
    expect(drawn.type).toBe('Scene');
    expect(page.emitted('select')).toBeUndefined();
    page.unmount();
    expect(key('KeyW', document.body)).toBe(true);
});

test('links follow the first rack and release their geometry on a live effects change', async () => {
    const frame = setup_camera();
    const page = mount(AgentOfficeView, { props: { rack: null, embedded: true } });
    const sessions = [
        { session: 'lead', live: true, state: 'busy' as const, lineage: { id: 'a' } },
        { session: 'worker', live: true, state: 'done' as const, lineage: { id: 'b', parent_id: 'a' } },
    ];
    await page.setProps({ rack: { sessions, focused: 'lead', reachable: true, frozen: false } });
    frame(performance.now() + 100);
    const links = drawn.getObjectByName('office-dependencies') as import('three').Mesh;
    expect(links.geometry.index?.count).toBe(192);
    const released = vi.fn();
    links.geometry.addEventListener('dispose', released);
    const lens = '[aria-label="Office vision"]';
    const change = (effects: boolean) =>
        window.dispatchEvent(
            new StorageEvent('storage', {
                key: RACK_PREFS_KEY,
                newValue: JSON.stringify({ effects }),
            })
        );
    change(false);
    await page.vm.$nextTick();
    expect(released).toHaveBeenCalledOnce();
    expect(page.find(lens).exists()).toBe(false);
    change(true);
    await page.vm.$nextTick();
    await page.get(lens).setValue('context');
    expect(drawn.getObjectByName('office-dependencies')).toBeUndefined();
    expect(page.text()).toContain('100%');
    await page.setProps({ rack: { sessions, focused: 'lead', reachable: true, frozen: false, repo: { open: false, view: null } } });
    const repo = page.get('[aria-label="Office or repository view"]');
    await repo.trigger('click');
    expect(page.find(lens).exists()).toBe(false);
    expect(page.find('.office__current').exists()).toBe(false);
    expect(page.emitted('repo')?.[0]).toEqual(['{"verb":"open"}']);
    await repo.trigger('click');
    expect(page.get<HTMLSelectElement>(lens).element.value).toBe('context');
    expect(page.get('.office__current strong').text()).toBe('lead');
    page.unmount();
});

test('right drag switches between a floor grab and looking in place as zoom changes under a still mouse', async () => {
    const { page, canvas, hint, right, tick } = mount_office();
    const zoom = (deltaY: number) => {
        canvas.dispatchEvent(new WheelEvent('wheel', { deltaY, clientX: 105, clientY: 460, bubbles: true }));
        tick();
    };
    right('pointermove', 80, 450);
    tick();
    expect(hint(), 'the floor answers from FIT').toBe('ready');
    for (let i = 0; i < 8; i++) zoom(-100);
    expect(hint()).toBe('ready');
    expect(page.get<HTMLElement>('.office__stage').element.style.getPropertyValue('--pan-x')).toBe('10%');
    canvas.dispatchEvent(new KeyboardEvent('keydown', { key: 'Alt', altKey: true, bubbles: true }));
    expect(hint()).toBeUndefined();
    canvas.dispatchEvent(new KeyboardEvent('keyup', { key: 'Alt', bubbles: true }));
    tick();
    expect(hint()).toBe('ready');
    const near = view.position.clone();
    const facing = view.getWorldDirection(new Vector3());
    right('pointerdown', 80, 450);
    right('pointermove', 310, 370);
    tick();
    expect(hint()).toBe('dragging');
    expect(view.position.x).toBeLessThan(near.x);
    expect(view.position.z).toBeGreaterThan(near.z);
    expect(view.position.y).toBeCloseTo(near.y);
    expect(view.getWorldDirection(new Vector3()).distanceTo(facing)).toBeLessThan(1e-8);
    right('pointerup', 310, 370);
    zoom(20_000);
    expect(hint()).toBeUndefined();
    const far = view.position.clone();
    right('pointerdown', 80, 450);
    right('pointermove', 265, 415);
    tick();
    expect(view.position.distanceTo(far)).toBeLessThan(1e-8);
    const turned = view.getWorldDirection(new Vector3());
    expect(turned.x).toBeGreaterThan(facing.x);
    expect(turned.y).toBeGreaterThan(facing.y);
    expect(hint()).toBeUndefined();
    window.dispatchEvent(new Event('blur'));
    right('pointermove', 500, 300);
    tick();
    expect(view.getWorldDirection(new Vector3()).distanceTo(turned)).toBeLessThan(1e-8);
    expect(page.find('[role=menu]').exists()).toBe(false);
    expect(page.emitted('select')).toBeUndefined();

    await page.get('button.office__fit[title]').trigger('click');
    tick();
    const robot = drawn.getObjectByName('robot')!.getWorldPosition(new Vector3()).project(view);
    const x = 400 * (1 + robot.x);
    const y = 300 * (1 - robot.y);
    right('pointermove', x, y);
    tick();
    expect(canvas.style.cursor).toBe('pointer');
    expect(hint()).toBeUndefined();
    right('pointerdown', x, y);
    right('pointerup', x + 1, y + 1);
    await page.vm.$nextTick();
    expect(page.get('[role=menu]').text()).toContain('alpha');
    page.unmount();
});

const row = (session: string) => ({ session, state: 'busy' as const, live: true });
const rack_of = (names: string[], focused: string | null) => ({
    sessions: names.map(row),
    focused,
    reachable: names.length > 0,
    frozen: false,
});

test('the bottom row follows the current desk and clears when its session disappears', async () => {
    const { page, rack } = mount_office(true);
    const sessions = [{ ...row('alpha'), auto_name: 'Export logs' }, row('beta')];
    const title = () => page.find('.office > .office__current strong');
    expect(title().exists()).toBe(false);
    await page.setProps({ rack: { ...rack, sessions, focused: 'alpha' } });
    expect(title().text()).toBe('Export logs');
    expect(title().attributes('title')).toBe('Export logs');
    await page.setProps({ rack: { ...rack, sessions, focused: 'beta' } });
    expect(title().text()).toBe('beta');
    await page.setProps({ rack: { ...rack, focused: 'beta' } });
    expect(title().exists()).toBe(false);
    page.unmount();
});

test.each([true, false])('a changed directory image replaces the room sign and restores it on removal (floating %s)', async (floating) => {
    const { page, rack, tick } = mount_office(true, floating);
    const sessions = [{ ...row('alpha'), repo: 'app', cwd: '/projects/app' }];
    const data = { ...rack, sessions, focused: 'alpha' };
    const decode = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('Image', class {
        src = '';
        decode = decode;
    });
    const show = async (src?: string) => {
        const icons: [string, string][] = src ? [['app', src]] : [];
        await page.setProps({ rack: { ...data, icons } });
        await flushPromises();
        tick();
    };
    const sign = () => {
        let found: { image: HTMLImageElement; dispose: () => void } | undefined;
        drawn.traverse((object) => {
            const map = (object as import('three').Sprite).material?.map;
            if (map?.image instanceof Image) found = map as typeof found;
        });
        return found;
    };
    await show('first');
    expect(page.get('.office__directory img').attributes('alt')).toBe('app');
    expect(sign()?.image.src).toBe('first');
    const dispose = vi.spyOn(sign()!, 'dispose');
    await show('first');
    expect(decode).toHaveBeenCalledOnce();
    expect(dispose).not.toHaveBeenCalled();
    await show('next');
    expect(dispose).toHaveBeenCalledOnce();
    expect(sign()?.image.src).toBe('next');
    await show();
    expect(sign()).toBeUndefined();
    expect(page.get('.office__directory').text()).toBe('app');
    decode.mockRejectedValueOnce(new Error('unreadable'));
    await show('bad');
    expect(page.get('.office__directory').text()).toBe('app');
    page.unmount();
});

test('the bottom row shows the selected folder and its full path, including linked worktrees', async () => {
    const { page, rack } = mount_office(true);
    const directory = () => page.find('.office__directory');
    const island = { path: '~/worktrees/app-wt-3', label: 'feat/export', title: 'Export', pr_state: 'open' as const };
    const sessions = [
        { ...row('alpha'), cwd: '/projects/app/reports/', repo: 'app' },
        { ...row('beta'), cwd: '/projects/app', repo: 'app', island },
        { ...row('gamma'), repo: 'docs' },
        row('delta'),
    ];
    const select = (focused: string) => page.setProps({ rack: { ...rack, sessions, focused } });
    await select('alpha');
    expect(directory().text()).toBe('reports');
    expect(directory().attributes('title')).toBe('/projects/app/reports/');
    await select('beta');
    expect(directory().text()).toBe('app-wt-3');
    expect(directory().attributes('title')).toBe(island.path);
    expect(page.get('.office__worktree').text()).toBe('PR OPEN');
    await select('gamma');
    expect(page.find('.office__worktree').exists()).toBe(false);
    expect(directory().text()).toBe('docs');
    await select('delta');
    expect(directory().exists()).toBe(false);
    page.unmount();
});

test('a focus the rack restores or re-adopts leaves the camera where it was; a pressed row moves it', async () => {
    const frame = setup_camera();
    let now = performance.now();
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const land = () => {
        for (let i = 0; i < 8; i++) frame((now += 50));
    };
    // The way back from PLANS loads the rack page: rows and focus both arrive after the office does.
    const page = mount(AgentOfficeView, { props: { rack: rack_of([], null), embedded: true } });
    land();
    await page.setProps({ rack: rack_of(['alpha', 'beta'], 'alpha') });
    land();
    const landed = view.position.clone();
    await page.get('button.office__fit[title]').trigger('click');
    land();
    const framed = view.position.clone();
    expect(landed.distanceTo(framed)).toBeLessThan(1e-6);

    // One poll the bridge missed, then its answer.
    await page.setProps({ rack: rack_of([], null) });
    land();
    await page.setProps({ rack: rack_of(['alpha', 'beta'], 'alpha') });
    land();
    expect(view.position.distanceTo(framed)).toBeLessThan(1e-6);

    await page.setProps({ rack: rack_of(['alpha', 'beta'], 'beta') });
    land();
    const pressed = view.position.clone();
    expect(pressed.distanceTo(framed)).toBeGreaterThan(1);
    // The session on screen ended and the rack picked the next one: nobody pressed a row.
    await page.setProps({ rack: rack_of(['alpha'], 'alpha') });
    land();
    expect(view.position.distanceTo(pressed)).toBeLessThan(1e-6);
    page.unmount();
});

test('the wheel travels toward the cursor through what is in its way, and a left drag turns round what it holds', () => {
    const { page, canvas, tick } = mount_office();
    const wheel = (deltaY: number, x: number, y: number) => {
        const event = new WheelEvent('wheel', { deltaY, clientX: 25 + x, clientY: 10 + y, bubbles: true, cancelable: true });
        canvas.dispatchEvent(event);
        tick();
        return event;
    };
    const facing = view.getWorldDirection(new Vector3());
    const start = view.position.clone();
    const ray = new Vector3(0.5, 0.5, 0.5).unproject(view).sub(start).normalize();
    expect(wheel(-100, 600, 150).defaultPrevented).toBe(true);
    const step = view.position.clone().sub(start);
    expect(step.clone().normalize().distanceTo(ray)).toBeLessThan(1e-6);
    // Up and over: the sky is under the cursor, and the flight has no end.
    for (let i = 0; i < 80; i++) wheel(-100, 600, 150);
    expect(view.position.distanceTo(start)).toBeGreaterThan(25);
    expect(view.getWorldDirection(new Vector3()).distanceTo(facing)).toBeLessThan(1e-6);
    const deep = view.position.clone();
    wheel(100, 400, 300);
    expect(view.position.clone().sub(deep).dot(facing)).toBeLessThan(0);
    page.unmount();
});

test('a left drag turns round the surface it took hold of', async () => {
    const { page, canvas, tick } = mount_office();
    // Rising takes the pivot up into the air with the eye.
    canvas.dispatchEvent(new KeyboardEvent('keydown', { code: 'Space', bubbles: true }));
    for (let i = 0; i < 14; i++) tick();
    canvas.dispatchEvent(new KeyboardEvent('keyup', { code: 'Space', bubbles: true }));
    const left = (type: string, x: number, y: number) =>
        canvas.dispatchEvent(
            new PointerEvent(type, {
                pointerId: 1,
                pointerType: 'mouse',
                button: 0,
                buttons: 1,
                clientX: 25 + x,
                clientY: 10 + y,
                bubbles: true,
            })
        );
    const facing = view.getWorldDirection(new Vector3());
    const raycaster = new Raycaster();
    raycaster.setFromCamera(new Vector2(), view);
    const held = surface_hit(drawn, raycaster)!.point;
    const reach = view.position.distanceTo(held);
    left('pointerdown', 400, 300);
    for (let i = 1; i <= 25; i++) {
        left('pointermove', 400 + i * 12, 300);
        tick();
    }
    left('pointerup', 700, 300);
    expect(view.getWorldDirection(new Vector3()).distanceTo(facing)).toBeGreaterThan(0.1);
    expect(Math.abs(view.position.distanceTo(held) - reach)).toBeLessThan(0.3);
    await page.vm.$nextTick();
    page.unmount();
});

test('W flies toward the cursor and coasts; a right-click focuses a screen; back and forward revisit the jumps', async () => {
    const { page, canvas, right, tick } = mount_office();
    const key = (type: string, code: string) => canvas.dispatchEvent(new KeyboardEvent(type, { code, bubbles: true, cancelable: true }));
    const way = (label: string) => page.find(`button[aria-label="${label} view"]`);
    const settle = () => {
        for (let i = 0; i < 8; i++) tick();
    };
    settle();
    const start = view.position.clone();
    const facing = view.getWorldDirection(new Vector3());
    const ray = new Vector3(0.75, 0, 0.5).unproject(view).sub(start).normalize();
    right('pointermove', 700, 300);
    key('keydown', 'KeyW');
    tick();
    expect(view.position.clone().sub(start).normalize().distanceTo(ray)).toBeLessThan(1e-6);
    expect(view.getWorldDirection(new Vector3()).x).toBeGreaterThan(facing.x);
    key('keyup', 'KeyW');
    const released = view.position.clone();
    tick();
    expect(view.position.distanceTo(released)).toBeGreaterThan(0.01);
    for (let i = 0; i < 40; i++) tick();
    const rest = view.position.clone();
    tick();
    expect(view.position.distanceTo(rest)).toBeLessThan(1e-8);
    expect(way('Previous').exists()).toBe(false);

    await page.get('button.office__fit[title^="Frame"]').trigger('click');
    settle();
    expect(view.position.distanceTo(start)).toBeLessThan(1e-6);
    const board = drawn.getObjectByName('board-screen')!.getWorldPosition(new Vector3()).project(view);
    const tap = (x: number, y: number) => {
        right('pointerdown', x, y);
        right('pointerup', x, y);
        tick();
    };
    tap((board.x + 1) * 400, (1 - board.y) * 300);
    expect(drawn.name).toBe('board-screen');
    expect(page.find('[role=menu]').exists()).toBe(false);
    tap(400, 300);
    expect(drawn.type).toBe('Scene');
    expect(view.position.distanceTo(start)).toBeLessThan(1e-6);

    // The stops: where the flight ended, then FIT, then the board, which is the way forward.
    await page.vm.$nextTick();
    expect(way('Next').attributes('disabled')).toBeUndefined();
    await way('Previous').trigger('click');
    settle();
    expect(view.position.distanceTo(rest)).toBeLessThan(1e-6);
    const side = (button: number) => {
        const down = new MouseEvent('mousedown', { button, bubbles: true, cancelable: true });
        canvas.dispatchEvent(down);
        canvas.dispatchEvent(new MouseEvent('mouseup', { button, bubbles: true, cancelable: true }));
        settle();
        return down.defaultPrevented;
    };
    expect(side(3), 'nothing further back: the browser keeps its button').toBe(false);
    expect(side(4)).toBe(true);
    expect(view.position.distanceTo(start)).toBeLessThan(1e-6);
    page.unmount();
});

test('a pinch travels past the point the camera orbits, toward what is between the fingers', () => {
    const { page, canvas, tick } = mount_office(true);
    const touch = (type: string, pointerId: number, x: number) =>
        canvas.dispatchEvent(new PointerEvent(type, { pointerId, pointerType: 'touch', clientX: 25 + x, clientY: 160, bubbles: true }));
    const start = view.position.clone();
    const ray = new Vector3(0.5, 0.5, 0.5).unproject(view).sub(start).normalize();
    for (let grip = 0; grip < 6; grip++) {
        touch('pointerdown', 1, 580);
        touch('pointerdown', 2, 620);
        for (let i = 1; i <= 20; i++) {
            touch('pointermove', 1, 580 - i * 8);
            touch('pointermove', 2, 620 + i * 8);
            tick();
        }
        touch('pointerup', 1, 420);
        touch('pointerup', 2, 780);
        tick();
        if (grip === 0) expect(view.position.clone().sub(start).normalize().distanceTo(ray)).toBeLessThan(0.05);
    }
    expect(view.position.distanceTo(start)).toBeGreaterThan(20);
    page.unmount();
});

test('embedded overview follows the selected room, restores all desks and opens the terminal', async () => {
    const { page, rack, tick } = mount_office(true);
    const sessions = [
        { ...rack.sessions[0], repo: 'one', cwd: '/projects/one' },
        { ...rack.sessions[0], repo: 'two', session: 'beta', state: 'attention' as const },
    ];
    await page.setProps({ compact: true, rack: { ...rack, sessions, focused: 'alpha' } });
    tick();
    const summary = () => page.get('.office__summary');
    expect(summary().text()).toContain('1 waiting');
    await page.get('.office__directory').trigger('click');
    expect(summary().text()).toContain('0 waiting');
    await page.setProps({ rack: { ...rack, sessions, focused: 'beta' } });
    tick();
    expect(summary().text()).toContain('0 working');
    await summary().get('button').trigger('click');
    expect(summary().text()).toContain('1 working');
    const wall = summary().get('button:last-child');
    await wall.trigger('click');
    expect(wall.attributes('aria-pressed')).toBe('true');
    await page.get('.office__title').trigger('click');
    expect(page.emitted('focus')).toHaveLength(1);
    page.unmount();
});

test.each(['tiles', 'tide'])('the %s floor shows the pan cursor at FIT and stays under a right drag', (scene) => {
    localStorage.setItem(SCENE_KEY, scene);
    const { page, right, tick, hint, canvas } = mount_office(true, true);
    const start = view.position.clone();
    const facing = view.getWorldDirection(new Vector3());
    right('pointermove', 120, 500);
    tick();
    expect(hint()).toBe('ready');
    expect(canvas.style.cursor).toBe('');
    const stage = page.get<HTMLElement>('.office__stage').element;
    expect(stage.style.getPropertyValue('--pan-x')).toBe('15%');
    right('pointerdown', 120, 500);
    right('pointermove', 240, 470);
    tick();
    expect(hint()).toBe('dragging');
    expect(stage.style.getPropertyValue('--pan-x')).toBe('30%');
    expect(view.position.x).toBeLessThan(start.x);
    expect(view.position.y).toBeCloseTo(start.y);
    expect(view.getWorldDirection(new Vector3()).distanceTo(facing)).toBeLessThan(1e-8);
    right('pointerup', 240, 470);
    tick();
    expect(hint()).toBe('ready');
    canvas.dispatchEvent(new WheelEvent('wheel', { deltaY: 20000, clientX: 265, clientY: 480 }));
    tick();
    expect(hint()).toBeUndefined();
    page.unmount();
});

test('White Tiles keeps the shallow single-row floor and hexes draggable while agents keep their pointer', async () => {
    localStorage.setItem(SCENE_KEY, 'tiles');
    const { page, right, tick, hint, canvas } = mount_office(false, true);
    await page.get('[aria-label="Scene settings"]').trigger('click');
    await page.get('button[aria-pressed="true"].office__lens').trigger('click');
    tick();
    const hover = (point: Vector3) => {
        const p = point.project(view);
        expect(Math.max(Math.abs(p.x), Math.abs(p.y))).toBeLessThan(1);
        right('pointermove', (1 + p.x) * 400, (1 - p.y) * 300);
        tick();
    };
    const tile = drawn.getObjectByName('agent-tile')!.getWorldPosition(new Vector3());
    hover(tile.clone().add(new Vector3(3, -0.3, 0)));
    expect(hint()).toBe('ready');
    hover(drawn.getObjectByName('status-screen')!.getWorldPosition(new Vector3()));
    expect(hint()).toBeUndefined();
    expect(canvas.style.cursor).toBe('pointer');
    hover(tile.add(new Vector3(2, 0, 0)));
    expect(hint()).toBe('ready');
    expect(canvas.style.cursor).toBe('');
    page.unmount();
});

test('the floating billboard and laptop both support close-up surface panning and return', async () => {
    const { page, rack, canvas, right, tick, hint } = mount_office(true, true);
    const board = { accounts: [], machines: [machine] };
    await page.setProps({ compact: true, rack: { ...rack, board } });
    tick();
    const key = (code: string) => canvas.dispatchEvent(new KeyboardEvent('keydown', { code, bubbles: true, cancelable: true }));
    const overview = view.position.clone();
    for (const name of ['board-screen', 'device-screen']) {
        const screen = drawn.getObjectByName(name)!;
        const p = screen.getWorldPosition(new Vector3()).project(view);
        expect(Math.max(Math.abs(p.x), Math.abs(p.y))).toBeLessThan(1);
        right('pointermove', (p.x + 1) * 400, (1 - p.y) * 300);
        key('KeyF');
        tick();
        expect(drawn.name).toBe(name);
        const start = view.position.clone();
        right('pointermove', 400, 300);
        tick();
        expect(hint()).toBe('ready');
        right('pointerdown', 400, 300);
        right('pointermove', 455, 340);
        tick();
        expect(hint()).toBe('dragging');
        const delta = view.position.clone().sub(start);
        expect(delta.length()).toBeGreaterThan(0.05);
        expect(delta.dot(screen.getWorldDirection(new Vector3()))).toBeCloseTo(0);
        right('pointerup', 455, 340);
        key('Escape');
        tick();
        expect(view.position.distanceTo(overview)).toBeLessThan(1e-7);
    }
    const toggle = page.get('.office__summary button:last-child');
    expect(toggle.attributes('aria-pressed')).toBe('true');
    await toggle.trigger('click');
    tick();
    expect(drawn.getObjectByName('board')!.visible).toBe(false);
    expect(drawn.getObjectByName('devices')!.visible).toBe(false);
    await toggle.trigger('click');
    tick();
    expect(drawn.getObjectByName('device-screen')).toBeTruthy();
    page.unmount();
});

test('floating views divide top-level projects and hide the line when isolated', async () => {
    const { page, rack, tick } = mount_office(true, true);
    const sessions = [
        { ...row('alpha'), repo: 'app', cwd: '/app/front' },
        { ...row('beta'), repo: 'app', cwd: '/app/back' },
        { ...row('gamma'), repo: 'docs', cwd: '/docs' },
    ];
    await page.setProps({ compact: true, rack: { ...rack, sessions, focused: 'alpha' } });
    tick();
    const count = (name: string) => drawn.getObjectsByProperty('name', name).length;
    expect(count('agent-island')).toBe(2);
    expect(count('directory-divider')).toBe(1);
    await page.get('.office__directory').trigger('click');
    tick();
    expect(count('directory-divider')).toBe(0);
    expect(count('agent-tile')).toBe(2);
    await page.get('.office__directory').trigger('click');
    await page.get('[aria-label="Scene settings"]').trigger('click');
    await page.get('[aria-label="Scene layout"]').setValue('tiles');
    tick();
    expect(count('directory-divider')).toBe(1);
    await page.get('[aria-label="Scene layout"]').setValue('desks');
    tick();
    expect(count('directory-divider')).toBe(0);
    page.unmount();
});

test('floating is the default in a fresh browser, with live activity, scene and motion controls', async () => {
    const frame = setup_camera();
    const rack = {
        ...rack_of(['alpha', 'beta', 'gamma'], 'alpha'),
        sessions: [{ ...row('alpha'), activity: { zone: 'codebase', tool: 'Read', detail: null } }, row('beta'), row('gamma')],
    };
    const page = mount(AgentOfficeView, { props: { rack, compact: true } });
    let at = performance.now();
    const tick = () => frame((at += 60));
    tick();
    expect(drawn.getObjectByName('floating-bot')).toBeTruthy();
    expect(drawn.getObjectByName('gesture-read')).toBeTruthy();
    expect(drawn.getObjectByName('desk-screen')).toBeUndefined();
    await page.get('[aria-label="Scene settings"]').trigger('click');
    expect(page.get<HTMLSelectElement>('[aria-label="Scene layout"]').element.value).toBe('tide');
    expect(drawn.getObjectByName('agent-tile')).toBeTruthy();
    expect(drawn.getObjectByName('face')).toBeTruthy();
    await page.get('[aria-label="Agent motion"]').setValue('still');
    expect(drawn.getObjectByName('low-tide')).toBeTruthy();
    expect(drawn.getObjectByName('status-screen')).toBeTruthy();
    const bot = drawn.getObjectByName('floating-bot');
    const eye = view.position.clone();
    await page.get('[aria-label="Scene layout"]').setValue('tiles');
    tick();
    expect(localStorage.getItem(SCENE_KEY)).toBe('tiles');
    expect(drawn.getObjectByName('porcelain')).toBeTruthy();
    expect(drawn.getObjectByName('low-tide')).toBeUndefined();
    expect(drawn.getObjectByName('floating-bot')).toBe(bot);
    expect(view.position.distanceTo(eye)).toBeLessThan(1e-9);
    await page.get('[aria-label="Scene layout"]').setValue('tide');
    tick();
    expect(drawn.getObjectByName('white-tiles')).toBeUndefined();
    expect(drawn.getObjectByName('floating-bot')).toBe(bot);
    await page.get('[aria-label="Scene layout"]').setValue('desks');
    tick();
    expect(drawn.getObjectByName('desk-screen')).toBeTruthy();
    expect(localStorage.getItem(SCENE_KEY)).toBe('desks');
    expect(drawn.getObjectByName('low-tide')).toBeUndefined();
    await page.get('[aria-label="Scene layout"]').setValue('tide');
    tick();
    expect(drawn.getObjectByName('floating-bot')).toBeTruthy();
    page.unmount();
});

test('right-clicking a hovering face opens its session menu and Escape returns to the canvas', async () => {
    const { page, canvas, right, tick } = mount_office(false, true);
    tick();
    const centre = drawn.getObjectByName('face')!.getWorldPosition(new Vector3()).project(view);
    for (const type of ['pointerdown', 'pointerup']) right(type, (centre.x + 1) * 400, (1 - centre.y) * 300);
    await page.vm.$nextTick();
    await page.vm.$nextTick();
    const menu = page.get('[role="menu"]');
    expect(menu.attributes('aria-label')).toBe('Actions for alpha');
    await menu.trigger('keydown', { key: 'End' });
    expect(document.activeElement).toBe(menu.findAll('button:not(:disabled)').at(-1)?.element);
    await menu.trigger('keydown', { key: 'Escape' });
    expect(page.find('[role="menu"]').exists()).toBe(false);
    expect(document.activeElement).toBe(canvas);
    expect(page.emitted('select')).toBeUndefined();
    page.unmount();
});

test('with nothing moving the view asks for no frame, and every cause draws one', async () => {
    const { page, rack, canvas, right, tick } = mount_office(true, true);
    const idle = { session: 'alpha', state: 'free' as const, live: true };
    const calm = { ...rack, sessions: [idle] };
    const prefs = (value: object) =>
        window.dispatchEvent(new StorageEvent('storage', { key: RACK_PREFS_KEY, newValue: JSON.stringify(value) }));
    /** Run frames until the view rests: the end of a coast, a nameplate on its way. */
    const rest = (what: string): number => {
        const before = draws;
        for (let i = 0; pending; i++) {
            expect(i, `${what} never rests`).toBeLessThan(400);
            tick();
        }
        return draws - before;
    };
    const press = (code: string) => canvas.dispatchEvent(new KeyboardEvent('keydown', { code, bubbles: true, cancelable: true }));
    const lift = (code: string) => canvas.dispatchEvent(new KeyboardEvent('keyup', { code, bubbles: true }));

    await page.setProps({ rack: calm });
    expect(rest('the first rack')).toBeGreaterThan(0);

    // A poll that says the same, and a pointer that crosses nothing, cost no drawing.
    await page.setProps({ rack: structuredClone(calm) });
    expect(rest('the same rack again')).toBe(0);
    right('pointermove', 5, 5);
    rest('the first look for a hovered figure');
    right('pointermove', 8, 5);
    expect(pending).toBe(true);
    expect(rest('a pointer over nothing')).toBe(0);

    const causes: Record<string, () => unknown> = {
        'a state change': () => page.setProps({ rack: { ...calm, sessions: [{ ...idle, state: 'done' }] } }),
        'a second session': () => page.setProps({ rack: { ...calm, sessions: [idle, { ...idle, session: 'beta' }] } }),
        'a selected session': () => page.setProps({ rack: { ...calm, focused: 'alpha' } }),
        'a board update': () => page.setProps({ rack: { ...calm, board: { accounts: [], machines: [machine] } } }),
        'old data': () => page.setProps({ rack: { ...calm, board: { accounts: [], machines: [machine] } }, stale: true }),
        'fresh data': () => page.setProps({ rack: calm, stale: false }),
        'the quiet switch': () => page.setProps({ quiet: true }),
        'the quiet switch back': () => page.setProps({ quiet: false }),
        'a compact view': () => page.setProps({ compact: true }),
        'a full view': () => page.setProps({ compact: false }),
        'the wheel': () => canvas.dispatchEvent(new WheelEvent('wheel', { deltaY: -100, clientX: 400, clientY: 300, bubbles: true, cancelable: true })),
        'FIT': () => page.get('button.office__fit[title^="Frame"]').trigger('click'),
        'a flight': () => press('KeyW'),
        'a right drag': () => {
            right('pointerdown', 400, 300);
            right('pointermove', 460, 340);
        },
        'the next move of it': () => right('pointermove', 480, 350),
        'its release and a new scene': async () => {
            right('pointerup', 480, 350);
            await page.get('[aria-label="Scene settings"]').trigger('click');
            await page.get('[aria-label="Scene layout"]').setValue('tiles');
        },
        'a motion setting': () => page.get('[aria-label="Agent motion"]').setValue('lively'),
        'the quality switch': () => prefs({ office_quality: 'light' }),
        'the system asks for less motion': () => (FUI_MOTION_FLAGS.force_reduced_motion = true),
        'and for motion again': () => (FUI_MOTION_FLAGS.force_reduced_motion = false),
        'a restored WebGL context': () => canvas.dispatchEvent(new Event('webglcontextrestored')),
        'classic desks': () => page.get('[aria-label="Scene layout"]').setValue('desks'),
        'a close-up': () => {
            const centre = drawn.getObjectByName('board-screen')!.getWorldPosition(new Vector3()).project(view);
            right('pointermove', (centre.x + 1) * 400, (1 - centre.y) * 300);
            press('KeyF');
        },
    };
    try {
        for (const [what, cause] of Object.entries(causes)) {
            expect(pending, `${what}: the view was not at rest`).toBe(false);
            await cause();
            // A held key flies until it is let go.
            if (what === 'a flight') {
                const before = draws;
                tick();
                expect(draws, what).toBeGreaterThan(before);
                lift('KeyW');
            }
            expect(pending, `${what} woke nothing`).toBe(true);
            expect(rest(what), what).toBeGreaterThan(0);
        }
        expect(drawn.name).toBe('board-screen');
    } finally {
        FUI_MOTION_FLAGS.force_reduced_motion = false;
        page.unmount();
    }
    expect(pending).toBe(false);
});
