/**
 * When the 3D view draws, on a clock of the test's own: what draws, what rests, and that every cause wakes it.
 * The planted breaks: an `OfficeFrames` that asks for a frame at the end of every one fails "nothing pending"; a
 * `watched` that skips an unknown call fails "a call nobody named".
 */
import assert from 'node:assert/strict';
import { afterEach, beforeEach, describe, test } from 'node:test';
import { computed, reactive, ref } from 'vue';
import { AMBIENT_FRAME_MS, OfficeFrames, watched } from '../../src/agent-office/office-frames.ts';
import { office_frame_due } from '../../src/agent-office/office-render-quality.ts';
import { STILL, type SceneMotion } from '../../src/engine/terminal/scene-motion.ts';
import type { OfficeQuality } from '../../src/config/rack-prefs.ts';

const HZ_60 = 1000 / 60;
/** The browser as far as a view's frames go: a display that offers a frame every `HZ_60`, and timers between them. */
class Display {
    now = 0;
    asked = 0;
    private next_id = 1;
    private frame: { id: number; run: FrameRequestCallback } | null = null;
    private readonly timers = new Map<number, { at: number; run: () => void }>();
    private readonly was = { raf: globalThis.requestAnimationFrame, caf: globalThis.cancelAnimationFrame, set: globalThis.setTimeout, clear: globalThis.clearTimeout };

    install(): void {
        const world = globalThis as unknown as Record<string, unknown>;
        world.requestAnimationFrame = (run: FrameRequestCallback) => {
            assert.equal(this.frame, null, 'two animation frames asked for at once');
            this.asked++;
            this.frame = { id: this.next_id++, run };
            return this.frame.id;
        };
        world.cancelAnimationFrame = (id: number) => { if (this.frame?.id === id) this.frame = null; };
        world.setTimeout = (run: () => void, ms = 0) => { this.timers.set(this.next_id, { at: this.now + ms, run }); return this.next_id++; };
        world.clearTimeout = (id: number) => { this.timers.delete(id); };
    }
    restore(): void {
        const { raf, caf, set, clear } = this.was;
        Object.assign(globalThis, { requestAnimationFrame: raf, cancelAnimationFrame: caf, setTimeout: set, clearTimeout: clear });
    }
    get idle(): boolean {
        return this.frame === null && this.timers.size === 0;
    }
    /** Let `ms` pass. */
    pass(ms: number): void {
        for (const end = this.now + ms; this.now + HZ_60 <= end + 1e-6; ) {
            this.now += HZ_60;
            for (const [id, timer] of this.timers) if (timer.at <= this.now) { this.timers.delete(id); timer.run(); }
            const { frame } = this;
            this.frame = null;
            frame?.run(this.now);
        }
    }
}

let display: Display;
beforeEach(() => { display = new Display(); display.install(); });
afterEach(() => display.restore());

function a_view({ quality = 'sharp' as OfficeQuality, draw = (_now: number): SceneMotion => STILL, step = (_now: number): number => Infinity } = {}) {
    const seen = { drawn: 0, steps: 0 };
    const frames = new OfficeFrames({
        step: (now) => { seen.steps++; return step(now); },
        draw: (now) => { seen.drawn++; return draw(now); },
        due: (now, last) => office_frame_due(quality, now, last),
    });
    /** What `ms` cost. */
    const cost = (ms: number) => {
        const before = { ...seen, asked: display.asked };
        display.pass(ms);
        return { drawn: seen.drawn - before.drawn, steps: seen.steps - before.steps, asked: display.asked - before.asked };
    };
    return { frames, seen, cost };
}
const NOTHING = { drawn: 0, steps: 0, asked: 0 };

describe('the 3D view draws only what is new', () => {
    test('the first frame is drawn at once, and with nothing pending no frame is asked for', () => {
        const { frames, seen, cost } = a_view();
        assert.ok(display.idle, 'a view nobody sees yet asks for nothing');
        frames.start(0);
        assert.equal(seen.drawn, 1);
        assert.ok(display.idle);
        assert.deepEqual(cost(10_000), NOTHING);
    });

    test('a cause draws once, however many came at once', () => {
        const { frames, cost } = a_view();
        frames.start(0);
        frames.wake('stage');
        frames.wake('labels');
        frames.wake();
        assert.equal(display.asked, 1);
        assert.deepEqual(cost(1000), { drawn: 1, steps: 1, asked: 0 });
        assert.ok(display.idle);
    });

    test('a step alone draws nothing, unless it finds a change', () => {
        let found = false;
        const view = a_view({ step: () => { if (found) { found = false; view.frames.wake(); } return Infinity; } });
        view.frames.start(0);
        view.frames.step('pointer');
        assert.equal(view.cost(1000).drawn, 0);
        found = true;
        view.frames.step('pointer');
        assert.equal(view.cost(1000).drawn, 1);
        assert.ok(display.idle);
    });

    test('a camera on its way is stepped on every frame and drawn on each that moves it, at the rate the quality allows', () => {
        for (const [quality, most] of [['sharp', 60], ['light', 30]] as const) {
            let until = Infinity;
            const view = a_view({ quality, step: (now) => { if (now >= until) return Infinity; view.frames.wake('labels'); return 0; } });
            view.frames.start(display.now);
            const { drawn, steps } = view.cost(1000);
            assert.ok(steps >= 59, `${quality}: ${steps} steps`);
            assert.ok(Math.abs(drawn - most) <= 1, `${quality}: ${drawn} drawn`);
            until = display.now;
            assert.ok(view.cost(1000).drawn <= 1);
            assert.ok(display.idle, quality);
        }
    });

    test('ambient motion is held to its own rate, and a slower one to its steps', () => {
        for (const [next_ms, most] of [[0, 30], [90, 11], [180, 6]] as const) {
            const { frames, cost } = a_view({ draw: () => ({ settling: false, next_ms }) });
            frames.start(display.now);
            const { drawn, asked } = cost(1000);
            assert.ok(drawn <= most + 1 && drawn >= most * 0.8, `${next_ms}: ${drawn} drawn`);
            // The timer asks a little early, so a frame may come too soon and wait for the next.
            assert.ok(asked <= 2 * drawn + 1, `${next_ms}: ${asked} frames asked for ${drawn}`);
            frames.stop();
        }
        assert.ok(AMBIENT_FRAME_MS > HZ_60);
    });

    test('a change among ambient motion is drawn on the next frame and not at the next beat', () => {
        const { frames, cost } = a_view({ draw: () => ({ settling: false, next_ms: 500 }) });
        frames.start(0);
        display.pass(100);
        frames.wake();
        assert.equal(cost(HZ_60).drawn, 1);
    });

    test('what settles is drawn at the full rate until it has', () => {
        let left = 20;
        const { frames, cost } = a_view({ draw: () => ({ settling: --left > 0, next_ms: Infinity }) });
        frames.start(0);
        assert.equal(cost(5000).drawn, 19);
        assert.ok(display.idle);
    });

    test('a step that asks to be called again later is, and draws nothing by itself', () => {
        const { frames, cost } = a_view({ step: () => 1000 });
        frames.start(0);
        const { drawn, steps } = cost(5100);
        assert.equal(drawn, 0);
        assert.ok(steps >= 4 && steps <= 5, String(steps));
    });

    test('a view nobody sees draws nothing, and draws once when it is seen again', () => {
        const { frames, seen, cost } = a_view({ draw: () => ({ settling: false, next_ms: 0 }) });
        frames.start(0);
        frames.stop();
        assert.ok(display.idle);
        frames.wake('stage');
        frames.step();
        assert.deepEqual(cost(1000), NOTHING);
        const before = seen.drawn;
        frames.start(display.now);
        frames.start(display.now);
        assert.equal(seen.drawn, before + 1);
        assert.ok(frames.pending('stage'), 'a mark from meanwhile is lost');
    });

    test('a drawing that throws does not end the view', () => {
        let broken = true;
        const { frames, seen } = a_view({ draw: () => { if (broken) throw new Error('planted'); return STILL; } });
        assert.throws(() => frames.start(0), /planted/);
        broken = false;
        frames.wake();
        display.pass(100);
        assert.equal(seen.drawn, 2);
    });
});

describe('what wakes the 3D view', () => {
    test('a mark is worked out once', () => {
        const { frames } = a_view();
        assert.ok(frames.take('labels') && !frames.take('labels') && !frames.pending('labels'));
        frames.wake('labels');
        assert.ok(frames.pending('labels'));
    });

    test('everything the drawing read, through a computed too, and nothing it did not', () => {
        const props = reactive({ quiet: false, rack: 0 });
        const lens = ref('links');
        const shown = computed(() => lens.value !== 'standard');
        const { frames, cost } = a_view({ draw: () => { void props.quiet; void shown.value; return STILL; } });
        frames.start(0);
        props.quiet = true;
        assert.equal(cost(100).drawn, 1);
        lens.value = 'standard';
        assert.equal(cost(100).drawn, 1);
        lens.value = 'links';
        assert.equal(cost(100).drawn, 1);
        lens.value = 'cpu';
        props.rack++;
        assert.deepEqual(cost(100), NOTHING);
    });

    test('a call nobody named, once for what it says', () => {
        class Scene {
            layout: unknown = null;
            #shades: unknown = null;
            update(layout: unknown): string { this.layout = layout; return 'told'; }
            shade(map: ReadonlyMap<string, number> | null): void { this.#shades = map; }
            pick(): unknown { return this.#shades; }
        }
        const told: string[] = [];
        const scene = watched(new Scene(), ['pick'], (call) => told.push(call));
        assert.equal(scene.update({ rooms: [1] }), 'told');
        assert.deepEqual(scene.layout, { rooms: [1] });
        scene.update({ rooms: [1] });
        assert.deepEqual(told, ['update']);
        scene.update({ rooms: [2] });
        scene.update({ rooms: [1] });
        assert.deepEqual(told, ['update', 'update', 'update']);
        told.length = 0;
        scene.shade(new Map([['a', 1]]));
        scene.shade(new Map([['a', 2]]));
        scene.shade(new Map([['a', 2]]));
        scene.shade(null);
        assert.deepEqual(told, ['shade', 'shade', 'shade']);
        told.length = 0;
        assert.equal(scene.pick(), null);
        assert.deepEqual(told, []);
    });
});
