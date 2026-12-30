/**
 * How old an account's usage numbers are, as the rack draws it: nothing under two minutes, then whole minutes, then hours.
 *
 * The bridge sends that age in tenths of a second, so it moved with every snapshot and made each payload another one, although
 * nobody could see a difference. `steady_usage_age` is the age in the steps of the label, and what a payload carries: equal
 * ages read the same (`agent-rack/repeat-gate.ts` owns what a repeat saves). The two stay in one file so they keep one pace.
 */
const SHOWN_FROM_S = 120;
const HOURS_FROM_S = 7200;

export function steady_usage_age(age_seconds: number): number {
    return age_seconds < SHOWN_FROM_S ? 0 : Math.round(age_seconds / 60) * 60;
}

export function usage_age_label(age_seconds: number | undefined): string {
    if (typeof age_seconds !== 'number' || age_seconds < SHOWN_FROM_S) return '';
    return age_seconds < HOURS_FROM_S ? ` · as of ${Math.round(age_seconds / 60)}m ago` : ` · as of ${Math.round(age_seconds / 3600)}h ago`;
}
