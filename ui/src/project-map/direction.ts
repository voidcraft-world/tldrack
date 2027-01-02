import {
    MAP_DEPTH_KINDS,
    map_directions_request_schema,
    map_direction_reply_schema,
    map_feature_history_reply_schema,
    type MapDirectionReply,
    type MapEntry,
    type MapFeatureHistoryReply,
    type MapWindow,
} from '@tldrack/schemas/map-direction.ts';
import {
    map_feature_request_schema,
    map_features_error_schema,
    map_features_reply_schema,
    map_preview_features_reply_schema,
    map_commit_features_reply_schema,
    type MapFeatureRequest,
    type MapProposedFeature,
    type MapFeatureOverride,
    type MapPreviewFeaturesReply,
} from '@tldrack/schemas/map-features.ts';
import { MAP_PAGE_MAX } from '@tldrack/schemas/project-map.ts';
import { MapFailure, send_map } from './client.ts';

export const DIRECTION_SWITCHES = [
    'project_map',
    'shared_memory',
    'adversarial_review',
    'lead_lessons',
    'playbooks',
    'code_watch',
    'ledger_ingest',
    'coordinator',
];
export type Column = 'both' | MapWindow | 'depth';
export type DirectionRow = MapDirectionReply['unassigned'] & {
    id: string | null;
    name: string;
    mapped: boolean;
    mark: string;
    last: number | null;
};
type Rules = { features: MapProposedFeature[]; overrides: MapFeatureOverride[] };
export type Proposal = Rules & { project: string; if_version: number };

function require_match(matches: boolean) {
    if (!matches) throw new MapFailure('fault');
}

async function read_direction(body: object, signal: AbortSignal) {
    const request = map_directions_request_schema.parse(body);
    return send_map(request, true, signal);
}

export async function load_direction(project: string, days: number, signal: AbortSignal, cutoff?: number) {
    const page = map_direction_reply_schema.parse(await read_direction({ op: 'project_direction', project, days, cutoff }, signal));
    require_match(
        page.project.id === project &&
            page.days === days &&
            page.version === page.latest &&
            (cutoff === undefined || cutoff === page.cutoff)
    );
    return page;
}

// History includes earlier and excluded entries. Never splice a newer reading into a cell.
export async function more_history(
    page: MapDirectionReply,
    feature: string | null,
    signal: AbortSignal,
    previous?: MapFeatureHistoryReply
): Promise<MapFeatureHistoryReply> {
    const { project, cutoff, days, version, rev } = page;
    const body = {
        op: 'feature_history',
        project: project.id,
        cutoff,
        days,
        version,
        feature,
        limit: MAP_PAGE_MAX,
        after: previous?.next_after,
    };
    const reply = map_feature_history_reply_schema.parse(await read_direction(body, signal));
    require_match(
        reply.project.id === project.id &&
            (reply.feature?.id ?? null) === feature &&
            reply.days === days &&
            reply.cutoff === cutoff &&
            reply.version === version
    );
    if (reply.rev !== rev) throw new MapFailure('stale_rev');
    require_match(
        JSON.stringify(reply.coverage) === JSON.stringify(page.coverage) &&
            (!previous || (reply.total === previous.total && reply.counted === previous.counted))
    );
    const known = new Set(page.features.map((row) => row.id));
    require_match(reply.entries.every((entry) => entry.features.every((row) => known.has(row.feature))));
    const entries = [...(previous?.entries ?? []), ...reply.entries];
    require_match(
        new Set(entries.map((e) => e.id)).size === entries.length &&
            (reply.next_after ? entries.length < reply.total : entries.length === reply.total)
    );
    const named = [...(previous?.questions ?? []), ...reply.questions];
    return { ...reply, entries, questions: [...new Map(named.map((q) => [q.ref, q])).values()] };
}

export function direction_rows(page: MapDirectionReply, sort: 'order' | 'recent' | 'name', loose: boolean) {
    const marks = {
        new: page.partial ? 'First known' : 'First',
        continuing: 'Continuing',
        returning: 'Returning',
        unknown: 'First unknown',
    };
    const rows: DirectionRow[] = loose
        ? []
        : page.features.map((row) => ({
              ...row,
              mark: !row.mapped ? 'Outside scope' : row.touch ? marks[row.touch] : '',
              last: row.last_at,
          }));
    if (sort === 'name') rows.sort((a, b) => a.name.localeCompare(b.name));
    if (sort === 'recent') rows.sort((a, b) => (b.last ?? -1) - (a.last ?? -1));
    const last = page.entries.findLast((e) => e.features.length === 0)?.at ?? null;
    rows.push({ ...page.unassigned, id: null, name: 'Unassigned', mapped: true, mark: 'Outside breadth', last });
    return rows;
}

export function cell_entries(row: DirectionRow, column: Column, index: Map<string, MapEntry>) {
    const ids = column === 'prior' || column === 'current' ? row[column].entries : [...row.prior.entries, ...row.current.entries];
    const entries = ids.map((id) => {
        const entry = index.get(id);
        if (!entry) throw new MapFailure('fault');
        return entry;
    });
    return column === 'depth' ? entries.filter((e) => MAP_DEPTH_KINDS.some((kind) => e.kind === kind)) : entries;
}

/** Each position is local to its question. An arrow must never join two different questions. */
export function depth_strip(entries: MapEntry[], names: Map<string, string>) {
    const trails = new Map<string, string[]>();
    for (const entry of entries) {
        if (entry.kind === 'change') continue;
        for (const { ref, place } of entry.questions) {
            const trail = trails.get(ref) ?? [];
            trail.push(entry.kind + ' ' + place);
            trails.set(ref, trail);
        }
    }
    return [...trails].map(([ref, trail]) => ({
        ref,
        question: names.get(ref),
        sequence: trail.join(' → '),
    }));
}

export function evidence_groups(entries: MapEntry[], questions: MapDirectionReply['questions']) {
    const names = new Map(questions.map((q) => [q.ref, q]));
    const links = (e: MapEntry, kinds: string[]) =>
        e.records.some((r) => kinds.includes(r.kind)) || e.questions.some((q) => kinds.includes(names.get(q.ref)?.kind ?? ''));
    const last = entries.reduce((latest, e) => Math.max(latest, e.at ?? -1), -1);
    return {
        'All entries': entries,
        'Verified changes': entries.filter((e) => e.kind === 'change' && !e.exception),
        'Plans & steps': entries.filter((e) => links(e, ['plan_step', 'step'])),
        Findings: entries.filter((e) => links(e, ['finding'])),
        Reviews: entries.filter((e) => links(e, ['review'])),
        'Last activity': entries.filter((e) => e.at === last),
    };
}

export function feature_names(ids: string[], list: { id: string; name: string }[]) {
    return ids.map((id) => list.find((item) => item.id === id)?.name ?? 'Unknown feature').join(', ') || 'Unassigned';
}

async function rules_call(body: MapFeatureRequest, signal: AbortSignal) {
    const request = map_feature_request_schema.safeParse(body);
    if (!request.success) throw new MapFailure('invalid');
    return send_map(request.data, request.data.op === 'commit_features', signal, map_features_error_schema);
}

export async function load_features(project: string, version: number, signal: AbortSignal) {
    const page = map_features_reply_schema.parse(await rules_call({ op: 'features', project, limit: MAP_PAGE_MAX }, signal));
    require_match(page.project.id === project);
    if (page.version !== version || page.latest !== version) throw new MapFailure('stale_rev');
    return page;
}

function same_rules(sent: MapProposedFeature[], received: MapProposedFeature[], ids?: Map<string, string>) {
    return (
        sent.length === received.length &&
        sent.every(({ id, name, globs, parent }, i) => {
            const item = received[i];
            return (
                (id === item.id || (ids && id.startsWith('new-'))) &&
                (parent ? (ids?.get(parent) ?? parent) : null) === item.parent &&
                name === item.name &&
                JSON.stringify(globs) === JSON.stringify(item.globs)
            );
        })
    );
}

export async function preview_features(proposal: Proposal, signal: AbortSignal, previous?: MapPreviewFeaturesReply) {
    const raw = await rules_call(
        { op: 'preview_features', ...proposal, limit: MAP_PAGE_MAX, rev: previous?.rev, before: previous?.next_before ?? undefined },
        signal
    );
    const page = map_preview_features_reply_schema.parse(raw);
    require_match(
        page.project.id === proposal.project &&
            page.version === proposal.if_version &&
            same_rules(proposal.features, page.features) &&
            (!previous || (previous.rev === page.rev && previous.moved === page.moved && previous.renamed === page.renamed))
    );
    const affected = [...(previous?.affected ?? []), ...page.affected];
    const total = page.moved + page.renamed;
    require_match(
        new Set(affected.map((r) => r.record)).size === affected.length &&
            (page.next_before ? affected.length < total : affected.length === total)
    );
    return { ...page, affected };
}

export async function accept_features(proposal: Proposal, press: string, signal: AbortSignal) {
    const reply = map_commit_features_reply_schema.parse(await rules_call({ op: 'commit_features', ...proposal, press }, signal));
    const ids = new Map(proposal.features.map((feature, i) => [feature.id, reply.features[i]?.id]));
    const resolved = proposal.overrides.map(({ path, record, features }) => ({
        path,
        record,
        features: features.map((id) => ids.get(id)),
    }));
    require_match(same_rules(proposal.features, reply.features, ids) && JSON.stringify(resolved) === JSON.stringify(reply.overrides));
    return reply.version;
}
