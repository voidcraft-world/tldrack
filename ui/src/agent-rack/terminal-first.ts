/**
 * When the rack may start its one expensive optional piece, the canvas's 3D view: after the terminal, not before it.
 *
 * Why it waits: the view's chunk is the largest script of the page (three.js), and building its scene and drawing it once holds
 * the main thread for about 150 ms on a fast, idle Mac. The terminal's frame shares that thread, and those 150 ms came
 * between the rows and the terminal's first content: the operator looked at a rack that did not take a key yet.
 *
 * It is due ONCE per page: `ATTACHED_BEAT_MS` after the terminal says that it is attached (its first content is on its way,
 * and an idle moment before it would take the thread again), or as soon as the rack says that no terminal is coming; both
 * then wait for an idle moment. `CAP_MS` is for a terminal that never says it: a raw ttyd, or a frame that is blocked.
 * A press on the view itself never waits: owned by `AgentCanvasPane.vue` `scene_on` — see the note there.
 */
import { when_idle as browser_idle } from '../utils/when-idle.ts';
import type { SettleTimers } from './pane-settle.ts';

export const ATTACHED_BEAT_MS = 150;
export const CAP_MS = 4000;

export interface TerminalFirstOptions {
    /** Called once, and never after `dispose`. */
    on_due: () => void;
    /** Injected by tests; defaults to `setTimeout`/`clearTimeout`. */
    timers?: SettleTimers;
    when_idle?: (run: () => void) => void;
}

export interface TerminalFirst {
    /** The page in the terminal's frame said that it is attached. */
    attached: () => void;
    /** The rack is here and shows no session. */
    no_terminal: () => void;
    dispose: () => void;
}

const DEFAULT_TIMERS: SettleTimers = {
    set: (fn, ms) => setTimeout(fn, ms),
    clear: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
};

export function create_terminal_first({ on_due, timers = DEFAULT_TIMERS, when_idle = browser_idle }: TerminalFirstOptions): TerminalFirst {
    let over = false;
    let beat: unknown = null;
    const cap = timers.set(finish, CAP_MS);

    function dispose(): void {
        over = true;
        timers.clear(cap);
        if (beat !== null) timers.clear(beat);
    }
    function finish(): void {
        if (over) return;
        dispose();
        on_due();
    }
    return {
        attached() {
            if (over || beat !== null) return;
            beat = timers.set(() => when_idle(finish), ATTACHED_BEAT_MS);
        },
        no_terminal() {
            if (!over) when_idle(finish);
        },
        dispose,
    };
}
