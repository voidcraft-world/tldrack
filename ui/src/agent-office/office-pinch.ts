/**
 * Two fingers as the wheel: the change in their span becomes notches for `wheel_view`
 * (`office-camera.ts`), so a pinch travels, brakes and crosses a surface exactly as the wheel does.
 * The curve is voidcraft.world's.
 *
 * THE SPAN IS A POTENTIAL. An event spends the difference between two values of `pinch_potential`,
 * so a gesture spends the same however the browser slices it, and fingers that return to where they
 * began spend nothing. The base term is a ratio, precise for a small pinch on any screen. Alone it
 * slows as the fingers part, so a surge takes over toward the edge of the screen.
 */
type PinchPointer = Pick<PointerEvent, 'pointerId' | 'pointerType' | 'clientX' | 'clientY'>;

export const OFFICE_PINCH = {
    notches_per_doubling: 6.3,
    /** What a spread to the edge adds, where it starts as a share of the screen, and how late it arrives. */
    surge_notches: 24,
    surge_knee: 0.2,
    surge_sharpness: 4,
    /** One event moves the span by at most this, in pixels: a stalled frame must not teleport. */
    max_step_px: 48,
    /** Less than this is tremor. It is kept, not dropped, so a slow pinch still adds up. */
    tremor_px: 2,
    /** Fingers that cross would otherwise reach the logarithm's end. */
    min_span_px: 24,
} as const;

function surge(fraction: number): number {
    const { surge_knee, surge_sharpness: k } = OFFICE_PINCH;
    const room = 1 - surge_knee;
    const x = Math.min(room, Math.max(0, fraction - surge_knee));
    const area = (t: number): number => Math.expm1(k * t) / k - t;
    return area(x) / area(room);
}

/** The notches stored at a span, on a line `reach` pixels long from edge to edge. */
export function pinch_potential(span: number, reach: number): number {
    const { notches_per_doubling, min_span_px, surge_notches } = OFFICE_PINCH;
    return notches_per_doubling * Math.log2(Math.max(span, min_span_px)) + surge_notches * surge(span / reach);
}

/** Track the fingers on the canvas. `move` answers the notches to travel (negative in) and the point between the fingers. */
export function office_pinch() {
    const fingers = new Map<number, { x: number; y: number }>();
    let span = 0;

    function measure() {
        const [a, b] = [...fingers.values()];
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        return { dx, dy, length: Math.hypot(dx, dy), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
    }
    /** Only two fingers pinch. A third, or one lifted, starts the span again. */
    function rearm(): void {
        span = fingers.size === 2 ? measure().length : 0;
    }
    function down(event: PinchPointer): void {
        if (event.pointerType !== 'touch') return;
        fingers.set(event.pointerId, { x: event.clientX, y: event.clientY });
        rearm();
    }
    function move(event: PinchPointer, width: number, height: number): { notches: number; x: number; y: number } | null {
        const finger = fingers.get(event.pointerId);
        if (!finger) return null;
        finger.x = event.clientX;
        finger.y = event.clientY;
        if (fingers.size !== 2) return null;
        const now = measure();
        if (Math.abs(now.length - span) < OFFICE_PINCH.tremor_px) return null;
        const { max_step_px } = OFFICE_PINCH;
        const capped = Math.min(span + max_step_px, Math.max(span - max_step_px, now.length));
        // How far apart two fingers could get on this line before one leaves the screen.
        const along = now.length * Math.min(width / Math.abs(now.dx), height / Math.abs(now.dy));
        const reach = along > 0 ? along : Math.min(width, height);
        const notches = pinch_potential(span, reach) - pinch_potential(capped, reach);
        span = now.length;
        return { notches, x: now.x, y: now.y };
    }
    function up(pointer_id?: number): void {
        if (pointer_id === undefined) fingers.clear();
        else fingers.delete(pointer_id);
        rearm();
    }
    return { down, move, up };
}
