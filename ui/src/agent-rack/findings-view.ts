/**
 * The words of one finding, and the actions that a press about it makes (`findings-page/ProblemPane.vue`,
 * `findings-page/problems-view.ts`). When the bridge is asked and what an outcome means: owned by `findings-client.ts` — see
 * the note there. What a decision applies to, and the bounds: owned by `schemas/src/findings.ts`.
 *
 * A checklist that the bridge sent none for reads `steps unknown`: it says null for "none" and for "could not read it" alike.
 *
 * Pure: it runs under bare `node --test`.
 */
import {
    finding_decision_schema,
    finding_link_action_schema,
    finding_link_schema,
    type FindingAction,
    type FindingAttachment,
    type FindingDecision,
    type FindingEntry,
    type FindingObserver,
    type FindingState,
} from '@tldrack/schemas/findings.ts';
import type { PlanProgress } from '@tldrack/schemas/plan.ts';

export const STATE_WORDS: Readonly<Record<FindingState, string>> = {
    open: 'Open',
    deferred: 'Deferred',
    resolved: 'Resolved',
    dismissed: 'Dismissed',
};

const ENTRY_WORDS = {
    captured: 'Reported',
    promoted: 'Kept from a note',
    repeated: 'Seen again',
    ungrouped: 'Taken out of its problem',
    claimed: 'Fix claimed',
} as const;

/** `4 of 4 done`: the work's own total, which no finding moves. */
export function progress_text(progress: PlanProgress | null | undefined): string {
    return progress ? `${progress.done} of ${progress.total} done` : 'steps unknown';
}

/** Session names can be reused. Only a lineage match can supply a current rack title for a saved name. */
export type SessionLabel = (lineage: string, saved: string) => string;

export function readable_name(name: string): string {
    if (/^wt-fix-[a-f0-9]{8}$/i.test(name)) return 'Fix worker';
    const worker = /^wt-lead-r\d{4}-[a-f0-9]{4}-(.+)$/i.exec(name);
    if (worker) return 'LEAD worker · ' + worker[1].replace(/^s(?=\d)/, 'step ').replaceAll('-', ' ');
    if (/^vc-\d+$/.test(name)) return 'Rack session';
    if (/^lead-.+-\d{4}-\d{4}(-\d+)?$/.test(name)) return 'LEAD session';
    return name;
}

export function actor_text(actor: FindingObserver | { kind: 'operator' }, label: SessionLabel): string {
    if (actor.kind === 'operator') return 'operator';
    return actor.kind === 'agent' ? 'agent ' + label(actor.lineage, actor.name) : 'reviewer ' + actor.name;
}

/** What one history entry did. Its reason, link and evidence are drawn beside it. */
export function entry_text(entry: FindingEntry): string {
    if (entry.kind === 'decided')
        return `${STATE_WORDS[entry.from]} → ${STATE_WORDS[entry.to]}${entry.by_itself ? ' by itself, as asked' : ''}`;
    if (entry.kind === 'linked') return entry.link.kind === 'fix' ? 'Proposed fix' : 'Same bug as';
    return ENTRY_WORDS[entry.kind];
}

export function link_text(link: FindingAttachment): string {
    return link.kind === 'fix' ? link.ref : link.finding;
}

/** The address to open, or null for text that is not one: a commit, a digest, a finding. */
export function link_href(text: string | undefined): string | null {
    const parsed = finding_link_schema.safeParse(text);
    return parsed.success ? parsed.data : null;
}

type Made = { ok: true; action: FindingAction } | { ok: false; error: string };

/**
 * The operator's decision at the rev they read, about one finding, or about a whole problem when its other findings are
 * named (`members`). The reason is required, and is the operator's: nothing here fills it in.
 */
export function make_decision(
    id: string,
    if_rev: number,
    action: FindingDecision,
    reason: string,
    members?: readonly { id: string; if_rev: number }[]
): Made {
    const whole = members === undefined ? {} : { group: true, members };
    const parsed = finding_decision_schema.safeParse({ action, id, if_rev, reason: reason.trim(), ...whole });
    if (parsed.success) return { ok: true, action: parsed.data };
    return { ok: false, error: reason.trim() === '' ? 'Write a reason first.' : 'That reason is too long, or is not plain text.' };
}

/** Evidence of a fix. It changes no state. */
export function make_fix(id: string, if_rev: number, ref: string): Made {
    const parsed = finding_link_action_schema.safeParse({ action: 'link', id, if_rev, link: { kind: 'fix', ref: ref.trim() } });
    return parsed.success
        ? { ok: true, action: parsed.data }
        : { ok: false, error: 'Give an https:// link or a full 40-character commit.' };
}
