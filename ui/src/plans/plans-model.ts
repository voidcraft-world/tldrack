/**
 * The PLANS page's own reading of what the bridge serves: which plans are still running, where each
 * lives, who is on it, and which sessions a request can be put to.
 *
 * It joins three polls (`/plans`, `/lead/state`, `/snapshot`) and decides nothing about a plan
 * itself: a step's wave and status, and the card each plan draws, come from `agent-rack/plan-client.ts`
 * and through it from the bridge. What a plan is: owned by `bridge/tldrack/plan_doc.py` — see the note
 * there.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import type { LeadRun, LeadState } from '@tldrack/schemas/lead.ts';
import { plan_card, type PlanCardModel, type PlansState, type SyncedPlan } from '../agent-rack/plan-client.ts';

/** What the page needs of a live session row. */
export interface PlanSessionRow {
    session: string;
    state?: string;
    auto_name?: string;
    lineage?: { id: string } | null;
    lead?: { run: string | null } | null;
    worker?: { run: string; step: string } | null;
}

export interface PlanTile {
    plan: SyncedPlan;
    card: PlanCardModel;
    /** Every step the plan owes is done. */
    finished: boolean;
    /** The file's name, and the two folders above it: enough to tell two plans apart at a glance. */
    file: string;
    folder: string;
    /** How long since the last push, in words. */
    pushed: string;
    /** The sessions on it now: the run's lead and live workers, then whoever follows it on their own. */
    on_it: string[];
    /** The open LEAD run following it, when there is one: LEAD THIS PLAN then reads as running. */
    run: LeadRun | null;
}

/** `/work/app/docs/plans/load.html` → `load.html` in `docs/plans`. */
export function place_of(path: string): { file: string; folder: string } {
    const parts = path.split('/').filter(Boolean);
    return { file: parts.at(-1) ?? path, folder: parts.slice(-3, -1).join('/') };
}

/** A span of seconds in the shortest words that are still true: `just now`, `12 min ago`, `3 h ago`, `5 d ago`. */
export function ago(seconds: number): string {
    if (!Number.isFinite(seconds) || seconds < 60) return 'just now';
    if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
    if (seconds < 86_400) return `${Math.floor(seconds / 3600)} h ago`;
    return `${Math.floor(seconds / 86_400)} d ago`;
}

/** A row's name as the rack shows it: the topic label when it has one. */
export function session_label(row: PlanSessionRow): string {
    return row.auto_name ? `${row.auto_name} (${row.session})` : row.session;
}

/**
 * Every mirrored plan as a tile, the newest push first, split into what is still running and what is
 * finished. `now` is epoch seconds.
 */
export function plan_tiles(
    plans: PlansState | null | undefined,
    lead: LeadState | null | undefined,
    sessions: readonly PlanSessionRow[],
    now: number,
): { running: PlanTile[]; finished: PlanTile[] } {
    const by_lineage = new Map(sessions.flatMap((row) => (row.lineage?.id ? [[row.lineage.id, row] as const] : [])));
    const live = new Set(sessions.map((row) => row.session));
    const tiles = (plans?.plans ?? []).flatMap((plan): PlanTile[] => {
        const run = lead?.runs.find((candidate) => candidate.state === 'open' && candidate.plan_key === plan.key) ?? null;
        const card = plan_card({ run, own_step: null, plan });
        if (!card || card.kind !== 'plan') return [];
        const led = run ? [run.lead_session, ...run.steps.filter((step) => step.worker_live).map((step) => step.worker_session)] : [];
        const following = plan.followers.flatMap((id) => (by_lineage.has(id) ? [by_lineage.get(id)!.session] : []));
        const on_it = [...new Set([...led, ...following].filter((name): name is string => !!name && live.has(name)))];
        const { progress } = plan.view;
        return [{
            plan,
            card,
            finished: progress.owed > 0 && progress.done >= progress.owed,
            ...place_of(plan.path),
            pushed: ago(now - plan.synced_at),
            on_it,
            run,
        }];
    });
    return { running: tiles.filter((tile) => !tile.finished), finished: tiles.filter((tile) => tile.finished) };
}

export interface AskTarget {
    session: string;
    label: string;
    /** A lead does not write files, so NEW PLAN is not offered to it (`bridge/tldrack/plan_ask.py`). */
    lead: boolean;
}

/** The live sessions a request can be put to, by name. A worker is left out: it has one step to do. */
export function ask_targets(sessions: readonly PlanSessionRow[]): AskTarget[] {
    return sessions
        .filter((row) => !row.worker && row.state !== 'unknown')
        .map((row) => ({ session: row.session, label: session_label(row), lead: !!row.lead }))
        .sort((left, right) => left.label.localeCompare(right.label));
}
