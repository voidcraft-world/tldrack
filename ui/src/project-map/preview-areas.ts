import type { MapChange, MapChangesReply } from '@tldrack/schemas/map-catch-up.ts';

interface Trail {
    title: string;
    checks: number;
    contrary: number;
    entries: { change: MapChange; label: string; check: number | null }[];
}

interface Area {
    path: string | null;
    trails: Map<string | null, Trail>;
    changes: number;
    checks: number;
    contrary: number;
}

function file_path({ item }: MapChange) {
    return 'locator' in item && item.locator.kind === 'file' && item.coverage.state === 'covered' ? [item.locator.path] : [];
}

function paths_of(change: MapChange, current: Map<string, MapChange>): string[] {
    const { item } = change;
    if ('locator' in item) return file_path(change);
    if ('scope' in item && item.scope?.paths.length) return item.scope.paths;
    return item.evidence.flatMap((id) => {
        const file = current.get(id);
        return file ? file_path(file) : [];
    });
}

function question(group: string | null, current: Map<string, MapChange>): string {
    if (!group) return 'No linked question';
    const item = current.get(group)?.item;
    return item && 'title' in item ? item.title : group;
}

function evidence_label({ item, activity, question, previous }: MapChange): string {
    if ('relation' in item) return [item.from_id, item.relation, item.to_id, item.standing].join(' · ');
    if ('locator' in item) return [question ?? item.title, activity ?? item.locator.kind, item.coverage.state].join(' · ');
    if (item.kind === 'result') return [item.title, item.proof.kind].join(' · ');
    const opened = previous === null && (item.state === 'asked' || item.state === 'open');
    return [item.title, opened ? 'New question' : item.state].join(' · ');
}

/**
 * Use only the recap's loaded interval. Count a change once before spreading it across top-level paths.
 * A check is a distinct verified result at its last observed version. The sequence belongs to its question
 * across all areas, never to a path shared by unrelated questions. Keep earlier versions inspectable.
 */
export function preview_areas({ project, since, rev, changes }: MapChangesReply) {
    const unique = new Map<string, MapChange>();
    for (const change of changes) {
        if (change.item.project === project.id && change.rev > since && change.rev <= rev) unique.set(change.id, change);
    }
    const ordered = [...unique.values()].sort((a, b) => a.rev - b.rev);
    const current = new Map(ordered.map((change) => [change.item.id, change]));
    const areas = new Map<string | null, Area>();
    const checks = new Map<string, number>();
    let verified = 0;
    for (const change of ordered) {
        const { item, kind } = change;
        const earlier = 'rev' in item && current.get(item.id) !== change;
        const contrary =
            !earlier && kind === 'contrary' && 'relation' in item && item.relation === 'contradicts' && item.standing !== 'suggested';
        const target = contrary ? item.to_id : null;
        const group = target ? (current.get(target)?.group ?? target) : change.group;
        const checked = !earlier && kind === 'verified';
        const check = checked && group ? (checks.get(group) ?? 0) + 1 : null;
        if (checked) verified++;
        if (check && group) checks.set(group, check);

        const source = contrary ? current.get(item.from_id) : undefined;
        const paths = paths_of(source ?? change, current);
        const roots = new Set(paths.map((path) => (path.includes('/') ? path.split('/')[0] + '/' : './' + path)));
        const label = (earlier ? 'Earlier version · ' : '') + evidence_label(change);
        for (const path of roots.size ? roots : [null]) {
            let area = areas.get(path);
            if (!area) {
                area = { path, trails: new Map(), changes: 0, checks: 0, contrary: 0 };
                areas.set(path, area);
            }
            let trail = area.trails.get(group);
            if (!trail) {
                trail = { title: question(group, current), checks: 0, contrary: 0, entries: [] };
                area.trails.set(group, trail);
            }
            area.changes++;
            if (checked) {
                area.checks++;
                trail.checks++;
            }
            if (contrary) {
                area.contrary++;
                trail.contrary++;
            }
            trail.entries.push({ change, label, check });
        }
    }
    const rows = [...areas.values()].sort((a, b) => Number(!a.path) - Number(!b.path) || b.checks - a.checks || b.changes - a.changes);
    // Keep the questions with new evidence ahead of activity, especially in Unassigned.
    const depth = (group: string | null) => (group ? (checks.get(group) ?? 0) : 0);
    for (const area of rows) {
        area.trails = new Map([...area.trails].sort(([a, left], [b, right]) => right.contrary - left.contrary || depth(b) - depth(a)));
    }
    return {
        rows,
        touched: areas.size - Number(areas.has(null)),
        total: unique.size,
        verified,
        repeated: [...checks.values()].filter((n) => n > 1).length,
    };
}
