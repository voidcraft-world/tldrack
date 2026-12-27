/**
 * The band under the agent list (what waits for the operator, and DEVICES): how much of the rack it may take.
 * `SectionBand.vue` draws it.
 *
 * ONE LIMIT FOR ALL OF IT. With a limit for each part, open ones could add up to more than the rack, and the list above
 * gave up its last row. The share is a limit, never a height: a band with less to show leaves the rest to the list. A share
 * and not pixels, so it still fits when the window changes. Kept per browser, as a view of the page.
 */
import { ref } from 'vue';

export const DEFAULT_BAND_SHARE = 45;
export const MIN_BAND_SHARE = 10;
export const MAX_BAND_SHARE = 75;
const SHARE_KEY = 'tldrack:rack-sections-share';

export const band_share = ref(DEFAULT_BAND_SHARE);

export function clamp_band_share(value: number): number {
    return Math.max(MIN_BAND_SHARE, Math.min(MAX_BAND_SHARE, Number.isFinite(value) ? value : DEFAULT_BAND_SHARE));
}

export function parse_band_share(raw: string | null): number {
    const value = raw?.trim() ? Number(raw) : Number.NaN;
    return value > 0 ? clamp_band_share(value) : DEFAULT_BAND_SHARE;
}

/** How far to scroll so an opened section shows as much as fits, and never past its own head. */
export function reveal_scroll(section: { top: number; bottom: number }, view: { top: number; bottom: number }): number {
    return Math.max(0, Math.min(section.bottom - view.bottom, section.top - view.top));
}

export function read_band(): void {
    try {
        band_share.value = parse_band_share(localStorage.getItem(SHARE_KEY));
    } catch {
        /* This page only. */
    }
}

export function save_band_share(): void {
    try {
        localStorage.setItem(SHARE_KEY, String(Math.round(band_share.value * 10) / 10));
    } catch {
        /* This page only. */
    }
}
