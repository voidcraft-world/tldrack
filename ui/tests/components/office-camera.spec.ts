import { mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { Vector3, type Object3D, type PerspectiveCamera } from 'three';
import { RACK_PREFS_KEY } from '../../src/config/rack-prefs.ts';
import AgentOfficeView from '../../src/agent-office/AgentOfficeView.vue';

let view: PerspectiveCamera;
let drawn: Object3D;
vi.mock('three', async (original) => ({
    ...(await original<typeof import('three')>()),
    WebGLRenderer: class {
        domElement = document.createElement('canvas');
        getContext() {
            return { getParameter: () => [4096, 4096] };
        }
        setDrawingBufferSize() {}
        render(object: Object3D, camera: PerspectiveCamera) {
            drawn = object;
            view = camera;
            camera.updateMatrixWorld();
            object.updateMatrixWorld();
        }
        dispose() {}
    },
}));

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

function setup_camera() {
    let frame: FrameRequestCallback;
    vi.stubGlobal('requestAnimationFrame', (fn: FrameRequestCallback) => {
        frame = fn;
        return 1;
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

test('the canvas owns flight, stops on blur and returns from screen focus without selecting a session', async () => {
    const frame = setup_camera();
    const rack = { sessions: [{ session: 'alpha', state: 'busy' as const, live: true }], focused: null, reachable: true, frozen: false };
    const page = mount(AgentOfficeView, { attachTo: document.body, props: { rack, embedded: true } });
    const canvas = page.get('canvas').element;
    vi.spyOn(canvas, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 800, 600));
    const start = view.position.clone();
    const key = (code: string, target: EventTarget = canvas, ctrlKey = false) =>
        target.dispatchEvent(new KeyboardEvent('keydown', { code, ctrlKey, bubbles: true, cancelable: true }));
    let now = performance.now();
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const tick = () => frame((now += 50));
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
    canvas.dispatchEvent(
        new PointerEvent('pointermove', { pointerType: 'mouse', clientX: (centre.x + 1) * 400, clientY: (1 - centre.y) * 300 })
    );
    const input = document.createElement('input');
    document.body.appendChild(input);
    expect(key('KeyF', input)).toBe(true);
    input.remove();
    key('KeyF');
    tick();
    expect(drawn.name).toBe('board-screen');
    expect(view.getWorldDirection(new Vector3()).z).toBeCloseTo(-1);

    const capture = vi.fn();
    Object.assign(canvas, { setPointerCapture: capture, hasPointerCapture: () => false });
    const right = (type: string, clientX: number, clientY: number) =>
        canvas.dispatchEvent(new PointerEvent(type, { pointerId: 1, pointerType: 'mouse', button: 2, clientX, clientY, bubbles: true }));
    const reading = view.position.clone();
    right('pointerdown', 400, 300);
    expect(capture).toHaveBeenCalledWith(1);
    right('pointermove', 402, 301);
    tick();
    expect(view.position.distanceTo(reading)).toBeLessThan(1e-8);
    right('pointermove', 460, 345);
    tick();
    expect(view.position.x).toBeLessThan(reading.x);
    expect(view.position.y).toBeGreaterThan(reading.y);
    expect(view.position.z).toBeCloseTo(reading.z);
    const panned = view.position.clone();
    right('lostpointercapture', 460, 345);
    right('pointermove', 500, 350);
    tick();
    expect(view.position.distanceTo(panned)).toBeLessThan(1e-8);
    expect(page.find('[role=menu]').exists()).toBe(false);
    key('Escape');
    tick();
    expect(drawn.type).toBe('Scene');
    expect(view.position.distanceTo(start)).toBeLessThan(1e-8);
    canvas.dispatchEvent(
        new PointerEvent('pointermove', { pointerType: 'mouse', clientX: (centre.x + 1) * 400, clientY: (1 - centre.y) * 300 })
    );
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
    expect(page.emitted('repo')?.[0]).toEqual(['{"verb":"open"}']);
    await repo.trigger('click');
    expect(page.get<HTMLSelectElement>(lens).element.value).toBe('context');
    page.unmount();
});
