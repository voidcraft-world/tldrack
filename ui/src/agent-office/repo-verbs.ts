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
 * ── Every word explains itself ─────────────────────────────────────────────
 * Each number and word on the bar carries one sentence, and none of it costs standing room: a
 * hover `title` on the word, and the same sentence in the KEY fold (`repo_key`) for touch. One
 * owner per sentence: a band's is `harbor-legend.ts` `BAND_MEANING` (read, never copied here), a
 * button's is `VERB_MEANING` below, ARCHIVED's is `ARCHIVED_MEANING` below.
 *
 * ── A finished walk says DONE ──────────────────────────────────────────────
 * While a walk runs its line is `CLEANUP 12 / 44` over a meter. Once it ends the line is a
 * result, `CLEANUP DONE · 21 WORKTREES · 23 BRANCHES`, built from what the walk DID (the payload's
 * `progress.did`, the steps that came back ok), so a finished walk never reads as one still owed.
 * A host that sends no `did` gets `CLEANUP DONE · 44 OF 44 STEPS`. The bar drops the line on its
 * ✕ or the next press of any verb; nothing drops it on a clock.
 *
 * Pure: `RepoVerbBar.vue` holds the latch and draws; `tests/unit/repo-verbs.test.ts` holds this.
 */
import { BAND_LABEL, BAND_MEANING } from '../engine/terminal/harbor-legend.ts';
import type {
    RepoPayload,
    RepoPlan,
    RepoPlanVerb,
    RepoRequest,
    RepoVerb,
    RepoVerbId,
    RepoWalkDid,
    RepoWalkVerb,
} from '../engine/terminal/repo-payload.ts';
import { REPO_PLOT_ORDER, repo_island_tone } from '../engine/terminal/repo-scene-logic.ts';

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
    /**
     * The house control's left edge (`styles/fui-panel.css` `.fui-control`): a live verb wears the
     * hue of the band it acts on, an armed one the armed amber, a dead one none (the hairline).
     */
    edge: string | null;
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

/**
 * What each button does, in one sentence, and how many presses it takes: the live button's
 * `title` and the KEY fold's row print these, and nothing else words a verb.
 */
export const VERB_MEANING: Readonly<Record<RepoVerbId, { presses: 1 | 2; meaning: string }>> = {
    fetch: { presses: 1, meaning: 'Fetches the remote, then reads the PR states.' },
    cleanup: { presses: 2, meaning: 'Deletes every CLEAN branch, its worktree first, and drops stale records.' },
    absorbed: { presses: 2, meaning: 'Force-deletes every ABSORBED branch, each tip archived first for RESTORE.' },
    prune: { presses: 1, meaning: 'Drops records of worktrees whose directory is gone. Touches nothing else.' },
};

const PRESSES: Readonly<Record<1 | 2, string>> = {
    1: 'One press.',
    2: 'Two presses: the first shows the plan, the second runs it.',
};

/** A live button's title: what a press does, then how many it takes. */
const press_title = (id: RepoVerbId): string => `${VERB_MEANING[id].meaning} ${PRESSES[VERB_MEANING[id].presses]}`;

/**
 * What ARCHIVED counts, in one sentence: the fold's `title` and the KEY's row. True to the plugin
 * (`plugins/worktree/worktree/archive.py`): every forced `-D` pins the tip first, RESTORE drops the
 * pin it used, and this view offers no other way to remove one.
 */
export const ARCHIVED_MEANING =
    'Saved tips of branches that were force-deleted or cleaned up automatically, so each can be undone. RESTORE brings one back.';

export interface RepoArchivedHelpLine {
    /** `WHAT`, `WHERE`, `SEE IT`, `RESTORE`. */
    label: string;
    text: string;
    /** A ref pattern or a command, drawn as code after `text`. */
    code?: string;
    /** What follows the code in the same line. */
    after?: string;
}

/**
 * What the `?` on ARCHIVED's header opens: what a pin is, where it lives, how to see it by hand,
 * and what RESTORE does. Every fact is `plugins/worktree/worktree/archive.py`'s: a forced `-D`
 * pins first with `git update-ref` in the repository itself, the legacy namespace is read and
 * never written, nothing in the plugin pushes a pin, and RESTORE drops the pin it used. The
 * plugin's forget route has no caller in the rack, so nothing else removes one.
 */
export const ARCHIVED_HELP: readonly RepoArchivedHelpLine[] = [
    {
        label: 'WHAT',
        text: 'The last commit of a branch that a forced delete removed (DELETE ABSORBED, or -D on an island), or that the automatic cleanup took.',
    },
    {
        label: 'WHERE',
        text: "Inside this repository's own .git, as hidden refs under",
        code: 'refs/tldrack/archived/<branch>',
        after: "(older pins under refs/voidcraft/archived/). Local only: never pushed, and not in the rack's data.",
    },
    { label: 'SEE IT', text: 'By hand, in the repository:', code: 'git for-each-ref refs/tldrack/archived refs/voidcraft/archived' },
    {
        label: 'RESTORE',
        text:
            'Makes the branch again at that commit and drops its pin. Nothing else in the rack removes one, ' +
            'so the count includes old ones.',
    },
];

/** A live verb's edge: the band it empties, or the rack's accent for FETCH. */
const VERB_EDGE: Readonly<Record<RepoVerbId, string>> = {
    fetch: 'var(--fui-accent)',
    cleanup: repo_island_tone('clean'),
    absorbed: repo_island_tone('absorbed'),
    prune: 'var(--fui-text-dim)',
};
const ARMED_EDGE = 'var(--fui-warn)';

/** The planner always says why a counted verb is off; these stand in only if it ever does not. */
const NOTHING: Readonly<Record<RepoVerbId, string>> = {
    fetch: 'refused',
    cleanup: 'nothing to clean up',
    absorbed: 'nothing absorbed',
    prune: 'nothing to prune',
};

export const REPO_NOT_ANSWERING = 'the rack is not answering';
const REPO_WAITING = 'waiting for the repository';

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
            edge: null,
        });
        if (!usable) return dead(REPO_NOT_ANSWERING);
        if (view === null || verb === null) return dead(REPO_WAITING);
        if (!verb.ok) return dead(verb.why ?? NOTHING[id]);
        // The planner's gate already says `nothing to …` at zero; this is the belt.
        if (id !== 'fetch' && count === 0) return dead(verb.why ?? NOTHING[id]);
        if (running) return dead(`${VERB_NAME[id]} is running`);
        if (!is_plan_verb(id)) {
            return {
                id,
                label: `${VERB_NAME[id]}${counted}`,
                title: press_title(id),
                press: 'send',
                armed: false,
                running,
                count,
                edge: VERB_EDGE[id],
            };
        }
        const is_armed = armed === id;
        return {
            id,
            label: is_armed ? `${ARMED_NAME[id]}${counted}` : `${VERB_NAME[id]}${counted}`,
            title: is_armed ? `Runs the plan on the sheet: ${count} ${count === 1 ? 'item' : 'items'}` : press_title(id),
            press: 'arm',
            armed: is_armed,
            running,
            count,
            edge: is_armed ? ARMED_EDGE : VERB_EDGE[id],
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

type RepoBandId = keyof typeof BAND_LABEL;

export interface RepoReadoutPart {
    band: RepoBandId;
    text: string;
    /** The band's one sentence (`harbor-legend.ts` `BAND_MEANING`). */
    title: string;
}

/** `CLEAN 106 · ABSORBED 2 · NEED YOU 5 · IN USE 3`: a band at 0 is left out. */
export function repo_readout(view: RepoPayload | null): RepoReadoutPart[] {
    if (view === null) return [];
    return (['clean', 'absorbed', 'needs_you', 'in_use'] as const)
        .filter((band) => view.counts[band] > 0)
        .map((band) => ({ band, text: `${BAND_LABEL[band]} ${view.counts[band]}`, title: BAND_MEANING[band] }));
}

// ── the KEY ─────────────────────────────────────────────────────────────────

interface RepoKeyBand {
    band: RepoBandId;
    label: string;
    /** The plot's own hue (`repo-scene-logic.ts` `repo_island_tone`), for the swatch. */
    hue: string;
    count: number;
    meaning: string;
}

interface RepoKeyVerb {
    id: RepoVerbId;
    label: string;
    /** `1×` or `2×`. */
    presses: string;
    meaning: string;
}

export interface RepoKey {
    bands: RepoKeyBand[];
    verbs: RepoKeyVerb[];
    archived: { label: string; meaning: string };
}

/**
 * The KEY fold: every band with its live count (a band at 0 included: the key is the whole
 * vocabulary), every button with its presses, and ARCHIVED. The same sentences the titles carry.
 */
export function repo_key(view: RepoPayload | null): RepoKey {
    return {
        bands: REPO_PLOT_ORDER.map((band) => ({
            band,
            label: BAND_LABEL[band],
            hue: repo_island_tone(band),
            count: view?.counts[band] ?? 0,
            meaning: BAND_MEANING[band],
        })),
        verbs: (['fetch', 'cleanup', 'absorbed', 'prune'] as const).map((id) => ({
            id,
            label: VERB_NAME[id],
            presses: `${VERB_MEANING[id].presses}×`,
            meaning: VERB_MEANING[id].meaning,
        })),
        archived: { label: 'ARCHIVED', meaning: ARCHIVED_MEANING },
    };
}

// ── the plan sheet ──────────────────────────────────────────────────────────

interface RepoSheetSection {
    key: 'remove' | 'delete' | 'prune';
    title: string;
    count: number;
    lines: string[];
}

interface RepoSheetRefusal {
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
    const remove = [...plan.remove_worktrees, ...plan.remove_outside.map((entry) => `${entry.branch} · ${entry.path_label}`)];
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
function repo_walking(view: RepoPayload | null): RepoWalkVerb | null {
    const verb = view?.verbs.find((entry) => entry.id !== 'fetch' && entry.running);
    return verb ? (verb.id as RepoWalkVerb) : null;
}

export interface RepoProgressLine {
    /** `CLEANUP`, `DELETE ABSORBED`, `PRUNE`. */
    verb: string;
    /** Running: `41 / 212`. Ended: `DONE · 21 WORKTREES · 23 BRANCHES`. */
    text: string;
    /** Ended with failures: `2 FAILED`, drawn in the armed amber. Null otherwise. */
    failed: string | null;
    /** 0..1 for the meter. */
    ratio: number;
    running: boolean;
    /** After the walk: one `label: error` line per failure. Empty while it runs. */
    failures: string[];
}

/** One kind of a finished walk, singular at 1: `21 WORKTREES`, `1 BRANCH`. */
const DID_WORDS: readonly [keyof RepoWalkDid, string, string][] = [
    ['worktrees', 'WORKTREE', 'WORKTREES'],
    ['branches', 'BRANCH', 'BRANCHES'],
    ['records', 'RECORD', 'RECORDS'],
    ['archived', 'ARCHIVED', 'ARCHIVED'],
];

/** What a finished walk did: its kinds above 0, or the steps it walked when the host sent none. */
function did_text(progress: NonNullable<RepoPayload['progress']>): string {
    const did = progress.did;
    if (did === undefined) return `${progress.done} OF ${progress.total} STEPS`;
    const kinds = DID_WORDS.filter(([key]) => did[key] > 0).map(([key, one, many]) => `${did[key]} ${did[key] === 1 ? one : many}`);
    return kinds.length > 0 ? kinds.join(' · ') : 'NOTHING CHANGED';
}

/** The walk's line: `41 / 212` with a meter while it runs; `DONE · …` with its failures after it. */
export function repo_progress(view: RepoPayload | null): RepoProgressLine | null {
    const progress = view?.progress ?? null;
    if (progress === null) return null;
    const running = repo_walking(view) === progress.verb;
    const failed = progress.failures.length;
    return {
        verb: VERB_NAME[progress.verb],
        text: running ? `${progress.done} / ${progress.total}` : `DONE · ${did_text(progress)}`,
        failed: !running && failed > 0 ? `${failed} FAILED` : null,
        ratio: progress.total > 0 ? Math.min(1, progress.done / progress.total) : 1,
        running,
        failures: running ? [] : progress.failures.map((failure) => `${failure.label}: ${failure.error}`),
    };
}

/**
 * What identifies a finished walk's result line, for the bar's ✕: the same result keeps the
 * same key, and a running or absent walk has none (so the next result is never pre-dismissed).
 */
export function repo_result_key(view: RepoPayload | null): string | null {
    const progress = view?.progress ?? null;
    if (progress === null || repo_walking(view) === progress.verb) return null;
    return JSON.stringify(progress);
}

// ── the undo and the repositories ──────────────────────────────────────────

export interface RepoRestoreItem {
    branch: string;
    /** LAST COMMIT, one line: `a1b2c3d4 · the tip's subject`. The cell's `title` is the same text whole. */
    commit: string;
    /** AGE of that last commit (not of the pin): `3d`, or empty when unknown. */
    age: string;
    press: 'send' | 'none';
    title: string;
}

/** The ARCHIVED fold's summary: every pin in the repository, never only this press's. */
export function repo_archived_label(view: RepoPayload | null): string {
    const total = view?.counts.archived ?? 0;
    const auto = (view?.archived ?? []).filter((tip) => tip.auto === true).length;
    return auto === 0 ? `ARCHIVED ${total}` : `ARCHIVED ${total} · ${auto} AUTO`;
}

/** The ARCHIVED table's column heads, in order; the fourth cell is RESTORE's and has none. */
export const ARCHIVED_COLUMNS = [
    { key: 'branch', label: 'BRANCH', title: 'The branch that was removed' },
    { key: 'commit', label: 'LAST COMMIT', title: 'Its tip when it was deleted: short sha and subject' },
    { key: 'age', label: 'AGE', title: 'How old that commit is, not when it was pinned' },
] as const;

/**
 * The ARCHIVED table: each pinned tip, the forced deletes before the automatic cleanup's, newest commit first
 * (an unknown age last), each with a one-press RESTORE.
 */
export function repo_restores(view: RepoPayload | null, usable: boolean): RepoRestoreItem[] {
    if (view === null) return [];
    const walking = repo_walking(view);
    const off = !usable ? REPO_NOT_ANSWERING : walking !== null ? `${VERB_NAME[walking]} is running` : null;
    const age_rank = (age: number | null): number => (age === null ? Number.POSITIVE_INFINITY : age);
    return [...view.archived]
        .sort((a, b) => Number(a.auto === true) - Number(b.auto === true) || age_rank(a.age_days) - age_rank(b.age_days))
        .map((tip) => ({
            branch: tip.branch,
            commit: [tip.sha.slice(0, 8), tip.subject].filter((part) => part !== '').join(' · '),
            age: tip.age_days === null ? '' : `${tip.age_days}d`,
            press: off === null ? 'send' : 'none',
            title: off ?? `${tip.auto === true ? 'Cleaned up automatically. ' : ''}Recreates ${tip.branch} at its archived tip`,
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
