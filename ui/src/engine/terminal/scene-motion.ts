/**
 * How soon a scene's picture differs with nobody touching it. Every `tick` of the 3D view answers with one, and the view
 * draws by it: owned by `agent-office/office-frames.ts` — see the note there.
 *
 * A NEW ANIMATION SAYS SO HERE, in the answer of the `tick` that moves it. One that says nothing stands still as soon as
 * nothing else moves, which shows at once.
 */
export interface SceneMotion {
    /** Something is on its way to where it was sent and arrives soon (a nameplate): drawn at the display's own rate. */
    settling: boolean;
    /** The rest: how long until the picture differs. 0: it moves all the time. `Infinity`: it stands. */
    next_ms: number;
}

export const STILL: SceneMotion = { settling: false, next_ms: Infinity };

/** Until the next held step of a motion that moves in steps of `step_ms`. */
export function next_step(now_ms: number, step_ms: number): number {
    return step_ms - (now_ms % step_ms);
}
