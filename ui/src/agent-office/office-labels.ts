/** Perspective nameplates, with LOCAL breathing room. No pixel-size floor or screen-edge cards.
 * A label may grow/nudge only into space clear of the projected furniture AND nearer labels.
 * Where no such space exists it keeps its original 3D size; the farther overlap fades.
 */
export interface LabelRect {
    left: number;
    top: number;
    width: number;
    height: number;
}
export interface LabelAnchor extends LabelRect {
    session: string;
    /** Camera-space depth: smaller is nearer. */
    depth: number;
    focused: boolean;
    floating?: boolean;
    lines: number;
    previous?: LabelPlacement;
}
export interface LabelPlacement extends LabelRect {
    session: string;
    scale: number;
    dx: number;
    dy: number;
    opacity: number;
}
function overlap_area(a: LabelRect, b: LabelRect): number {
    return (
        Math.max(0, Math.min(a.left + a.width, b.left + b.width) - Math.max(a.left, b.left)) *
        Math.max(0, Math.min(a.top + a.height, b.top + b.height) - Math.max(a.top, b.top))
    );
}
function padded(rect: LabelRect, pad: number): LabelRect {
    return { left: rect.left - pad, top: rect.top - pad, width: rect.width + pad * 2, height: rect.height + pad * 2 };
}
function label_rect(anchor: LabelAnchor, scale: number): LabelRect {
    return {
        left: anchor.left + (anchor.width * (1 - scale)) / 2,
        top: anchor.top + (anchor.height * (1 - scale)) / 2,
        width: anchor.width * scale,
        height: anchor.height * scale,
    };
}

export function place_office_labels(
    anchors: readonly LabelAnchor[],
    width: number,
    height: number,
    models: readonly LabelRect[] = []
): LabelPlacement[] {
    if (width <= 0 || height <= 0) return [];
    const placed: LabelPlacement[] = [];
    const obstacles = models.map((model) => padded(model, 3));
    const ordered = [...anchors].sort((a, b) => a.depth - b.depth || a.session.localeCompare(b.session));
    for (const anchor of ordered) {
        // A cap prevents close-up titles filling the scene; distance still controls all smaller sizes.
        const cap = Math.min(
            anchor.focused ? 3 : 1.5,
            (anchor.lines * 22) / Math.max(1, anchor.height),
            (width * 0.45) / Math.max(1, anchor.width)
        );
        const natural = Math.min(1, cap);
        const radius = Math.min(40, Math.max(12, anchor.height * 1.4));
        // A floating bot can have a second row of faces directly behind its name. Let the leader
        // reach above that row while keeping sideways movement within the usual local radius.
        const lift = anchor.floating ? Math.max(radius, Math.min(96, anchor.height * 3)) : radius;
        // Only nearby obstacles can constrain this name. Slide just past the blocking edge,
        // trying both sides before lifting. Penalise reversing direction as the camera drifts.
        const bounds = padded(label_rect(anchor, cap), lift);
        const nearby = obstacles.filter((box) => overlap_area(box, bounds) > 0);
        const previous = anchor.previous;
        let best = Infinity;
        let placement: LabelPlacement = {
            ...label_rect(anchor, natural),
            session: anchor.session,
            scale: natural,
            dx: 0,
            dy: 0,
            opacity: 1,
        };
        for (const scale of new Set([cap, Math.min(cap, 1.25), natural])) {
            const base = label_rect(anchor, scale);
            for (const direction of [-1, 1, 0]) {
                const box = { ...base };
                box.left = Math.max(4, Math.min(box.left, width - 4 - box.width));
                box.top = Math.min(box.top, height - 4 - box.height);
                const reach = direction === 0 ? lift : radius;
                while (box.top >= 4 && Math.hypot(box.left - base.left, box.top - base.top) <= reach) {
                    const blocker = nearby.find((other) => overlap_area(box, other) > 0.01);
                    if (!blocker) {
                        const dx = box.left - base.left;
                        const dy = box.top - base.top;
                        const change = previous ? Math.hypot(dx - previous.dx, dy - previous.dy) : 0;
                        const cost = Math.abs(dx) + 1.6 * Math.abs(dy) + change * 0.55 + radius * (cap - scale);
                        if (cost < best) {
                            best = cost;
                            placement = { ...box, session: anchor.session, scale, dx, dy, opacity: 1 };
                        }
                        break;
                    }
                    if (direction === 0) box.top = blocker.top - box.height;
                    else box.left = direction < 0 ? blocker.left - box.width : blocker.left + blocker.width;
                    if (box.left < 4 || box.left + box.width > width - 4) break;
                }
                if (best === 0) break;
            }
            if (best === 0) break;
        }
        obstacles.push(padded(placement, 3));
        const area = Math.max(1, placement.width * placement.height);
        const cover = Math.min(1, placed.reduce((sum, label) => sum + overlap_area(placement, label), 0) / area);
        // Only farther overlapping names recede. The nearest name stays at full strength.
        placement.opacity = 1 - Math.min(1, cover * 2) * 0.72;
        placed.push(placement);
    }
    return placed;
}
