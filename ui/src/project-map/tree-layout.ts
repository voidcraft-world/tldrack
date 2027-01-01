import { idea_word } from './record-words.ts';
import { map_event_order, type MapRecord, type MapTreeReply, type SourceRef } from '@tldrack/schemas/project-map.ts';

export interface TracePosition {
    focus?: string;
    expanded: string[];
}

export interface TraceLink {
    id: string;
    source: string;
    target: string;
    label: string;
    suggested: boolean;
    reason?: string | null;
    shared?: boolean;
    contrary?: boolean;
}

export function source_label({ locator, title }: SourceRef): string {
    return locator.kind === 'step' ? [locator.run, locator.step, title].join(' · ') : locator.kind.replace('_', ' ') + ' · ' + title;
}

/** A step that the lead gave up. It is no event of the path: it is of the same run, and `linked` when a record here names it. */
export interface SetAside {
    source: SourceRef;
    at: number | null;
    reason: string | null;
    linked: boolean;
}

// One ordering for focus and reading. The grid starts a row at each result or
// overflow of either side. Sharing a row has no bearing on the links.
export function layout_branches({ page, branches }: MapTreeReply) {
    const by_id = new Map(page.records.map((r) => [r.id, r]));
    const sources = new Map(page.sources.map((s) => [s.id, s]));
    const sides = new Map(branches.map((b) => [b.id, b]));
    const parts = new Map<string, string[]>();
    const links: TraceLink[] = [];
    for (const edge of page.edges) {
        const { id, from_id: source, to_id: target, relation, standing, reason } = edge;
        const suggested = standing === 'suggested';
        if (relation === 'part_of' && !suggested && sources.get(target)?.locator.kind === 'step') {
            const steps = parts.get(source) ?? [];
            steps.push(target);
            parts.set(source, steps);
        }
        if (by_id.has(source) && by_id.has(target)) {
            const unsettled = relation === 'settles' && !sides.get(target)?.grounds.includes(source);
            const label = (unsettled ? 'Settlement link without closure' : relation) + ' · ' + standing;
            links.push({ id, source, target, label, suggested, reason, contrary: relation === 'contradicts' });
        }
    }
    const cursors = [0, 0, 0];
    const results = new Map<string, string | null>();
    const rows = [...page.records].sort(map_event_order).map((record) => {
        const { id } = record;
        const branch = sides.get(id);
        const column = !branch ? 2 : branch.grounds.length ? 1 : 3;
        const row = Math.max(cursors[1], cursors[column - 1] + 1);
        cursors[column - 1] = row;
        const grounds = branch?.grounds.flatMap((ref) => by_id.get(ref) ?? []) ?? [];
        const refs = new Set(record.evidence);
        if (record.kind === 'idea' && record.origin) refs.add(record.origin);
        for (const ref of refs) {
            if (by_id.has(ref)) links.push({ id: id + ref, source: id, target: ref, label: 'Cites', suggested: false });
            for (const step of parts.get(ref) ?? []) refs.add(step);
        }
        const citations = [...refs].flatMap((ref) => sources.get(ref) ?? []);
        const steps = citations.filter((s) => s.locator.kind === 'step');
        if (record.kind === 'result') {
            for (const step of steps) results.set(step.id, results.has(step.id) ? null : id);
        }
        const shared = record.kind === 'decision' && steps.length > 1 ? steps.map(source_label) : [];
        const gaps = page.absent.filter((item) => refs.has(item.id));
        const status = branch?.status;
        const draft = record.kind === 'idea' && record.state === 'proposed';
        const label = draft
            ? idea_word(record.state)
            : status === 'parked'
              ? 'Set aside'
              : (status ?? (record.kind === 'result' ? record.proof.kind : record.state));
        return {
            id,
            record,
            column,
            row,
            grounds,
            citations,
            steps,
            shared,
            gaps,
            label,
            links: [] as TraceLink[],
            selected: id === page.selection.ref,
        };
    });
    // A common step names context, never a direction. Leave ambiguous
    // memberships in the citations rather than connecting arbitrary results.
    for (const { id, record, steps } of rows) {
        if (record.kind === 'result') continue;
        for (const step of steps) {
            const target = results.get(step.id);
            if (target && step.locator.kind === 'step')
                links.push({
                    id: id + step.id,
                    source: id,
                    target,
                    label: 'Shared step · ' + step.locator.step,
                    suggested: false,
                    shared: true,
                });
        }
    }
    const events = new Map(rows.map((r) => [r.id, r]));
    const connections = links.map((link) => {
        const source = events.get(link.source);
        const target = events.get(link.target);
        if (!source || !target) throw new Error('Missing endpoint on the path');
        source.links.push(link);
        if (source !== target) target.links.push(link);
        const from = source.column;
        const to = target.column;
        const side = from === 3 ? 'left' : 'right';
        return {
            ...link,
            sourceHandle: from === to ? side : from < to ? 'right' : 'left',
            targetHandle: from === to ? side : from < to ? 'left' : 'right',
        };
    });
    const named = new Set(rows.flatMap((row) => row.citations.map((source) => source.id)));
    const aside: SetAside[] = page.sources
        .flatMap((source) => (source.abandoned ? [{ source, ...source.abandoned, linked: named.has(source.id) }] : []))
        .sort((a, b) => (a.at ?? Infinity) - (b.at ?? Infinity) || a.source.title.localeCompare(b.source.title));
    return { rows, by_id, links: connections, aside };
}

export function summary(record: MapRecord): string {
    if (record.kind === 'result') return record.outcome ?? record.reason ?? 'Outcome unknown';
    if (record.kind === 'decision' && record.answer) return record.answer;
    return record.reason ?? record.detail ?? (record.kind === 'idea' ? record.test : null) ?? 'No detail recorded';
}
