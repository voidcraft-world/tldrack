import type { MapCited, MapDirectionFeature, MapDirectionReply, MapEntry, MapFeatureHistoryReply } from '@tldrack/schemas/map-direction.ts';
import { map_locator_schema } from '@tldrack/schemas/project-map.ts';

type NamedFeature = Pick<MapDirectionFeature, 'id' | 'slot' | 'name' | 'parent'>;
type Point = { x: number; z: number };

const COLUMNS = 8;

// In each unit square reserve the middle ninth for its owner and the other eight
// for longer slot addresses. Reading the low digits first spreads consecutive slots around
// the parent. The centre can follow the parent a little inside its reserved ninth.
function beside(parent: Point, slot: number) {
    let x = 0,
        z = 0,
        side = 1;
    while (slot) {
        side /= 3;
        const digit = (slot - 1) % 8;
        const cell = digit < 4 ? digit : digit + 1;
        x += ((cell % 3) - 1) * side;
        z += (Math.floor(cell / 3) - 1) * side;
        slot = Math.floor((slot - 1) / 8);
    }
    function nearest(offset: number, origin: number) {
        const center = Math.round(origin - offset) + offset;
        return center + ((origin - center) * side) / 4;
    }
    return { x: nearest(x, parent.x), z: nearest(z, parent.z) };
}

function feature_tree<T extends NamedFeature>(features: readonly T[]) {
    const tree: { row: T; place: Point & Omit<NamedFeature, 'parent'>; depth: number; branch: boolean }[] = [];
    const children = new Map<string | null, T[]>();
    for (const row of [...features].sort((a, b) => a.slot - b.slot)) {
        const siblings = children.get(row.parent) ?? [];
        siblings.push(row);
        children.set(row.parent, siblings);
    }
    function visit(parent: string | null, origin: Point | null, depth: number) {
        for (const row of children.get(parent) ?? []) {
            const { id, name, slot } = row;
            const point = origin ? beside(origin, slot) : { x: (slot - 1) % COLUMNS, z: Math.floor((slot - 1) / COLUMNS) };
            const branch = children.has(id);
            tree.push({ row, place: { id, name, slot, ...point }, depth, branch });
            if (branch) visit(id, point, depth + 1);
        }
    }
    visit(null, null, 0);
    return tree;
}

export function place_features(features: readonly NamedFeature[]) {
    return feature_tree(features)
        .map(({ place }) => place)
        .sort((a, b) => a.slot - b.slot);
}

export interface SpaceMark {
    feature: string;
    source_feature: string;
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
    open_branches?: ReadonlySet<string>;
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
export function plotted_history(
    direction: MapDirectionReply,
    { history = [], through = direction.cutoff, open_branches }: HistoryOptions = {}
) {
    const cutoff = Math.min(through, direction.cutoff);
    const { entries, remaining, coverage, partial } = loaded_history(direction, history);
    const owners = new Map<string, string>();
    const earliest = new Map<string, number>();
    const tree = feature_tree(direction.features);
    function stack({ row, place, depth, branch }: (typeof tree)[number]) {
        const closed = branch && !!open_branches && !open_branches.has(row.id);
        return {
            ...place,
            parent: row.parent,
            depth,
            branch,
            closed,
            whole: closed && cutoff === direction.cutoff ? row.own_and_below : undefined,
            marks: [] as SpaceMark[],
            undated: 0,
            gaps: [] as string[],
        };
    }
    type Stack = ReturnType<typeof stack>;
    const by_id = new Map<string, Stack>();
    const places: Stack[] = [];
    for (const node of tree) {
        const { row } = node;
        const parent = row.parent && by_id.get(row.parent);
        const place = parent && parent.closed ? parent : stack(node);
        if (place !== parent) places.push(place);
        by_id.set(row.id, place);
        owners.set(row.id, place.id);
        for (const gap of history_gaps(row, remaining.get(row.id))) if (!place.gaps.includes(gap)) place.gaps.push(gap);
        if (row.first_at !== null) earliest.set(place.id, Math.min(earliest.get(place.id) ?? Infinity, row.first_at));
    }
    // A citation shared by siblings belongs to the folded stack only once. Pick a
    // feature that actually cites it, preferring the parent's own entry when present.
    function stops_for(entry: MapEntry) {
        const stops = new Map<Stack, string>();
        for (const { feature } of entry.features) {
            const place = by_id.get(feature);
            if (place && (place.id === feature || !stops.has(place))) stops.set(place, feature);
        }
        return [...stops].sort(([a], [b]) => a.slot - b.slot);
    }
    for (const entry of entries.values()) {
        // An undated mark cannot be placed on either side of a preview cutoff.
        if (entry.at !== null || !entry.records.length || !marker_kind(entry, entry.records)) continue;
        for (const [place] of stops_for(entry)) place.undated++;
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
        for (const [{ id, x, z, marks }, source_feature] of stops_for(entry)) {
            const mark = {
                feature: id,
                source_feature,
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
        for (const place of places) {
            if (place.marks.length) continue;
            place.gaps.push(
                (earliest.get(place.id) ?? Infinity) <= cutoff ? 'Older work is known but not loaded' : 'No known dated work by this date'
            );
        }
    }
    const paths = [...runs]
        .filter(([, stops]) => stops.some(({ mark }) => mark.feature !== stops[0].mark.feature))
        .map(([run, stops]) => ({ run, stops }));
    return { project: direction.project.id, cutoff, places, owners, paths, coverage, partial, features: direction.features };
}

export type SpacePlot = ReturnType<typeof plotted_history>;

// Pack roots by their own slot order. Folding never removes a root, so the
// same centres survive even when most slots belong to hidden descendants.
function root_point(slot: number) {
    const ring = Math.ceil(Math.sqrt(slot)) - 1;
    const offset = slot - ring * ring - 1;
    return offset < ring ? { x: ring, z: offset } : { x: 2 * ring - offset, z: ring };
}

export const ROOT_SPACING = 4;

// Reserve roots, then take the nearest free square around each parent in
// sibling order. Work on integer cells across the whole tree so a fold cannot
// move another family into the vacated cells. Only visible cells affect fit.
function family_cells(features: readonly NamedFeature[]) {
    const cells = new Map<string, Point>();
    const occupied = new Set<string>();
    function cell_for(id: string) {
        const point = cells.get(id);
        if (!point) throw new Error('Feature missing from the scene layout');
        return point;
    }
    function claim(id: string, x: number, z: number) {
        const key = x + ',' + z;
        if (occupied.has(key)) return false;
        occupied.add(key);
        cells.set(id, { x, z });
        return true;
    }
    const children = [];
    for (const feature of [...features].sort((a, b) => a.slot - b.slot)) {
        if (feature.parent) children.push({ id: feature.id, parent: feature.parent });
        else {
            const root = root_point(cells.size + 1);
            claim(feature.id, root.x * 3, root.z * 3);
        }
    }
    while (children.length) {
        const index = children.findIndex((child) => cells.has(child.parent));
        if (index < 0) break;
        const [{ id, parent }] = children.splice(index, 1);
        const { x, z } = cell_for(parent);
        rings: for (let r = 1; ; r++) {
            for (let i = 0; i < 2 * r; i++) {
                const d = i % 2 ? (i + 1) / 2 : -i / 2;
                if (claim(id, x + d, z - r) || claim(id, x - d, z + r) || claim(id, x - r, z - d) || claim(id, x + r, z + d)) break rings;
            }
        }
    }
    return cell_for;
}

export function scene_places(places: SpacePlot['places'], features: readonly NamedFeature[] = places) {
    const nested = places.some((place) => place.branch);
    const cell_for = family_cells(features);
    const points = places.map((place) => {
        const { x, z } = cell_for(place.id);
        return { ...place, x: (x * ROOT_SPACING) / 3, z: (z * ROOT_SPACING) / 3, size: nested ? 1.8 : 1 };
    });
    // Only neighbours sharing a tight space need smaller bases. Never zoom
    // the whole project out because two distant descendants are close.
    for (const place of points) {
        for (const other of points) {
            if (other === place) continue;
            place.size = Math.min(place.size, Math.max(Math.abs(place.x - other.x), Math.abs(place.z - other.z)));
        }
    }
    return points;
}

// Clip a ground line to each unrelated base plus a margin. The inflated squares
// are disjoint, so walking their rims in crossing order never hits another base.
export function parent_line(start: Point, end: Point, places: readonly (Point & { size: number })[]) {
    const dx = end.x - start.x,
        dz = end.z - start.z;
    function interval(origin: number, delta: number, center: number, radius: number) {
        const d = center - origin;
        if (!delta) return Math.abs(d) <= radius ? [-Infinity, Infinity] : [Infinity, -Infinity];
        return [d / delta - radius / Math.abs(delta), d / delta + radius / Math.abs(delta)];
    }
    const point = (t: number) => ({ x: start.x + t * dx, z: start.z + t * dz });
    const hits = places.flatMap((base) => {
        if (base === start || base === end) return [];
        const radius = 0.45 * base.size;
        const [left, right] = interval(start.x, dx, base.x, radius);
        const [near, far] = interval(start.z, dz, base.z, radius);
        const enter = Math.max(left, near),
            exit = Math.min(right, far);
        if (enter >= exit || exit <= 0 || enter >= 1) return [];
        const a = point(enter),
            b = point(exit);
        const vertical_in = left >= near,
            vertical_out = right <= far;
        let corners: Point[];
        if (vertical_in !== vertical_out) corners = [vertical_in ? { x: a.x, z: b.z } : { x: b.x, z: a.z }];
        else {
            const axis = vertical_in ? 'z' : 'x';
            const edge = base[axis] + (a[axis] + b[axis] >= 2 * base[axis] ? radius : -radius);
            corners = [
                { ...a, [axis]: edge },
                { ...b, [axis]: edge },
            ];
        }
        return [{ enter, points: [a, ...corners, b] }];
    });
    return [start, ...hits.sort((a, b) => a.enter - b.enter).flatMap((hit) => hit.points), end];
}
