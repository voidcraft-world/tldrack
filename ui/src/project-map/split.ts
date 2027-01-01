import { grip_value, parse_split_px } from '../agent-rack/rack-window-geometry.ts';

const WIDTH_KEY = 'tldrack:project-map-split-px';
const DEFAULT_WIDTH = 312;

// Below 1000 px map.css stacks the pane. In columns reserve 700 px for the
// flat view and 12 for the seam, even when restoring a larger screen's width.
export function split_grip(available: number, wanted: number | null) {
    const max = Number.isFinite(available) ? Math.min(520, Math.floor(available) - 712) : 240;
    return grip_value(wanted !== null && Number.isFinite(wanted) ? wanted : DEFAULT_WIDTH, { min: 240, max: Math.max(240, max) });
}

export function read_width(): number | null {
    try {
        return parse_split_px(localStorage.getItem(WIDTH_KEY));
    } catch {
        return null;
    }
}

export function save_width(width: number | null): void {
    try {
        if (width === null) localStorage.removeItem(WIDTH_KEY);
        else localStorage.setItem(WIDTH_KEY, String(width));
    } catch {
        // The page keeps the preference even with site storage blocked.
    }
}
