import { map_branches_of, MAP_FEATURES_MAX, MAP_FEATURE_ID_RE } from '@tldrack/schemas/map-features.ts';
import { MAP_DIRECTION_DAYS_DEFAULT, type MapDirectionReply, type MapFeatureHistoryReply } from '@tldrack/schemas/map-direction.ts';
import { more_history, type DirectionRow } from './direction.ts';
import { map_hash } from './address.ts';
import type { MapView } from './selection.ts';

// After checking project access, give a link the same Back destination as a pick from the tree.
export function open_feature_link(view: MapView) {
    const { project, feature } = view.selection;
    if (!feature || !project) return;
    view.selection = { project, ref: null, known_at: null };
    const path = map_hash(view.selection);
    history.replaceState({ ...history.state, path, panels: {} }, '', path);
    const cell = { id: feature, days: MAP_DIRECTION_DAYS_DEFAULT, column: 'both' };
    history.pushState({ ...history.state, panels: { cell } }, '');
}

export const OWN_WORK = 'Own work only · See Branch in the tree for the total.';

type Features = MapDirectionReply['features'];

export function feature_outline(features: Features, rows: DirectionRow[], open: Set<string>) {
    const parents = new Map(features.map((f) => [f.id, f.parent]));
    const siblings = new Map<string | null, DirectionRow[]>();
    for (const row of rows) {
        const parent = (row.id && parents.get(row.id)) || null;
        const children = siblings.get(parent) ?? [];
        children.push(row);
        siblings.set(parent, children);
    }
    const visible: { row: DirectionRow; parent: string | null; level: number; position: number; size: number; expanded?: boolean }[] = [];
    function visit(parent: string | null, level: number) {
        const children = siblings.get(parent) ?? [];
        children.forEach((row, i) => {
            const expanded = row.id && siblings.has(row.id) ? open.has(row.id) : undefined;
            visible.push({ row, parent, level, position: i + 1, size: children.length, expanded });
            if (expanded) visit(row.id, level + 1);
        });
    }
    visit(null, 1);
    return visible;
}

export function reveal_features(features: Features, ids: (string | null | undefined)[], open: Set<string>) {
    const paths = map_branches_of(features);
    for (const id of ids) {
        if (id) for (const ancestor of paths.get(id)?.slice(1) ?? []) open.add(ancestor);
    }
}

// Only opaque branch ids survive a visit. A denied or malformed store just starts folded.
export function branch_memory(project: string) {
    const key = 'tldrack:map-branches:' + project;
    return {
        read() {
            try {
                const ids = localStorage.getItem(key)?.split(',') ?? [];
                return new Set(ids.slice(0, MAP_FEATURES_MAX).filter((id) => MAP_FEATURE_ID_RE.test(id)));
            } catch {
                return new Set<string>();
            }
        },
        write(features: Features, open: Set<string>) {
            try {
                const branches = new Set(features.map((f) => f.parent));
                localStorage.setItem(key, [...open].filter((id) => branches.has(id)).join(','));
            } catch {
                // The in-memory tree still works.
            }
        },
    };
}

// Each feature has its own cursor. Advance one page per unfinished list at the grid's revision and cutoff.
export async function branch_history(page: MapDirectionReply, id: string, signal: AbortSignal, previous?: MapFeatureHistoryReply[]) {
    const pages: MapFeatureHistoryReply[] = [];
    const saved = new Map(previous?.map((reply) => [reply.feature?.id, reply]));
    const paths = map_branches_of(page.features);
    for (const { id: feature, mapped } of page.features) {
        if (!mapped || !paths.get(feature)?.includes(id)) continue;
        const last = saved.get(feature);
        pages.push(last && !last.next_after ? last : await more_history(page, feature, signal, last));
    }
    const unique = new Map(pages.flatMap((reply) => reply.entries.map((entry) => [entry.id, entry] as const)));
    return {
        pages,
        entries: [...unique.values()].sort((a, b) => (b.at ?? -1) - (a.at ?? -1)),
        questions: pages.flatMap((reply) => reply.questions),
        more: pages.some((reply) => reply.next_after),
    };
}
