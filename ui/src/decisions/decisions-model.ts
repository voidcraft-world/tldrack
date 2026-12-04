/**
 * The DECISIONS window's own reading of what the bridge serves: which runs have a decision waiting on
 * the operator, in what order, and under whose name.
 *
 * It joins two polls (`/lead/state`, `/snapshot`) and decides nothing about a decision itself: what
 * waits, what a decision offers and what a press sends are `agent-rack/lead-client.ts`'s, and through
 * it the bridge's (`bridge/tldrack/lead/runs.py` owns what each verb does to a run).
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import { open_decisions, type Decision, type LeadRun, type LeadState } from '../agent-rack/lead-client.ts';

/** What the page needs of a session row: enough to name a lead the way its rack row does. */
export interface DecisionSessionRow {
    session: string;
    auto_name?: string;
}

/** One run with something waiting, as the page draws it. */
export interface DecisionGroup {
    run: LeadRun;
    /** The decisions waiting NOW: open and not deferred, newest first as the bridge sends them. */
    decisions: Decision[];
    /** The lead's name as its rack row prints it; null when the run has no lead session. */
    lead: string | null;
}

/**
 * Every run with a decision waiting. A run whose lead is running comes first, because its answer
 * unparks work at once; then the newest run. A run with nothing waiting is not listed: an empty card
 * asks for nothing.
 */
export function decision_groups(state: LeadState | null, sessions: readonly DecisionSessionRow[]): DecisionGroup[] {
    if (!state) return [];
    const names = new Map(sessions.map((row) => [row.session, row.auto_name || row.session]));
    return state.runs
        .map((run) => ({
            run,
            decisions: open_decisions(run),
            lead: run.lead_session ? names.get(run.lead_session) ?? run.lead_session : null,
        }))
        .filter((group) => group.decisions.length > 0)
        .sort((a, b) =>
            Number(b.run.lead_live) - Number(a.run.lead_live)
            || b.run.created_at - a.run.created_at
            || a.run.id.localeCompare(b.run.id));
}

/** How many decisions wait, and how many of them hold their steps parked. */
export function decision_counts(groups: readonly DecisionGroup[]): { waiting: number; blocking: number } {
    const all = groups.flatMap((group) => group.decisions);
    return { waiting: all.length, blocking: all.filter((decision) => decision.blocking).length };
}

/** The window's title: what the operator reads in a tab strip or a window list. */
export function decisions_title(groups: readonly DecisionGroup[] | null): string {
    if (groups === null) return 'Decisions · tldrack';
    const { waiting, blocking } = decision_counts(groups);
    if (waiting === 0) return 'Decisions · nothing waiting';
    return `Decisions · ${waiting} waiting${blocking > 0 ? ` · ${blocking} blocking` : ''}`;
}
