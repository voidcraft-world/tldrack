/** Citation checks and related records load with the card, path or drawer that displays them. */
import {
    MAP_ANSWER_KINDS,
    map_freshness,
    map_source_key,
    type MapRecord,
    type MapSelectReply,
    type SourceRef,
} from '@tldrack/schemas/project-map.ts';
import { map_call, MapFailure } from './client.ts';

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

function source_word(cited: SourceRef, current: SourceRef): string {
    const { state, reason } = current.coverage;
    if (state !== 'covered') return [state, reason?.replaceAll('_', ' ')].join(' ');
    if (stale_source(cited, current)) return 'revision changed';
    // Nothing pins a run, a step or a question, so none of them can be unconfirmed.
    return cited.revision !== null && current.latest === null ? 'revision unconfirmed' : 'covered';
}

/** What a path rests on, kind by kind, each source as it is and not as the run is on the whole. */
export function path_evidence(sources: SourceRef[], current: (source: SourceRef) => SourceRef): string[] {
    const kinds = new Map<string, Map<string, number>>();
    for (const source of sources) {
        const kind = source.locator.kind.replace('_', ' ');
        const word = source_word(source, current(source));
        const words = kinds.get(kind) ?? new Map<string, number>();
        words.set(word, (words.get(word) ?? 0) + 1);
        kinds.set(kind, words);
    }
    return [...kinds].map(([kind, words]) => {
        const said = [...words].map(([word, count]) => (words.size > 1 || count > 1 ? count + ' ' : '') + word);
        return kind + ' · ' + said.join(', ');
    });
}

/** The places that could hold an answer and were not read in full, for the whole view. */
export function unread_answers({ coverage }: MapSelectReply): string[] {
    return coverage
        .filter(({ kind, state }) => MAP_ANSWER_KINDS.some((k) => k === kind) && state !== 'covered' && state !== 'missing')
        .map(({ kind, state, reason }) => [kind, state, reason?.replaceAll('_', ' ')].join(' · '));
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
    if (record.kind === 'idea' && record.origin) citations.add(record.origin);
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
