/**
 * The REPO view's contract: what it draws, and the one request it may send back.
 *
 * ── The payload ────────────────────────────────────────────────────────────
 * `RepoPayload` is the whole of what the REPO view draws and nothing else: the
 * repository it shows, the triage counts, the islands, the four big verbs
 * (FETCH · CLEANUP · DELETE ABSORBED · PRUNE) with their counts and whether each
 * may run, the plan a first press published, the walk in progress (and, once it
 * ends, what it did by kind: `did`), the archived
 * tips an absorbed delete left, and the fetch meter.
 *
 * `build_repo_payload` is a PROJECTION of a `HarborView`. Every count and every
 * `ok` / `why` comes from `harbor-logic.ts` (`plan_cleanup`, `plan_absorbed`,
 * `cleanup_item_count`, `island_action_availability`); nothing here re-derives
 * a verdict. The only judgement it adds is the owner's own state, passed in as
 * `extra`: a walk is running, so every other write is off.
 *
 * ── The bounds ─────────────────────────────────────────────────────────────
 * The office receives this over a channel and validates it again
 * (`parse_repo_payload`), so every string and every array has a bound
 * (`REPO_LIMITS`), and `build_repo_payload` clips to the same bounds so what it
 * builds always parses. A list it had to cut says so: islands past the cap join
 * `overflow`, a plan list past its cap sets `plan.truncated`, and `plan.total`
 * is the planner's own item count whatever was listed.
 *
 * ── The slot ───────────────────────────────────────────────────────────────
 * `RepoSlot` is what a rack payload carries. ABSENT means the host cannot do it,
 * and the REPO button is then not drawn; `open: false` means it can and the view
 * is shut (`view` is null, nothing polls).
 *
 * ── The request ────────────────────────────────────────────────────────────
 * The office sends ONE action back, `repo`, whose value is JSON
 * `{verb, repo?, branch?, plan?}`. `parse_repo_request` is the gate at the
 * receiving end: a strict union per verb, so a field a verb does not take is a
 * malformed request, not an ignored one. `agent-rack/repo-owner.ts` is the only
 * thing that acts on one.
 *
 * Pure and alias-free: bare `node --test` loads it (`tests/unit/repo-payload.test.ts`).
 */
import { z } from 'zod';
import { HARBOR_FLAGS } from '../../config/harbor-flags.ts';
import { REPO_KEY } from '../../agent-rack/worktree-client.ts';
import { auto_headline, kept_name, landed_word } from './auto-cleanup.ts';
import { cleanup_item_count, island_action_availability, plan_absorbed, plan_cleanup } from './harbor-logic.ts';
import type { CleanupPlan, HarborActionId, HarborView, IslandView } from './harbor-types.ts';

/** Every bound the payload and the request hold to. `build_repo_payload` clips to these. */
export const REPO_LIMITS = {
    /** Islands drawn, main included: above `HARBOR_FLAGS.max_islands` + 1 so the flag is the cap that bites. */
    islands: 257,
    repos: 64,
    /** Per plan list (`remove_worktrees`, `delete_branches`, …). */
    plan_items: 1000,
    refused_groups: 32,
    /** Branch names shown under one refusal reason. */
    refused_sample: 5,
    failures: 1000,
    /** One kind's count in a finished walk's `did`: every plan list at its cap, and room over. */
    walk_count: 10_000,
    archived: 500,
    /** Trees the automatic cleanup kept, each with its reason; and its newest removals. */
    auto_kept: 500,
    auto_removed: 20,
    /** A branch name; git allows longer, nothing here draws longer. */
    name: 256,
    /** A sentence: a verdict, a reason, an error. */
    text: 1000,
    /** A request's JSON before it is parsed. */
    request: 2048,
} as const;

export const REPO_STATUSES = ['warming', 'ready', 'unreachable', 'error'] as const;
export const REPO_BANDS = ['main', 'in_use', 'clean', 'absorbed', 'needs_you'] as const;
export const REPO_VERB_IDS = ['fetch', 'cleanup', 'absorbed', 'prune'] as const;
/** The two verbs that walk a plan, and so take two presses: `plan`, then the verb. */
export const REPO_PLAN_VERBS = ['cleanup', 'absorbed'] as const;
/** Every verb that walks steps through `run_cleanup`; one at a time. */
export const REPO_WALK_VERBS = ['cleanup', 'absorbed', 'prune'] as const;

export type RepoVerbId = (typeof REPO_VERB_IDS)[number];
export type RepoPlanVerb = (typeof REPO_PLAN_VERBS)[number];
export type RepoWalkVerb = (typeof REPO_WALK_VERBS)[number];

// ── the payload ─────────────────────────────────────────────────────────────

const name = z.string().max(REPO_LIMITS.name);
const text = z.string().max(REPO_LIMITS.text);
const count = z.number().int().nonnegative();

const repo_island_schema = z
    .object({
        key: z.string().max(REPO_LIMITS.name + 16),
        branch: name,
        band: z.enum(REPO_BANDS),
        verdict: text,
        agents: count,
        pr_number: count.nullable(),
        pr_state: z.enum(['open', 'merged', 'closed']).nullable(),
        has_worktree: z.boolean(),
    })
    .strict();

const repo_verb_schema = z
    .object({
        id: z.enum(REPO_VERB_IDS),
        count,
        ok: z.boolean(),
        why: text.nullable(),
        running: z.boolean(),
    })
    .strict();

const repo_refusal_schema = z
    .object({
        reason: text,
        count,
        sample: z.array(name).max(REPO_LIMITS.refused_sample),
    })
    .strict();

const repo_plan_schema = z
    .object({
        verb: z.enum(REPO_PLAN_VERBS),
        /** `cleanup_item_count` of the whole plan: the number on the button and the confirm. */
        total: count,
        remove_worktrees: z.array(name).max(REPO_LIMITS.plan_items),
        /** Outside the managed root: the directory that goes is what the sheet lists. */
        remove_outside: z.array(z.object({ branch: name, path_label: text }).strict()).max(REPO_LIMITS.plan_items),
        delete_branches: z.array(name).max(REPO_LIMITS.plan_items),
        /** Path labels of the stale records the last step drops. */
        prune: z.array(text).max(REPO_LIMITS.plan_items),
        refused: z.array(repo_refusal_schema).max(REPO_LIMITS.refused_groups),
        /** A list above was cut at `REPO_LIMITS.plan_items`; `total` is still whole. */
        truncated: z.boolean(),
    })
    .strict();

/**
 * What a finished walk DID, by kind: the steps that came back ok, never what was planned. Set by
 * the owner when the walk ends, absent while it runs and from an older host (the bar then says
 * `N OF N STEPS`). A removed worktree counts once in `worktrees` and its branch once in
 * `branches`; `records` is what a prune dropped; `archived` the forced deletes, each tip pinned
 * first. Bounded by the walk itself: no more steps did something than were done.
 */
const repo_did_schema = z
    .object({
        worktrees: count.max(REPO_LIMITS.walk_count),
        branches: count.max(REPO_LIMITS.walk_count),
        records: count.max(REPO_LIMITS.walk_count),
        archived: count.max(REPO_LIMITS.walk_count),
    })
    .strict()
    .refine((did) => did.archived <= did.branches, { message: 'archived counts forced deletes, so never more than branches' });

const repo_progress_schema = z
    .object({
        verb: z.enum(REPO_WALK_VERBS),
        done: count,
        total: count,
        failures: z.array(z.object({ label: text, error: text }).strict()).max(REPO_LIMITS.failures),
        /** Additive: optional, so a host that predates it still parses. */
        did: repo_did_schema.optional(),
    })
    .strict()
    .refine((progress) => progress.did === undefined || progress.did.worktrees + progress.did.branches <= progress.done, {
        message: 'a walk did no more than it walked',
    });

const repo_archived_schema = z
    .object({
        branch: name,
        sha: z.string().max(64),
        subject: text,
        age_days: count.nullable(),
        /** Additive: the automatic cleanup pinned it. */
        auto: z.literal(true).optional(),
    })
    .strict();

/** What the automatic cleanup did and what it kept (`auto-cleanup.ts`). Absent: off, and it took nothing today. */
const repo_auto_schema = z
    .object({
        headline: name,
        /** Why the last pass ended early, or null. */
        stopped: text.nullable(),
        removed: z.array(z.object({ branch: name, how: name }).strict()).max(REPO_LIMITS.auto_removed),
        kept: z.array(z.object({ branch: name, reason: text }).strict()).max(REPO_LIMITS.auto_kept),
    })
    .strict();

export const repo_payload_schema = z
    .object({
        /** The repository shown; null = the plugin's default and it never named itself. */
        repo: z.string().regex(REPO_KEY).nullable(),
        repos: z.array(z.object({ key: z.string().regex(REPO_KEY), label: name }).strict()).max(REPO_LIMITS.repos),
        status: z.enum(REPO_STATUSES),
        error: text.nullable(),
        base: name,
        base_behind_remote: count.nullable(),
        counts: z
            .object({
                clean: count,
                absorbed: count,
                needs_you: count,
                in_use: count,
                prunable: count,
                archived: count,
            })
            .strict(),
        islands: z.array(repo_island_schema).max(REPO_LIMITS.islands),
        /** Islands that exist and are not in `islands`. */
        overflow: count,
        verbs: z.array(repo_verb_schema).max(REPO_VERB_IDS.length),
        plan: repo_plan_schema.nullable(),
        progress: repo_progress_schema.nullable(),
        archived: z.array(repo_archived_schema).max(REPO_LIMITS.archived),
        /** Additive: optional, so a host that predates it still parses. */
        auto_cleanup: repo_auto_schema.optional(),
        fetch: z
            .object({
                running: z.boolean(),
                /** The step's label (`FETCH`, `PRS`) while running. */
                step: name.nullable(),
                /** Unix seconds of the last fetch. */
                at: z.number().nonnegative().nullable(),
                error: text.nullable(),
            })
            .strict(),
        /** The last press that did not happen, in one line: a refusal or a failed POST. */
        notice: text.nullable(),
    })
    .strict();

export type RepoPayload = z.infer<typeof repo_payload_schema>;
export type RepoIsland = RepoPayload['islands'][number];
export type RepoVerb = RepoPayload['verbs'][number];
export type RepoPlan = NonNullable<RepoPayload['plan']>;
export type RepoProgress = NonNullable<RepoPayload['progress']>;
export type RepoWalkDid = NonNullable<RepoProgress['did']>;

/** What a rack payload carries. Absent = the host cannot do it: no REPO button. */
export interface RepoSlot {
    open: boolean;
    view: RepoPayload | null;
}

/** The payload, or null when it is not one. Every bound above is enforced. */
export function parse_repo_payload(raw: unknown): RepoPayload | null {
    const parsed = repo_payload_schema.safeParse(raw);
    return parsed.success ? parsed.data : null;
}

/** A slot as a channel delivers it, or null. A slot whose view does not parse is refused whole. */
export function parse_repo_slot(raw: unknown): RepoSlot | null {
    if (!raw || typeof raw !== 'object') return null;
    const candidate = raw as { open?: unknown; view?: unknown };
    if (typeof candidate.open !== 'boolean') return null;
    if (candidate.view === null || candidate.view === undefined) return { open: candidate.open, view: null };
    const view = parse_repo_payload(candidate.view);
    return view === null ? null : { open: candidate.open, view };
}

// ── the request ─────────────────────────────────────────────────────────────

const repo_key = z.string().regex(REPO_KEY);

const repo_request_schema = z.discriminatedUnion('verb', [
    z.object({ verb: z.literal('open'), repo: repo_key.optional() }).strict(),
    z.object({ verb: z.literal('close') }).strict(),
    z.object({ verb: z.literal('repo'), repo: repo_key }).strict(),
    z.object({ verb: z.literal('fetch') }).strict(),
    /** `plan: null` takes the published plan down (the sheet's CANCEL). */
    z.object({ verb: z.literal('plan'), plan: z.enum(REPO_PLAN_VERBS).nullable() }).strict(),
    z.object({ verb: z.literal('cleanup') }).strict(),
    z.object({ verb: z.literal('absorbed') }).strict(),
    z.object({ verb: z.literal('prune') }).strict(),
    z
        .object({
            verb: z.literal('restore'),
            // A name that starts with `-` is an option to git, never a branch.
            branch: z
                .string()
                .min(1)
                .max(REPO_LIMITS.name)
                .refine((value) => !value.startsWith('-')),
        })
        .strict(),
]);

export type RepoRequest = z.infer<typeof repo_request_schema>;
export type RepoRequestVerb = RepoRequest['verb'];

/** The `repo` action's value (JSON text, or the object it parses to), or null when malformed. */
export function parse_repo_request(value: unknown): RepoRequest | null {
    let raw: unknown = value;
    if (typeof value === 'string') {
        if (value === '' || value.length > REPO_LIMITS.request) return null;
        try {
            raw = JSON.parse(value);
        } catch {
            return null;
        }
    }
    const parsed = repo_request_schema.safeParse(raw);
    return parsed.success ? parsed.data : null;
}

// ── the projection ──────────────────────────────────────────────────────────

/** The owner's own state, which no `HarborView` holds. */
export interface RepoPayloadExtra {
    repo: string | null;
    repos: readonly { key: string; label: string }[];
    /** The plan a first press published, or null. Built from `view` here, never stored. */
    plan_verb: RepoPlanVerb | null;
    progress: RepoProgress | null;
    /** A walk is in flight: every write verb is off while it runs. */
    walking: RepoWalkVerb | null;
    /** A FETCH POST is in flight (the plugin's own `running` lands a poll later). */
    fetch_posting: boolean;
    notice: string | null;
    /** Seconds, for the availability gates that read a clock. */
    now_s: number;
}

const clip = (value: string, max: number): string => (value.length > max ? `${value.slice(0, max - 1)}…` : value);
const clip_null = (value: string | null, max: number): string | null => (value === null ? null : clip(value, max));

/** The planner's verb id for each REPO verb: DELETE ABSORBED is `delete_absorbed` there. */
const AVAILABILITY_ID: Readonly<Record<RepoVerbId, HarborActionId>> = {
    fetch: 'fetch',
    cleanup: 'cleanup',
    absorbed: 'delete_absorbed',
    prune: 'prune',
};

const VERB_LABEL: Readonly<Record<RepoWalkVerb, string>> = {
    cleanup: 'CLEANUP',
    absorbed: 'DELETE ABSORBED',
    prune: 'PRUNE',
};

/** The plan each walking verb walks: one owner for the pairing, read here and by the repo owner. */
export function plan_for_verb(view: HarborView, verb: RepoWalkVerb): CleanupPlan {
    if (verb === 'absorbed') return plan_absorbed(view);
    if (verb === 'cleanup') return plan_cleanup(view);
    // PRUNE is CLEANUP's last step alone: the planner's prune list, and nothing else.
    const cleanup = plan_cleanup(view);
    return {
        delete_branches: [],
        remove_worktrees: [],
        remove_outside: [],
        prune: cleanup.prune,
        refused: [],
        steps: cleanup.steps.filter((step) => step.kind === 'prune'),
    };
}

/** May `verb` run on `view` now, from the planner's gate, with the owner's walk on top. */
export function repo_verb_availability(
    view: HarborView,
    verb: RepoVerbId,
    walking: RepoWalkVerb | null,
    now_s: number
): { ok: boolean; why: string | null } {
    if (walking !== null) return { ok: false, why: `${VERB_LABEL[walking]} is running` };
    const answer = island_action_availability(view, null, AVAILABILITY_ID[verb], now_s);
    return { ok: answer.ok, why: answer.ok ? null : (answer.why ?? 'refused') };
}

function island_of(island: IslandView): RepoIsland {
    return {
        key: clip(island.key, REPO_LIMITS.name + 16),
        branch: clip(island.branch, REPO_LIMITS.name),
        band: island.disposition,
        verdict: clip(island.verdict, REPO_LIMITS.text),
        agents: island.agents.length,
        pr_number: island.pr?.number ?? null,
        pr_state: island.pr?.state ?? null,
        has_worktree: island.worktree !== null,
    };
}

function refusal_groups(plan: CleanupPlan): RepoPlan['refused'] {
    const groups = new Map<string, { count: number; sample: string[] }>();
    for (const refusal of plan.refused) {
        const group = groups.get(refusal.reason) ?? { count: 0, sample: [] };
        group.count++;
        if (group.sample.length < REPO_LIMITS.refused_sample) group.sample.push(clip(refusal.branch, REPO_LIMITS.name));
        groups.set(refusal.reason, group);
    }
    return [...groups.entries()]
        .sort((a, b) => b[1].count - a[1].count)
        .slice(0, REPO_LIMITS.refused_groups)
        .map(([reason, group]) => ({ reason: clip(reason, REPO_LIMITS.text), count: group.count, sample: group.sample }));
}

function plan_of(view: HarborView, verb: RepoPlanVerb): RepoPlan {
    const plan = plan_for_verb(view, verb);
    let truncated = false;
    const cap = <T>(list: readonly T[], each: (item: T) => T): T[] => {
        if (list.length > REPO_LIMITS.plan_items) truncated = true;
        return list.slice(0, REPO_LIMITS.plan_items).map(each);
    };
    const named = (branch: string): string => clip(branch, REPO_LIMITS.name);
    const remove_worktrees = cap(plan.remove_worktrees, named);
    const remove_outside = cap(plan.remove_outside, (entry) => ({
        branch: named(entry.branch),
        path_label: clip(entry.path_label, REPO_LIMITS.text),
    }));
    const delete_branches = cap(plan.delete_branches, named);
    const prune = cap(plan.prune, (path) => clip(path, REPO_LIMITS.text));
    return {
        verb,
        total: cleanup_item_count(plan),
        remove_worktrees,
        remove_outside,
        delete_branches,
        prune,
        refused: refusal_groups(plan),
        truncated,
    };
}

/** A walk's `did`, clipped to its bound so what is built always parses. */
function did_of(did: RepoWalkDid): RepoWalkDid {
    const at_cap = (value: number): number => Math.min(value, REPO_LIMITS.walk_count);
    return {
        worktrees: at_cap(did.worktrees),
        branches: at_cap(did.branches),
        records: at_cap(did.records),
        archived: at_cap(Math.min(did.archived, did.branches)),
    };
}

function auto_of(view: HarborView): RepoPayload['auto_cleanup'] {
    const auto = view.auto_cleanup;
    const headline = auto_headline(auto);
    if (!auto || headline === null) return undefined;
    const kept = (auto.last_pass?.kept ?? []).slice(0, REPO_LIMITS.auto_kept);
    return {
        headline: clip(headline, REPO_LIMITS.name),
        stopped: clip_null(auto.last_pass?.stopped ?? null, REPO_LIMITS.text),
        removed: auto.removed
            .slice(0, REPO_LIMITS.auto_removed)
            .map((row) => ({ branch: clip(row.branch, REPO_LIMITS.name), how: clip(landed_word(row), REPO_LIMITS.name) })),
        kept: kept.map((row) => ({ branch: clip(kept_name(row), REPO_LIMITS.name), reason: clip(row.reason, REPO_LIMITS.text) })),
    };
}

/** The REPO view's payload for `view`. Pure: the same view and extra, the same payload. */
export function build_repo_payload(view: HarborView, extra: RepoPayloadExtra): RepoPayload {
    const cap = Math.max(0, Math.min(HARBOR_FLAGS.max_islands, REPO_LIMITS.islands - 1));
    const shown = view.shown.slice(0, cap);
    const islands = [...(view.main ? [view.main] : []), ...shown].map(island_of);
    const overflow = view.overflow + (view.shown.length - shown.length);

    const verbs: RepoVerb[] = REPO_VERB_IDS.map((id) => {
        const { ok, why } = repo_verb_availability(view, id, extra.walking, extra.now_s);
        // CLEANUP counts PRUNE as one item, whatever it drops; PRUNE's own button counts the records.
        const verb_count = id === 'fetch' ? 0 : id === 'prune' ? view.counts.prunable : cleanup_item_count(plan_for_verb(view, id));
        const running = id === 'fetch' ? view.fetch.running || extra.fetch_posting : extra.walking === id;
        return { id, count: verb_count, ok, why: clip_null(why, REPO_LIMITS.text), running };
    });

    // The operator's own forced deletes first: hundreds of automatic pins must not push one past the cap.
    const archived = [...view.archived].sort((a, b) => Number(a.auto === true) - Number(b.auto === true));
    const auto = auto_of(view);
    const progress =
        extra.progress === null
            ? null
            : {
                  verb: extra.progress.verb,
                  done: extra.progress.done,
                  total: extra.progress.total,
                  failures: extra.progress.failures.slice(0, REPO_LIMITS.failures).map((failure) => ({
                      label: clip(failure.label, REPO_LIMITS.text),
                      error: clip(failure.error, REPO_LIMITS.text),
                  })),
                  ...(extra.progress.did === undefined ? {} : { did: did_of(extra.progress.did) }),
              };

    return {
        repo: extra.repo,
        repos: extra.repos.slice(0, REPO_LIMITS.repos).map((entry) => ({ key: entry.key, label: clip(entry.label, REPO_LIMITS.name) })),
        status: view.status,
        error: clip_null(view.error, REPO_LIMITS.text),
        base: clip(view.base, REPO_LIMITS.name),
        base_behind_remote: view.base_behind_remote,
        counts: {
            clean: view.counts.clean,
            absorbed: view.counts.absorbed,
            needs_you: view.counts.needs_you,
            in_use: view.counts.in_use,
            prunable: view.counts.prunable,
            archived: view.archived.length,
        },
        islands,
        overflow,
        verbs,
        plan: extra.plan_verb === null ? null : plan_of(view, extra.plan_verb),
        progress,
        archived: archived.slice(0, REPO_LIMITS.archived).map((tip) => ({
            branch: clip(tip.branch, REPO_LIMITS.name),
            sha: tip.sha.slice(0, 64),
            subject: clip(tip.subject, REPO_LIMITS.text),
            age_days: tip.age_days,
            ...(tip.auto === true ? { auto: true as const } : {}),
        })),
        ...(auto === undefined ? {} : { auto_cleanup: auto }),
        fetch: {
            running: view.fetch.running,
            step: clip_null(view.fetch.label, REPO_LIMITS.name),
            at: view.fetch.at,
            error: clip_null(view.fetch.error, REPO_LIMITS.text),
        },
        notice: clip_null(extra.notice, REPO_LIMITS.text),
    };
}
