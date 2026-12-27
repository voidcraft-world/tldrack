/**
 * What the FINDINGS section says and sends (`FindingsBar.vue`): its head, its readouts, and the actions a press makes.
 * When the bridge is asked and what an outcome means: owned by `findings-client.ts` — see the note there. What a
 * decision applies to, and the bounds: owned by `schemas/src/findings.ts`.
 *
 * A COUNT THAT IS NOT KNOWN IS NEVER DRAWN AS A NUMBER, and a checklist the bridge sent none for reads `steps unknown`: it
 * says null for "none" and for "could not read it" alike. Outside the open section only counts are drawn, never a finding's text.
 *
 * Pure, and imported only by the section's own component: a value import from `AgentRackComponent.vue` would put the
 * schemas on the first paint (`shared-memory-client.ts` § OFF THE FIRST PAINT). It runs under bare `node --test`.
 */
import {
    FINDING_DECISIONS,
    finding_decision_schema,
    finding_link_action_schema,
    finding_link_schema,
    finding_next_state,
    type FindingAction,
    type FindingAttachment,
    type FindingDecision,
    type FindingEntry,
    type FindingObserver,
    type FindingRecord,
    type FindingState,
} from '@tldrack/schemas/findings.ts';
import type { PlanProgress } from '@tldrack/schemas/plan.ts';

import type { FindingsCount, FindingsOutcome } from './findings-client.ts';

/** The live row of one lineage. A label is reused; a lineage never is, so a row is found by nothing else. */
interface FindingsSource {
    session: string;
    label: string;
}
export type FindingsSources = Readonly<Record<string, FindingsSource>>;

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

/** The head's readout, folded or open. */
export function count_text(count: FindingsCount): string {
    switch (count.status) {
        case 'loading':
            return 'counting…';
        case 'missing':
            return 'not on this bridge';
        case 'failed':
            return 'count unavailable';
        case 'ready': {
            const { open, deferred } = count.counts;
            return `${open} open${deferred ? ` · ${deferred} deferred` : ''}`;
        }
    }
}

/** A state's number on its tab, or nothing while it is not known. */
export function state_count(count: FindingsCount | undefined, state: FindingState): string {
    return count?.status === 'ready' ? ` · ${count.counts[state]}` : '';
}

/** `4 of 4 done`: the work's own total, which no finding moves. */
export function progress_text(progress: PlanProgress | null | undefined): string {
    return progress ? `${progress.done} of ${progress.total} done` : 'steps unknown';
}

/** One session's work and what was noticed beside it: `4 of 4 done · 2 findings open`. */
export function source_summary(progress: PlanProgress | null | undefined, count: FindingsCount | undefined): string {
    const work = progress_text(progress);
    if (count?.status !== 'ready') return `${work} · findings ${count_text(count ?? { status: 'loading' })}`;
    const { open, deferred } = count.counts;
    return `${work} · ${open} ${open === 1 ? 'finding' : 'findings'} open${deferred ? ` · ${deferred} deferred` : ''}`;
}

export function actor_text(actor: FindingObserver | { kind: 'operator' }): string {
    return actor.kind === 'operator' ? 'operator' : `${actor.kind} ${actor.name}`;
}

/** What one history entry did. Its reason, link and evidence are drawn beside it. */
export function entry_text(entry: FindingEntry): string {
    if (entry.kind === 'decided') return `${STATE_WORDS[entry.from]} → ${STATE_WORDS[entry.to]}`;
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

/** The decisions that apply to a finding in `state`. */
export function decisions_for(state: FindingState): FindingDecision[] {
    return FINDING_DECISIONS.filter((decision) => finding_next_state(state, decision) !== null);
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

/** The last action's outcome in one line; null when it is about something else. */
export function outcome_text(outcome: FindingsOutcome | null, finding: Pick<FindingRecord, 'id'>): string | null {
    if (outcome === null || outcome.action === 'promote' || outcome.target !== finding.id) return null;
    switch (outcome.status) {
        case 'sending':
            return 'Sending…';
        case 'done':
            return outcome.action === 'link'
                ? 'Fix evidence linked. The state did not change.'
                : `Recorded: ${STATE_WORDS[outcome.state]}.`;
        case 'finding_conflict':
        case 'group_conflict':
            return `Not recorded: ${outcome.error}`;
        case 'note_conflict':
        case 'refused':
            return `Not recorded: ${outcome.error}`;
        case 'unknown':
            return `Not confirmed: ${outcome.error}`;
    }
}
