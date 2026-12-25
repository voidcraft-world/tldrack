/**
 * The band of sections under the agent list (MEMORY, FINDINGS, LESSONS, REVIEWS, TRIAL, SCRIPT RUNS, DEVICES): how much of
 * the rack it may take, and whether it is folded to one line. `SectionBand.vue` draws it.
 *
 * ONE LIMIT FOR ALL OF THEM. Each section had a limit of its own, and several open ones added up to more than the rack, so
 * the list above gave up its last row. The share is a limit, never a height: a band with less to show leaves the rest to
 * the list. A share and not pixels, so it still fits when the window changes.
 *
 * Kept per browser, as a view of the page. Folding only hides: what is open stays open, half-written text included, and
 * is read on, so unfolding shows it as it is now.
 */
import { ref } from 'vue';

export const DEFAULT_BAND_SHARE = 45;
export const MIN_BAND_SHARE = 10;
export const MAX_BAND_SHARE = 75;
const SHARE_KEY = 'tldrack:rack-sections-share';
const FOLDED_KEY = 'tldrack:rack-sections-folded';

export const band_share = ref(DEFAULT_BAND_SHARE);
export const band_folded = ref(false);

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
        band_folded.value = localStorage.getItem(FOLDED_KEY) === '1';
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

export function fold_band(folded: boolean): void {
    band_folded.value = folded;
    try {
        localStorage.setItem(FOLDED_KEY, folded ? '1' : '0');
    } catch {
        /* This page only. */
    }
}

/** A press elsewhere on the page asked to see something in a section: a folded band would hide the answer. */
export function show_band(): void {
    if (band_folded.value) fold_band(false);
}
