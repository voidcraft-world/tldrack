/**
 * Keyboard flight, matched to voidcraft.world's orbit: W flies toward the cursor and, near an edge,
 * turns the view that way; S backs out along the same ray without turning; a released key coasts.
 * `AgentOfficeView.vue` holds the camera and applies each step.
 *
 * VELOCITY STAYS IN WORLD SPACE, so moving the cursor cannot bend a coast. Every rate is applied per
 * second rather than per frame, so a coast runs as far at 30 fps as at 120.
 */
import { Vector3 } from 'three';

export const OFFICE_FLIGHT = {
    /** No turn within this share of the half-view, and the curve and rates beyond it. */
    dead_zone: 0.06,
    exponent: 1.7,
    yaw_deg_s: 120,
    pitch_deg_s: 75,
    /** The extra turn at the very edge, blended in over the outer half. */
    edge_boost: 0.3,
    /** How fast velocity reaches what the keys ask for, per second: held, and let go. */
    press_rate: 8,
    release_rate: 4,
    /** Velocity kept per sixtieth of a second once let go. */
    coast_keep: 0.96,
    /** Each second covers this share of the distance to what is ahead, between these speeds (units per second). */
    gap_share: 0.9,
    min_speed: 4,
    max_speed: 60,
    speed_rate: 3,
    /** Slower than this is at rest. */
    rest: 0.02,
    /** A stalled frame moves no further than this one would. */
    max_step_ms: 50,
} as const;

const share = (rate: number, dt: number): number => 1 - (1 - rate / 60) ** (dt * 60);

/** −1..1 across the view to a share of the full turn rate. Zero slope at the dead zone, so nothing kinks. */
export function turn_gain(axis: number): number {
    const { dead_zone, exponent, edge_boost } = OFFICE_FLIGHT;
    const amount = Math.max(0, Math.min(1, (Math.abs(axis) - dead_zone) / (1 - dead_zone)));
    const edge = Math.max(0, 2 * amount - 1);
    return Math.sign(axis) * amount ** exponent * (1 + edge_boost * edge * edge);
}

/** What one step flies by. `cursor` is −1..1 across and up with `ray` through it, or null to go where the view faces. */
export interface FlightView {
    forward: Vector3;
    right: Vector3;
    ray: Vector3;
    cursor: { x: number; y: number } | null;
    /** The distance to what is ahead. */
    gap: number;
}

export class OfficeFlight {
    private readonly velocity = new Vector3();
    private readonly target = new Vector3();
    private readonly before = new Vector3();
    private speed = 0;
    /** This step's travel, and its turn in radians: positive yaw is left, positive pitch is up. */
    readonly travel = new Vector3();
    yaw = 0;
    pitch = 0;

    get moving(): boolean {
        return this.velocity.lengthSq() > 0;
    }

    stop(): void {
        this.velocity.setScalar(0);
        this.travel.setScalar(0);
        this.speed = this.yaw = this.pitch = 0;
    }

    step(elapsed_ms: number, keys: ReadonlySet<string>, view: FlightView): void {
        const flags = OFFICE_FLIGHT;
        const dt = Math.min(flags.max_step_ms, Math.max(0, elapsed_ms)) / 1000;
        const ahead = Number(keys.has('KeyW')) - Number(keys.has('KeyS'));
        const across = Number(keys.has('KeyD')) - Number(keys.has('KeyA'));
        const up = Number(keys.has('Space')) - Number(keys.has('ShiftLeft') || keys.has('ShiftRight'));

        const aim = view.cursor && Math.hypot(view.cursor.x, view.cursor.y) > flags.dead_zone ? view.cursor : null;
        const turn = ahead > 0 && aim ? (dt * Math.PI) / 180 : 0;
        this.yaw = turn && aim ? -turn_gain(aim.x) * flags.yaw_deg_s * turn : 0;
        this.pitch = turn && aim ? turn_gain(aim.y) * flags.pitch_deg_s * turn : 0;

        const wanted = Math.min(flags.max_speed, Math.max(flags.min_speed, view.gap * flags.gap_share));
        // From rest there is no pace to change from.
        this.speed += (wanted - this.speed) * (this.speed ? share(flags.speed_rate, dt) : 1);
        this.target
            .copy(aim ? view.ray : view.forward)
            .multiplyScalar(ahead)
            .addScaledVector(view.right, across);
        this.target.y += up;
        this.target.clampLength(0, 1).multiplyScalar(this.speed);

        const pressed = this.target.lengthSq() > 0;
        this.before.copy(this.velocity);
        this.velocity.lerp(this.target, share(pressed ? flags.press_rate : flags.release_rate, dt));
        if (!pressed) this.velocity.multiplyScalar(flags.coast_keep ** (dt * 60));
        // The mean over the step, not its end: what makes the distance the same at any frame rate.
        this.travel
            .copy(this.before)
            .add(this.velocity)
            .multiplyScalar(dt / 2);
        if (!pressed && this.velocity.length() < flags.rest) this.stop_at_rest();
    }

    private stop_at_rest(): void {
        this.velocity.setScalar(0);
        this.speed = 0;
    }
}
