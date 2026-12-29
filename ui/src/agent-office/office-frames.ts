/**
 * WHEN THE 3D VIEW DRAWS: only when a frame would show something new. This is the one owner of "something changed" and of
 * the view's animation frames; `AgentOfficeView.vue` holds the scene and draws it.
 *
 * A view that draws on every animation frame keeps the renderer, the GPU and the window server busy all day on a page that
 * nobody touches. So a frame is asked for by a cause, and when there is none, no frame is asked for either.
 *
 * THE CAUSES, and why a new one is not forgotten silently:
 *
 *   what the picture reads   `draw` runs inside a Vue effect: a ref, a prop or a preference that it read wakes the view when
 *                            it changes. Nobody lists them.
 *   what a scene is told     `watched` wraps a scene, and every call on it wakes the view, unless the call is a named reader
 *                            or says what the last one said. A new method wakes until somebody names it.
 *   what a scene animates    its `tick` answers how soon the picture differs (`engine/terminal/scene-motion.ts`).
 *   the camera               `OrbitControls`' `change` event, whoever moved it.
 *   a part to work out again the stage's box, the nameplates' places: `wake('stage')` is the only way to mark one, so a mark
 *                            and its frame cannot come apart.
 *   the rest                 `wake()` by hand: a new size, a restored WebGL context, a motion setting of the system.
 *
 * STEP AND DRAW are two things. A step is arithmetic: it moves the camera and looks what the pointer is over. A drawing
 * costs. `step()` asks for the first alone, so a pointer that moves over nothing draws nothing.
 *
 * THREE RATES. A cause draws on the next frame the quality allows (`office-render-quality.ts`), so an orbit has the
 * display's full rate. Motion that nobody asked for just now, a figure that hovers or water that runs, has
 * `AMBIENT_FRAME_MS`. With neither, nothing.
 */
import { ReactiveEffect } from 'vue';
import type { SceneMotion } from '../engine/terminal/scene-motion.ts';

/** The least time between two drawings that only ambient motion asks for: about 30 a second, on any display. Not every
 *  second frame, and why 30 and not 33: owned by `office-render-quality.ts` `LIGHT_FRAME_MS` — see the note there. */
export const AMBIENT_FRAME_MS = 30;

/** A timer starts after the drawing and fires late, and one that misses its display frame shows as a stutter: 50 ms among the
 *  33. So it asks this much early. A frame that is still too soon draws nothing and waits for the rest. */
const EARLY_MS = 10;

/** What is worked out again on the next frame that can: the stage's box, the nameplates' places, what is under the pointer. */
export type OfficePart = 'stage' | 'labels' | 'pointer';

export interface OfficeFramesHost {
    /** Move the camera and look under the pointer. Answers how soon it has to be asked again: 0 on the next frame. */
    step: (now_ms: number) => number;
    draw: (now_ms: number) => SceneMotion;
    /** May a frame draw at `now_ms`, the last one having drawn at `last_ms`? */
    due: (now_ms: number, last_ms: number) => boolean;
}

export class OfficeFrames {
    private readonly host: OfficeFramesHost;
    private readonly picture: ReactiveEffect<SceneMotion>;
    private readonly parts = new Set<OfficePart>(['stage', 'labels']);
    private running = false;
    private changed = true;
    private now_ms = 0;
    private last_ms = -Infinity;
    /** When ambient motion wants its next drawing. */
    private ambient_ms = Infinity;
    private frame = 0;
    private timer: ReturnType<typeof setTimeout> | undefined;

    /** Made in a component's setup, its effect ends with the component. */
    constructor(host: OfficeFramesHost) {
        this.host = host;
        this.picture = new ReactiveEffect(() => host.draw(this.now_ms));
        this.picture.scheduler = () => {
            if (this.picture.dirty) this.wake();
        };
    }

    /** The picture changed: draw it. `parts` are worked out again first. */
    wake(...parts: OfficePart[]): void {
        this.changed = true;
        this.step(...parts);
    }

    /** Something may have changed: take a step, and draw only if it did. */
    step(...parts: OfficePart[]): void {
        for (const part of parts) this.parts.add(part);
        this.request();
    }

    pending(part: OfficePart): boolean {
        return this.parts.has(part);
    }

    /** Is `part` to be worked out again? It counts as done from here. */
    take(part: OfficePart): boolean {
        return this.parts.delete(part);
    }

    /** The view can be seen: draw it now, whatever changed meanwhile. */
    start(now_ms: number): void {
        if (this.running) return;
        this.running = true;
        this.changed = true;
        this.run(now_ms);
    }

    /** Nobody can see the view: no frame until the next `start`. What wakes it meanwhile is kept. */
    stop(): void {
        this.running = false;
        this.rest();
    }

    /** One animation frame. */
    private readonly run = (now_ms: number): void => {
        this.rest();
        if (!this.running) return;
        this.now_ms = now_ms;
        const step_ms = this.host.step(now_ms);
        if ((this.changed || now_ms >= this.ambient_ms) && this.host.due(now_ms, this.last_ms)) {
            this.last_ms = now_ms;
            this.changed = false;
            const { settling, next_ms } = this.picture.run()!;
            this.ambient_ms = now_ms + Math.max(AMBIENT_FRAME_MS, next_ms);
            if (settling) this.changed = true;
        }
        if (this.changed || step_ms <= 0) return this.request();
        // A timer and not a frame that does nothing: an animation frame asked for costs the browser one of its own.
        const wait_ms = Math.min(this.ambient_ms - now_ms, step_ms);
        if (wait_ms < Infinity && !this.frame) this.timer = setTimeout(() => this.request(), Math.max(0, wait_ms - EARLY_MS));
    };

    private request(): void {
        if (!this.running || this.frame) return;
        clearTimeout(this.timer);
        this.frame = requestAnimationFrame(this.run);
    }

    private rest(): void {
        cancelAnimationFrame(this.frame);
        clearTimeout(this.timer);
        this.frame = 0;
    }
}

/** What a call said, to compare with the next one. A map says its entries, which JSON would leave out. */
function said(args: unknown[]): string {
    return JSON.stringify(args, (_key, value: unknown) => (value instanceof Map || value instanceof Set ? [...value] : value));
}

/**
 * `scene`, with `told` called after every call that may have changed its picture: each one that is not in `readers` and does
 * not repeat its own last arguments. The rack sends all of itself on every poll, and most polls change nothing here.
 */
export function watched<T extends object>(scene: T, readers: readonly (keyof T)[], told: (call: keyof T) => void): T {
    const last = new Map<PropertyKey, string>();
    return new Proxy(scene, {
        get(target, key) {
            const value: unknown = Reflect.get(target, key);
            if (typeof value !== 'function') return value;
            if (readers.includes(key as keyof T)) return value.bind(target);
            return (...args: unknown[]): unknown => {
                const answer: unknown = value.apply(target, args);
                const words = said(args);
                if (last.get(key) !== words) {
                    last.set(key, words);
                    told(key as keyof T);
                }
                return answer;
            };
        },
    });
}
