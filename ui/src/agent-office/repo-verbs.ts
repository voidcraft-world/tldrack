/**
 * The REPO view's four big buttons and everything that reads beside them: the readout line, the
 * plan sheet a first press opens, the progress line of a walk, the ARCHIVED fold and the
 * repository chips. What each draws and what a press sends, in the shape of `office-menu.ts`.
 *
 * | Button          | Label                                  | Press                         |
 * |-----------------|----------------------------------------|-------------------------------|
 * | FETCH           | `FETCH`, `FETCHING…` while running     | one press                     |
 * | CLEANUP         | `CLEANUP 106`, armed `RUN CLEANUP 106` | two: the plan, then the walk  |
 * | DELETE ABSORBED | `DELETE ABSORBED 2`, armed `RUN DELETE 2` | two: the plan, then the walk |
 * | PRUNE           | `PRUNE 3`                              | one: only records whose directory is already gone |
 *
 * NOT A SECOND PLANNER. Every count, every `ok` and every `why` is the payload's, which is the
 * planner's (`engine/terminal/repo-payload.ts` owns the projection). This file decides only how a
 * verb looks and which press it takes; the repo owner (`agent-rack/repo-owner.ts`) re-plans from a
 * fresh read before it writes anything, whatever this file drew.
 *
 * ── The arm ────────────────────────────────────────────────────────────────
 * CLEANUP and DELETE ABSORBED take two presses. The first arms the button and sends
 * `{verb: 'plan', plan}`, and the owner publishes the plan the sheet draws; the second press runs
 * it. The arm has NO timer (`arm-logic.ts` owns the null timeout): reading 106 rows takes longer
 * than a few seconds. `repo_arm_next` is what drops it instead, on every new view: the sheet
 * closed or moved to the other verb, the verb's count changed (what the operator read is no longer
 * what would run), the verb went off, the view closed, or the rack stopped answering. Until the
 * sheet has been on screen once the arm waits for it, and the button does not read `RUN …`: a
 * second press then is ignored, because a plan nobody saw is not a confirmed plan.
 *
 * Pure: `RepoVerbBar.vue` holds the latch and draws; `tests/unit/repo-verbs.test.ts` holds this.
 */
import type {
    RepoPayload,
    RepoPlan,
    RepoPlanVerb,
    RepoRequest,
    RepoVerb,
    RepoVerbId,
    RepoWalkVerb,
} from '../engine/terminal/repo-payload.ts';

export interface RepoVerbItem {
    id: RepoVerbId;
    /** The button's text, the count inside it: `CLEANUP 106`, `RUN CLEANUP 106`. */
    label: string;
    /** The title: why it is off, or what a press does. */
    title: string;
    /** `send` acts on one press, `arm` on the second; `none` is drawn dim and dead. */
    press: 'send' | 'arm' | 'none';
    armed: boolean;
    /** This verb's work is in flight (FETCHING…, a walk). */
    running: boolean;
    count: number;
}

const VERB_NAME: Readonly<Record<RepoVerbId, string>> = {
    fetch: 'FETCH',
    cleanup: 'CLEANUP',
    absorbed: 'DELETE ABSORBED',
    prune: 'PRUNE',
};

/** The armed label: what the second press does, with the same count. */
const ARMED_NAME: Readonly<Record<RepoPlanVerb, string>> = {
    cleanup: 'RUN CLEANUP',
    absorbed: 'RUN DELETE',
};

/** What a live press does, for the title. */
const PRESS_TITLE: Readonly<Record<RepoVerbId, string>> = {
    fetch: 'Fetches the remote, then reads the PR states · one press',
    cleanup: 'Shows what goes first · the second press runs it',
    absorbed: 'Shows what goes first · each tip is archived before its branch goes, RESTORE undoes it',
    prune: 'Drops worktree records whose directory is already gone · no directory and no branch is touched',
};

/** The planner always says why a counted verb is off; these stand in only if it ever does not. */
const NOTHING: Readonly<Record<RepoVerbId, string>> = {
    fetch: 'refused',
    cleanup: 'nothing to clean up',
    absorbed: 'nothing absorbed',
    prune: 'nothing to prune',
};

export const REPO_NOT_ANSWERING = 'the rack is not answering';
export const REPO_WAITING = 'waiting for the repository';

const is_plan_verb = (id: RepoVerbId): id is RepoPlanVerb => id === 'cleanup' || id === 'absorbed';

function verb_of(view: RepoPayload | null, id: RepoVerbId): RepoVerb | null {
    return view?.verbs.find((verb) => verb.id === id) ?? null;
}

/**
 * The four buttons, always four and always in this order: FETCH, CLEANUP, DELETE ABSORBED, PRUNE.
 * `armed` is the verb whose arm is live AND whose plan sheet has been on screen, or null.
 * `usable` false (the rack is stale or unreachable) kills every one.
 */
export function repo_verbs(view: RepoPayload | null, armed: RepoVerbId | null, usable: boolean): RepoVerbItem[] {
    return (['fetch', 'cleanup', 'absorbed', 'prune'] as const).map((id): RepoVerbItem => {
        const verb = verb_of(view, id);
        const count = verb?.count ?? 0;
        const running = verb?.running ?? false;
        const counted = id === 'fetch' ? '' : ` ${count}`;
        const dead = (title: string): RepoVerbItem => ({
            id,
            label: id === 'fetch' && running ? 'FETCHING…' : `${VERB_NAME[id]}${counted}`,
            title,
            press: 'none',
            armed: false,
            running,
            count,
        });
        if (!usable) return dead(REPO_NOT_ANSWERING);
        if (view === null || verb === null) return dead(REPO_WAITING);
        if (!verb.ok) return dead(verb.why ?? NOTHING[id]);
        // The planner's gate already says `nothing to …` at zero; this is the belt.
        if (id !== 'fetch' && count === 0) return dead(verb.why ?? NOTHING[id]);
        if (running) return dead(`${VERB_NAME[id]} is running`);
        if (!is_plan_verb(id)) {
            return { id, label: `${VERB_NAME[id]}${counted}`, title: PRESS_TITLE[id], press: 'send', armed: false, running, count };
        }
        const is_armed = armed === id;
        return {
            id,
            label: is_armed ? `${ARMED_NAME[id]}${counted}` : `${VERB_NAME[id]}${counted}`,
            title: is_armed ? `Runs the plan on the sheet: ${count} ${count === 1 ? 'item' : 'items'}` : PRESS_TITLE[id],
            press: 'arm',
            armed: is_armed,
            running,
            count,
        };
    });
}

// ── the arm ─────────────────────────────────────────────────────────────────

/** The bar's arm, beside the latch's key: what was read when it armed. */
export interface RepoArm {
    verb: RepoPlanVerb;
    /** The verb's count at the first press: a different count drops the arm. */
    count: number;
    /** The sheet for this verb has been on screen since the first press. */
    seen: boolean;
}

/** The arm a first press on `verb` starts, or null when that verb takes no arm now. */
export function repo_arm_start(view: RepoPayload | null, verb: RepoVerbId, usable: boolean): RepoArm | null {
    if (!is_plan_verb(verb)) return null;
    const item = repo_verbs(view, null, usable).find((entry) => entry.id === verb);
    if (!item || item.press !== 'arm') return null;
    return { verb, count: item.count, seen: view?.plan?.verb === verb };
}

/**
 * The arm once `view` arrives: the same arm (with `seen` brought up to date), or null to drop it.
 * The header owns the rules; there is no clock among them.
 */
export function repo_arm_next(arm: RepoArm, view: RepoPayload | null, usable: boolean): RepoArm | null {
    if (!usable || view === null) return null;
    const verb = verb_of(view, arm.verb);
    if (verb === null || !verb.ok || verb.running || verb.count === 0 || verb.count !== arm.count) return null;
    if (view.plan?.verb === arm.verb) return arm.seen ? arm : { ...arm, seen: true };
    // The sheet was on screen and is not now: it closed, or another verb's plan replaced it.
    // Before that, the plan this press asked for is still on its way: wait for it.
    return arm.seen ? null : arm;
}

// ── the readout ─────────────────────────────────────────────────────────────

export interface RepoReadoutPart {
    band: 'clean' | 'absorbed' | 'needs_you' | 'in_use';
    text: string;
}

/** `CLEAN 106 · ABSORBED 2 · NEED YOU 5 · IN USE 3`: a band at 0 is left out. */
export function repo_readout(view: RepoPayload | null): RepoReadoutPart[] {
    if (view === null) return [];
    const bands: [RepoReadoutPart['band'], string, number][] = [
        ['clean', 'CLEAN', view.counts.clean],
        ['absorbed', 'ABSORBED', view.counts.absorbed],
        ['needs_you', 'NEED YOU', view.counts.needs_you],
        ['in_use', 'IN USE', view.counts.in_use],
    ];
    return bands.filter(([, , count]) => count > 0).map(([band, word, count]) => ({ band, text: `${word} ${count}` }));
}

// ── the plan sheet ──────────────────────────────────────────────────────────

export interface RepoSheetSection {
    key: 'remove' | 'delete' | 'prune';
    title: string;
    count: number;
    lines: string[];
}

export interface RepoSheetRefusal {
    reason: string;
    count: number;
    /** The branches named under the reason; `more` is how many were not. */
    sample: string[];
    more: number;
}

export interface RepoSheet {
    verb: RepoPlanVerb;
    /** `CLEANUP 106`: the same number the button prints. */
    title: string;
    sections: RepoSheetSection[];
    not_touched: RepoSheetRefusal[];
    /** A list was cut at the payload's bound; `title`'s count is still whole. */
    truncated: boolean;
}

/**
 * What a first press shows: what goes, by section, in the order the walk does it (remove a
 * worktree then delete its branch · delete a branch · prune records), then NOT TOUCHED grouped by
 * reason. A section with nothing in it is left out.
 */
export function repo_plan_sheet(plan: RepoPlan): RepoSheet {
    const remove = [
        ...plan.remove_worktrees,
        ...plan.remove_outside.map((entry) => `${entry.branch} · ${entry.path_label}`),
    ];
    const sections: RepoSheetSection[] = [
        { key: 'remove', title: 'REMOVE WORKTREE, THEN DELETE ITS BRANCH', count: remove.length, lines: remove },
        {
            key: 'delete',
            // An absorbed delete is forced; the plugin pins the tip first, and RESTORE reads it back.
            title: plan.verb === 'absorbed' ? 'DELETE BRANCH · TIP ARCHIVED FIRST' : 'DELETE BRANCH',
            count: plan.delete_branches.length,
            lines: [...plan.delete_branches],
        },
        { key: 'prune', title: 'PRUNE RECORDS', count: plan.prune.length, lines: [...plan.prune] },
    ];
    return {
        verb: plan.verb,
        title: `${VERB_NAME[plan.verb]} ${plan.total}`,
        sections: sections.filter((section) => section.count > 0),
        not_touched: plan.refused.map((group) => ({
            reason: group.reason,
            count: group.count,
            sample: [...group.sample],
            more: Math.max(0, group.count - group.sample.length),
        })),
        truncated: plan.truncated,
    };
}

/** The sheet to draw, or null. A walk in flight shows its progress line instead. */
export function repo_sheet_of(view: RepoPayload | null): RepoSheet | null {
    if (view?.plan == null || repo_walking(view) !== null) return null;
    return repo_plan_sheet(view.plan);
}

// ── the walk ────────────────────────────────────────────────────────────────

/** The walk in flight, from the payload's own `running` flags, or null. */
export function repo_walking(view: RepoPayload | null): RepoWalkVerb | null {
    const verb = view?.verbs.find((entry) => entry.id !== 'fetch' && entry.running);
    return verb ? (verb.id as RepoWalkVerb) : null;
}

export interface RepoProgressLine {
    /** `CLEANUP`, `DELETE ABSORBED`, `PRUNE`. */
    verb: string;
    /** `41 / 212`. */
    text: string;
    /** 0..1 for the meter. */
    ratio: number;
    running: boolean;
    /** After the walk: one `label: error` line per failure. Empty while it runs. */
    failures: string[];
}

/** The walk's line: `41 / 212` with a meter while it runs, its failures after it. */
export function repo_progress(view: RepoPayload | null): RepoProgressLine | null {
    const progress = view?.progress ?? null;
    if (progress === null) return null;
    const running = repo_walking(view) === progress.verb;
    return {
        verb: VERB_NAME[progress.verb],
        text: `${progress.done} / ${progress.total}`,
        ratio: progress.total > 0 ? Math.min(1, progress.done / progress.total) : 1,
        running,
        failures: running ? [] : progress.failures.map((failure) => `${failure.label}: ${failure.error}`),
    };
}

// ── the undo and the repositories ──────────────────────────────────────────

export interface RepoRestoreItem {
    branch: string;
    /** `a1b2c3d4 · the tip's subject · 3d`. */
    detail: string;
    press: 'send' | 'none';
    title: string;
}

/** The ARCHIVED fold: each pinned tip a forced delete left, each with a one-press RESTORE. */
export function repo_restores(view: RepoPayload | null, usable: boolean): RepoRestoreItem[] {
    if (view === null) return [];
    const walking = repo_walking(view);
    const off = !usable ? REPO_NOT_ANSWERING : walking !== null ? `${VERB_NAME[walking]} is running` : null;
    return view.archived.map((tip) => ({
        branch: tip.branch,
        detail: [tip.sha.slice(0, 8), tip.subject, tip.age_days === null ? null : `${tip.age_days}d`]
            .filter((part): part is string => part !== null && part !== '')
            .join(' · '),
        press: off === null ? 'send' : 'none',
        title: off ?? `Recreates ${tip.branch} at its archived tip`,
    }));
}

export interface RepoChip {
    key: string;
    label: string;
    current: boolean;
    press: 'send' | 'none';
}

/** One chip per repository, drawn only when there is more than one to pick from. */
export function repo_chips(view: RepoPayload | null, usable: boolean): RepoChip[] {
    if (view === null || view.repos.length <= 1) return [];
    const live = usable && repo_walking(view) === null;
    return view.repos.map((entry) => {
        const current = entry.key === view.repo;
        return { key: entry.key, label: entry.label, current, press: live && !current ? 'send' : 'none' };
    });
}

/** The `repo` action's value for `request`: the one shape the owner's `parse_repo_request` takes. */
export function repo_value(request: RepoRequest): string {
    return JSON.stringify(request);
}
