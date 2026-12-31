import {
    MAP_PAGE_MAX,
    MAP_REPLY_MAX,
    map_freshness,
    map_source_key,
    type MapRecord,
    type MapRun,
    type MapRunsReply,
    type MapSelection,
    type MapSelectReply,
    type ProjectRef,
    type SourceRef,
} from '@tldrack/schemas/project-map.ts';
import { PICK_PROJECT, type MapAddress } from './address.ts';
import { map_call, MapFailure } from './client.ts';

export type RunRow = Pick<MapRun, 'run' | 'record'> & Partial<Pick<MapRun, 'source' | 'title'>>;
export interface MapView {
    projects: ProjectRef[];
    selection: MapAddress;
    runs: RunRow[];
    more?: boolean;
    landing?: 'choose' | 'missing' | 'unresolved';
    pages?: number;
    record: MapRecord | null;
    page?: MapSelectReply;
    records?: MapRecord[];
}

export function same_selection(a: MapAddress, b: MapAddress): boolean {
    return a.project === b.project && a.ref === b.ref && a.known_at === b.known_at;
}

// A run can land on a record beyond page one. Keep the original revision and only
// draw a card from the page that actually holds it and its citations.
async function read_record(selection: MapSelection, signal: AbortSignal) {
    const request = { op: 'select', ...selection, limit: MAP_PAGE_MAX } as const;
    let page = await map_call(request, signal);
    const rev = page.rev;
    const records = new Map<string, MapRecord>();
    let selected: MapSelectReply | undefined;
    let before: number | undefined;
    for (;;) {
        if (!same_selection(selection, page.selection) || page.rev !== rev || (before !== undefined && page.records[0]?.rev >= before))
            throw new MapFailure('fault');
        for (const item of page.records) {
            if (records.has(item.id)) throw new MapFailure('fault');
            records.set(item.id, item);
        }
        if (page.records.some((r) => r.id === selection.ref)) selected = page;
        if (page.next_before === null) break;
        if (records.size >= MAP_REPLY_MAX) throw new MapFailure('full');
        before = page.next_before;
        page = await map_call({ ...request, rev, before }, signal);
    }
    const record = selection.ref && records.get(selection.ref);
    if (!selected || !record) throw new MapFailure('unknown_ref');
    return { page: selected, records: [...records.values()], record };
}

export async function load_map(selection: MapAddress, signal: AbortSignal, pages = 1, run?: string | null): Promise<MapView> {
    const { projects } = await map_call({ op: 'projects' }, signal);
    const view: MapView = { projects, selection, runs: [], record: null };
    // The rack knows no project id. Never search across projects, even for an exact run id.
    const project = selection.project ?? (run && projects.length === 1 ? projects[0].id : null);
    if (!project) return run ? { ...view, landing: 'choose' } : view;
    if (!projects.some((p) => p.id === project)) throw new MapFailure('unknown_project');
    let before: string | undefined;
    const seen = new Set<string>();
    for (let i = 0; i < pages || run; i++) {
        const reply: MapRunsReply = await map_call({ op: 'runs', project, before }, signal);
        if (reply.project.id !== project || reply.runs.some((row) => seen.has(row.source))) throw new MapFailure('fault');
        for (const row of reply.runs) seen.add(row.source);
        view.runs.push(...reply.runs);
        view.more = reply.next_before !== null;
        if (run) {
            const matches = reply.runs.filter((row) => row.run === run);
            if (matches.length === 1) {
                const [match] = matches;
                view.selection = { project, ref: match.record?.id ?? null, known_at: null };
                view.pages = i + 1;
                if (!match.record) view.landing = 'unresolved';
                break;
            }
            if (matches.length > 1 || !reply.next_before || seen.size >= MAP_REPLY_MAX)
                return { projects, selection: PICK_PROJECT, runs: [], record: null, landing: 'missing' };
        }
        if (!reply.next_before) break;
        before = reply.next_before;
    }
    return view.selection.ref ? { ...view, ...(await read_record(view.selection, signal)) } : view;
}

export async function read_source(project: string, id: string, cited: SourceRef | undefined, signal: AbortSignal) {
    if (cited && (cited.project !== project || cited.id !== id)) throw new MapFailure('unknown_ref');
    const { source, excerpt } = await map_call({ op: 'source', project, source: id }, signal);
    if (
        source.project !== project ||
        source.id !== id ||
        (cited && map_source_key(project, source.locator) !== map_source_key(cited.project, cited.locator))
    )
        throw new MapFailure('unknown_ref');
    return { source, excerpt };
}

export function stale_source(cited: SourceRef, current = cited): boolean {
    return (
        map_freshness({ revision: cited.revision, latest: current.latest }) === 'changed' ||
        (cited.revision !== null && current.revision !== null && cited.revision !== current.revision)
    );
}

export function revision_status(cited: SourceRef, current = cited): string {
    const { state, reason } = current.coverage;
    return [
        state !== 'covered' && [state, reason?.replaceAll('_', ' ')].join(' · '),
        stale_source(cited, current) ? 'Stale · revision changed' : (!cited.revision || !current.latest) && 'Revision unconfirmed',
    ]
        .filter(Boolean)
        .join(' · ');
}

export function select_result(record: MapRecord, page: MapSelectReply, records = page.records) {
    const links = page.edges.filter((edge) => edge.from_id === record.id || edge.to_id === record.id);
    const related = links.flatMap((edge) => {
        const outgoing = edge.from_id === record.id;
        if (edge.relation !== 'contradicts' && edge.relation !== 'replaces' && !(outgoing && edge.relation === 'raises')) return [];
        const id = outgoing ? edge.to_id : edge.from_id;
        const label = {
            contradicts: 'Conflict',
            raises: 'Next decision',
            replaces: outgoing ? 'Replaces' : 'Replaced by',
        }[edge.relation];
        return [{ edge, id, label, other: records.find((item) => item.id === id) }];
    });
    const citations = new Set(record.evidence);
    // A plan is context for a step, never proof of the work described in it.
    const steps = new Set(
        page.edges.filter((edge) => edge.relation === 'part_of' && citations.has(edge.from_id)).map((edge) => edge.to_id)
    );
    const plans = page.edges.filter((edge) => edge.relation === 'delivers' && (citations.has(edge.from_id) || steps.has(edge.from_id)));
    return {
        conflicts: related.filter(({ edge }) => edge.relation !== 'raises'),
        next: related.filter(({ edge }) => edge.relation === 'raises'),
        sources: [...new Set([...citations, ...plans.map((edge) => edge.to_id)])].map((id) => ({
            id,
            source: page.sources.find((item) => item.id === id),
            record: records.find((item) => item.id === id),
            gap: page.absent.find((item) => item.id === id),
            plan: plans.find((edge) => edge.to_id === id),
        })),
    };
}
