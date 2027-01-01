import type { MapPilotSummary, MapTrialInventory } from '@tldrack/schemas/map-trial.ts';

// What the pilot may say of its comparison. Only the scorer finds a matched set: the count is its own, never a case number or a length.
// What makes one: owned by bridge/tldrack/project_map/comparison.py, see the note there. The reply has no reason for a zero, so that is
// read off the fixed batch: the scorer's sets are its counted decisions in order, and its period is the revision at the start.
type Views = readonly MapPilotSummary['views'][number]['view'][];
type Batch = Pick<MapTrialInventory, 'decisions' | 'reading'>;

export function matched_sets(rows: MapPilotSummary['views'], views: Views, replay: boolean): number {
    const matched = (view: Views[number]) => rows.find((row) => row.view === view && row.replay === replay && !row.quiet)?.matched ?? 0;
    return views.length ? Math.min(...views.map(matched)) : 0;
}

/** Each whole set of a fixed batch, in order: whether it mixes replay and fresh decisions, so that no reading can match it. */
export function mixed_sets({ decisions, reading }: Batch, size: number, began_rev: number): boolean[] {
    if (!reading.length || size < 1) return [];
    const fresh = decisions.filter((row) => row.counts).map((row) => row.rev > began_rev);
    return Array.from({ length: Math.floor(fresh.length / size) }, (_, i) => new Set(fresh.slice(i * size, (i + 1) * size)).size > 1);
}

/** Why no set matched. A whole set of one period fails only for want of a reading. */
export function why_unmatched(mixed: boolean[], over: boolean): string {
    if (!mixed.length) return 'no batch is fixed';
    const some = (n: number, one: string, many: string) => (n ? [n === 1 ? '1 set ' + one : `${n} sets ${many}`] : []);
    const split = mixed.filter(Boolean).length;
    const reading = over ? 'a reading within the limit' : 'a reading';
    return [
        ...some(split, 'mixes replay and fresh decisions', 'mix replay and fresh decisions'),
        ...some(mixed.length - split, 'is missing ' + reading, 'are each missing ' + reading),
    ].join(' and ');
}
