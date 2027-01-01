import type { MapCited, MapDirectionFeature, MapDirectionReply, MapEntry, MapFeatureHistoryReply } from '@tldrack/schemas/map-direction.ts';
import { map_locator_schema } from '@tldrack/schemas/project-map.ts';

type NamedFeature = Pick<MapDirectionFeature, 'id' | 'slot' | 'name'>;

const COLUMNS = 8;

// The bridge assigns slots in acceptance order. Keep holes and a fixed pitch even when only one feature is visible.
export function place_features(features: readonly NamedFeature[]) {
    return features
        .map(({ id, name, slot }) => ({
            id,
            name,
            slot,
            x: (slot - 1) % COLUMNS,
            z: Math.floor((slot - 1) / COLUMNS),
        }))
        .sort((a, b) => a.slot - b.slot);
}

export interface SpaceMark {
    feature: string;
    x: number;
    y: number;
    z: number;
    kind: Exclude<MapEntry['kind'], 'activity'> | 'issue' | 'refuted';
    at: number;
    entry: string;
    title: string;
    state: string;
    sources: MapCited[];
}

interface RunStop {
    mark: SpaceMark;
    refs: string[];
}

interface HistoryOptions {
    /** Already loaded pages, including exceptions that project_direction leaves out. */
    history?: readonly MapFeatureHistoryReply[];
    /** Preview an earlier date within this read. */
    through?: number;
}

function marker_kind(entry: MapEntry, sources: MapCited[]): SpaceMark['kind'] | null {
    const missing_date = entry.at === null && entry.exception === 'undated';
    if ((entry.exception === null || missing_date) && entry.kind !== 'activity') {
        return entry.kind === 'verification' && entry.state === 'refuted' ? 'refuted' : entry.kind;
    }
    if (entry.exception === 'unsettled' && (entry.state === 'asked' || entry.state === 'open')) return 'issue';
    if (entry.exception === 'observation' && sources.some((row) => row.kind === 'finding' && row.state === 'open')) return 'issue';
    return null;
}

// Only an explicit run locator can draw a path. Several records (e.g. a step and its merge) can cite the same stop.
function cited_runs(sources: MapCited[]) {
    const runs = new Map<string, string[]>();
    for (const { kind, locator, ref } of sources) {
        if (!('run' in locator)) continue;
        const source = map_locator_schema.safeParse({ ...locator, kind }).data;
        if (!source || !('run' in source)) continue;
        const refs = runs.get(source.run) ?? [];
        refs.push(ref);
        runs.set(source.run, refs);
    }
    return runs;
}

function same_read(direction: MapDirectionReply, page: MapFeatureHistoryReply) {
    return (
        page.project.id === direction.project.id &&
        page.version === direction.version &&
        page.rev === direction.rev &&
        page.cutoff === direction.cutoff &&
        page.days === direction.days
    );
}

function loaded_history(direction: MapDirectionReply, history: readonly MapFeatureHistoryReply[]) {
    const pages: MapFeatureHistoryReply[] = [];
    const entries = new Map(direction.entries.map((entry) => [entry.id, entry]));
    const remaining = new Map<string, number>();
    const loaded = new Map<string, Set<string>>();
    for (const page of history) {
        if (!page.feature || !same_read(direction, page)) continue;
        pages.push(page);
        const id = page.feature.id;
        const ids = loaded.get(id) ?? new Set<string>();
        for (const entry of page.entries) {
            ids.add(entry.id);
            if (!entries.has(entry.id)) entries.set(entry.id, entry);
        }
        loaded.set(id, ids);
        remaining.set(id, page.total - ids.size);
    }
    const coverage = new Map<string, MapDirectionReply['coverage'][number]>();
    for (const read of [direction, ...pages]) {
        for (const area of read.coverage) {
            if (area.state === 'partial' || area.state === 'unavailable' || area.reason === 'removed') coverage.set(area.kind, area);
        }
    }
    return { entries, remaining, coverage: [...coverage.values()], partial: direction.partial || pages.some((page) => page.partial) };
}

export const HISTORY_GAP = 'History not fully loaded';

// The direction summary omits exceptions, including open issues. A page is not necessarily the entire history.
function history_gaps(feature: MapDirectionFeature, remaining = feature.exceptions) {
    const gaps: string[] = [];
    if (!feature.mapped) gaps.push('No mapping rules');
    if (remaining > 0) gaps.push(HISTORY_GAP);
    return gaps;
}

/** One project, one version. The stack is ordinal, oldest first, with direction.py's entry id tie break.
 * An entry may have several places but only one mark per place, however many pages mention it. */
export function plotted_history(direction: MapDirectionReply, { history = [], through = direction.cutoff }: HistoryOptions = {}) {
    const cutoff = Math.min(through, direction.cutoff);
    const { entries, remaining, coverage, partial } = loaded_history(direction, history);
    const gaps = new Map(direction.features.map((row) => [row.id, history_gaps(row, remaining.get(row.id))]));
    const places = place_features(direction.features).map((place) => ({
        ...place,
        marks: [] as SpaceMark[],
        undated: 0,
        gaps: gaps.get(place.id) ?? [],
    }));
    const by_id = new Map(places.map((place) => [place.id, place]));
    for (const entry of entries.values()) {
        // An undated mark cannot be placed on either side of a preview cutoff.
        if (entry.at !== null || !entry.records.length || !marker_kind(entry, entry.records)) continue;
        for (const { feature } of entry.features) {
            const place = by_id.get(feature);
            if (place) place.undated++;
        }
    }
    const runs = new Map<string, RunStop[]>();
    const ordered = [...entries.values()]
        .filter((entry): entry is MapEntry & { at: number } => entry.at !== null && entry.at <= cutoff)
        .sort((a, b) => a.at - b.at || (a.id < b.id ? -1 : 1));
    for (const entry of ordered) {
        const sources = entry.records.filter((row) => row.at === null || row.at <= cutoff);
        const kind = marker_kind(entry, sources);
        if (!kind || !sources.length) continue;
        const citations = cited_runs(sources);
        const here = entry.features.flatMap(({ feature }) => by_id.get(feature) ?? []).sort((a, b) => a.slot - b.slot);
        for (const { id, x, z, marks } of here) {
            const mark = {
                feature: id,
                x,
                y: marks.length + 1,
                z,
                kind,
                at: entry.at,
                entry: entry.id,
                title: entry.title,
                state: entry.state,
                sources,
            };
            marks.push(mark);
            for (const [run, refs] of citations) {
                const stops = runs.get(run) ?? [];
                stops.push({ mark, refs });
                runs.set(run, stops);
            }
        }
    }
    if (cutoff < direction.cutoff) {
        for (const { id, first_at } of direction.features) {
            const place = by_id.get(id);
            if (!place || place.marks.length) continue;
            place.gaps.push(
                first_at !== null && first_at <= cutoff ? 'Older work is known but not loaded' : 'No known dated work by this date'
            );
        }
    }
    const paths = [...runs]
        .filter(([, stops]) => stops.some(({ mark }) => mark.feature !== stops[0].mark.feature))
        .map(([run, stops]) => ({ run, stops }));
    return { project: direction.project.id, cutoff, places, paths, coverage, partial };
}

export type SpacePlot = ReturnType<typeof plotted_history>;
