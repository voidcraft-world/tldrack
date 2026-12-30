/**
 * The PLANS page's own reading of what the bridge serves: which plans are still running, where each
 * lives, who is on it, and which sessions a request can be put to.
 *
 * It joins three polls (the plans' light list, `/lead/state`, `/snapshot`) and decides nothing about a plan
 * itself: a step's wave and status, and the card each plan draws, come from `agent-rack/plan-client.ts`
 * and through it from the bridge. What a plan is: owned by `bridge/tldrack/plan_doc.py` — see the note
 * there.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import type { LaunchDirectories } from '@tldrack/schemas/launch-directories.ts';
import {
    LEAD_REVIEWS_MAX,
    LEAD_REVIEW_WAIT_SECONDS,
    lead_review_choice_issue,
    lead_review_model_schema,
    type LeadReviewChoice,
    type LeadRun,
    type LeadState,
} from '@tldrack/schemas/lead.ts';
import { PLAN_ASK_ABOUT_MAX } from '@tldrack/schemas/plan.ts';
import { REVIEW_LIST_USD_MAX } from '@tldrack/schemas/review-summary.ts';
import { fork_offers } from '../agent-rack/launch-fork.ts';
import type { LeadLaunchRequest } from '../agent-rack/lead-client.ts';
import { plural, review_usd_max, usd } from '../agent-rack/review-basics.ts';
import { format_model_name, type ProfileInfo } from '../engine/terminal/terminal-status-logic.ts';
import {
    ended_reviews,
    plan_card,
    steps_done,
    type PlanAskRequest,
    type PlanCardModel,
    type SyncedPlan,
    type UnreadCardModel,
} from '../agent-rack/plan-client.ts';
import type { PlanListRow } from '../agent-rack/plan-reads.ts';
import type { PlanBody } from './plan-library.ts';

/** What the page needs of a live session row. */
export interface PlanSessionRow {
    session: string;
    state?: string;
    auto_name?: string;
    /** The Claude model id it last ran on, as the bridge read it. */
    model?: string | null;
    lineage?: { id: string } | null;
    lead?: { run: string | null } | null;
    worker?: { run: string; step: string } | null;
}

export interface PlanTile {
    /** Its row in the list. It has no step: only `card`, once its steps are open and here, does. */
    plan: PlanListRow;
    card: PlanCardModel | UnreadCardModel;
    /** Every step the plan owes is done, or the operator marked it complete. */
    finished: boolean;
    /** The file's name, and the two folders above it: enough to tell two plans apart at a glance. */
    file: string;
    folder: string;
    /** The directory it belongs to, whole: what the page groups by. */
    directory: string;
    /** How long since the last push, in words. */
    pushed: string;
    /** The sessions on it now: the run's lead and live workers, then whoever follows it on their own. */
    on_it: string[];
    /** The open COORDINATOR run following it, when there is one: START COORDINATOR then reads as running. */
    run: LeadRun | null;
    /** What is moving in it, in words: `2 doing · 3 ready`. Empty when nothing is. */
    moving: string;
}

/** Every step a plan owes is done, by its row. */
export const row_done = ({ progress }: Pick<PlanListRow, 'progress'>): boolean => steps_done({ view: { progress } });

/** `/work/app/docs/plans/load.html` → `load.html` in `docs/plans`. */
export function place_of(path: string): { file: string; folder: string } {
    const parts = path.split('/').filter(Boolean);
    return { file: parts.at(-1) ?? path, folder: parts.slice(-3, -1).join('/') };
}

/** The directory a plan belongs to, as the bridge says it; the file's own folder on a bridge that does not say. */
export function directory_of(plan: Pick<PlanListRow, 'path' | 'directory'>): string {
    return plan.directory ?? (plan.path.slice(0, plan.path.lastIndexOf('/')) || '/');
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
 * finished. `now` is epoch seconds. `opened`: the plans whose steps are open (`plan-library.ts`). One that did not load is
 * drawn by its row, and says so. `settled`: is it known who is on this plan? While it is not, the tile names nobody.
 */
export function plan_tiles(
    rows: readonly PlanListRow[] | null | undefined,
    lead: LeadState | null | undefined,
    sessions: readonly PlanSessionRow[],
    now: number,
    opened?: ReadonlyMap<string, PlanBody>,
    settled: (key: string) => boolean = () => true
): { running: PlanTile[]; finished: PlanTile[] } {
    const by_lineage = new Map(sessions.flatMap((row) => (row.lineage?.id ? [[row.lineage.id, row] as const] : [])));
    const live = new Set(sessions.map((row) => row.session));
    const tiles = (rows ?? []).flatMap((plan): PlanTile[] => {
        const run = lead?.runs.find((candidate) => candidate.state === 'open' && candidate.plan_key === plan.key) ?? null;
        const body = opened?.get(plan.key);
        const failed = body?.state === 'failed';
        const whole = failed ? null : (body?.plan ?? null);
        const card = plan_card({
            run,
            own_step: null,
            plan: whole,
            unread: { row: plan, failed },
            reviewed: ended_reviews(lead, plan.key),
        });
        if (!card || card.kind === 'run') return [];
        const led = run ? [run.lead_session, ...run.steps.filter((step) => step.worker_live).map((step) => step.worker_session)] : [];
        const following = plan.followers.flatMap((id) => {
            const follower = by_lineage.get(id);
            return follower ? [follower.session] : [];
        });
        const on_it = [...new Set([...led, ...following].filter((name): name is string => !!name && live.has(name)))];
        return [
            {
                plan,
                card,
                finished: (plan.completed_at ?? null) !== null || row_done(plan),
                ...place_of(plan.path),
                directory: directory_of(plan),
                pushed: ago(now - plan.synced_at),
                on_it: settled(plan.key) ? on_it : [],
                run,
                moving: (['doing', 'ready'] as const)
                    .flatMap((state) => (plan.progress[state] ? `${plan.progress[state]} ${state}` : []))
                    .join(' · '),
            },
        ];
    });
    return { running: tiles.filter((tile) => !tile.finished), finished: tiles.filter((tile) => tile.finished) };
}

/** One directory's plans: a section of the page. */
export interface PlanDirectory {
    path: string;
    /** Its name, with as many parents as it takes to tell it from the other directories listed. */
    label: string;
    running: PlanTile[];
    finished: PlanTile[];
}

/** `/a/web/app` and `/b/api/app` → `web/app` and `api/app`; a name nobody else has stays one word. */
function directory_labels(paths: readonly string[]): Map<string, string> {
    /** Its last word, its last two, and so on to the whole of it. */
    const tails = (path: string): string[] => {
        const parts = path.split('/').filter(Boolean);
        return parts.map((_, at) => parts.slice(-at - 1).join('/'));
    };
    // How many directories end so.
    const ending = new Map<string, number>();
    for (const tail of paths.flatMap(tails)) ending.set(tail, (ending.get(tail) ?? 0) + 1);
    return new Map(paths.map((path) => [path, tails(path).find((tail) => ending.get(tail) === 1) ?? path]));
}

function by_directory(tiles: readonly PlanTile[]): Map<string, PlanTile[]> {
    const groups = new Map<string, PlanTile[]>();
    for (const tile of tiles) {
        const group = groups.get(tile.directory);
        if (group) group.push(tile);
        else groups.set(tile.directory, [tile]);
    }
    return groups;
}

/**
 * The tiles by the directory they belong to, each group keeping its order. Directories with something running come
 * first, then by name: a push moves a plan to the front of its own group and never moves a group.
 */
export function plan_directories({ running, finished }: { running: PlanTile[]; finished: PlanTile[] }): PlanDirectory[] {
    const running_in = by_directory(running);
    const finished_in = by_directory(finished);
    const paths = [...new Set([...running_in.keys(), ...finished_in.keys()])];
    const labels = directory_labels(paths);
    return paths
        .map((path): PlanDirectory => ({
            path,
            label: labels.get(path) ?? path,
            running: running_in.get(path) ?? [],
            finished: finished_in.get(path) ?? [],
        }))
        .sort(
            (left, right) =>
                Number(right.running.length > 0) - Number(left.running.length > 0) ||
                left.label.localeCompare(right.label) ||
                left.path.localeCompare(right.path)
        );
}

export function matching_plans(tiles: PlanTile[], query: string): PlanTile[] {
    const term = query.trim().toLowerCase();
    if (!term) return tiles;
    return tiles.filter(({ plan, directory }) => [plan.title, plan.path, directory].some((text) => text.toLowerCase().includes(term)));
}

/** The directories holding a match, each with only its matches. The order and the labels stay the whole list's. */
export function matching_directories(directories: PlanDirectory[], query: string): PlanDirectory[] {
    return directories
        .map((group) => ({
            ...group,
            running: matching_plans(group.running, query),
            finished: matching_plans(group.finished, query),
        }))
        .filter((group) => group.running.length + group.finished.length > 0);
}

/**
 * Is COORDINATOR+RUNNER drawn beside START COORDINATOR? The LAUNCH fork's own rule, asked for AUTO: the bridge selects
 * an eligible account at launch. `lead` is the last `/lead/state` (null: this bridge
 * launches no COORDINATOR), `runner_on` the operator's switch. Owned by `agent-rack/launch-fork.ts` — see the note there.
 */
export function offers_lead_runner(lead: LeadState | null | undefined, runner_on: boolean): boolean {
    return fork_offers({ lead_available: !!lead, runner_on, eligible: true }).lead_runner;
}

/** What RUN AS reads of a launch profile. */
export type RunAsProfile = Pick<ProfileInfo, 'id' | 'label' | 'kind' | 'cli_found'> & { paused?: boolean };

/** One choice in START COORDINATOR's RUN AS row. */
export interface RunAs {
    id: string;
    label: string;
    /** What the coordinator's workers run on, in words. */
    workers: string;
    /** The pair this launch asks for; absent on AUTO and on a Codex account, whose model is its profile's own. */
    pair?: { model: string; worker_model: string | null };
    /** The Codex account to start on; absent = the bridge picks one. */
    profile?: string;
}

/** `opus` → `Opus 5.6`: a family with the newest version a live session reports, or its bare name when none runs it.
 *  The launch sends the family, and the CLI resolves it to its latest, so a version here is a reading, never a pin. */
export function family_label(family: string, sessions: readonly PlanSessionRow[]): string {
    const name = format_model_name(family) ?? family;
    const seen = sessions.flatMap((row) => format_model_name(row.model) ?? []).filter((label) => label.startsWith(`${name} `));
    return seen.sort((left, right) => left.localeCompare(right, 'en', { numeric: true })).at(-1) ?? name;
}

/**
 * What a plan's coordinator can run as: AUTO, the two strongest Claude families, strongest first, then each Codex
 * account that can launch now (its Claude workers take the standing worker model). A Claude coordinator's workers keep the
 * standing worker model unless it is stronger than the coordinator's, which the bridge refuses: then they run the
 * coordinator's own family, never a weaker one nobody asked for. Owned by `bridge/tldrack/lead/models.py` — see the note there.
 */
export function run_as_options(
    lead: LeadState | null | undefined,
    sessions: readonly PlanSessionRow[],
    profiles: readonly RunAsProfile[] = []
): RunAs[] {
    const auto: RunAs = { id: 'auto', label: 'Auto', workers: 'your default models' };
    const models = lead?.models;
    const codex = profiles
        .filter((profile) => profile.kind === 'codex' && profile.cli_found && !profile.paused)
        .map((profile): RunAs => ({
            id: `profile:${profile.id}`,
            label: profile.label,
            workers: models?.worker_model ? `Claude workers ${family_label(models.worker_model, sessions)}` : 'your default models',
            profile: profile.id,
        }));
    if (!models) return [auto, ...codex];
    const { families, worker_model: standing } = models;
    const family_of = (model: string): string | undefined => families.find((family) => model.split('-').includes(family));
    const strongest = families.slice(1).slice(-2).reverse();
    return [
        auto,
        ...strongest.map((family): RunAs => {
            const tier = families.indexOf(family);
            const standing_family = standing === null ? undefined : family_of(standing);
            const keeps = standing === null || (standing_family !== undefined && families.indexOf(standing_family) <= tier);
            const worker_model = keeps ? standing : family;
            const worker_family = worker_model === null ? undefined : family_of(worker_model);
            return {
                id: family,
                label: family_label(family, sessions),
                workers: worker_family ? `workers ${family_label(worker_family, sessions)}` : "workers on the account's model",
                pair: { model: family, worker_model },
            };
        }),
        ...codex,
    ];
}

// ── the reviews a run may use ────────────────────────────────────────────────
//
// REVIEWS ARE CHOSEN HERE, FOR ONE LAUNCH. Nothing is chosen when RUN AS opens, no earlier launch is remembered, and a plan
// that asks for a review in its text gets none: "manual only" is what a launch without a choice means. Every review is a
// call on the operator's own Claude login, so a launch with any is confirmed under the exact scope and the most it can use
// (`review_scope`), and any change of what it says takes the confirmation back (`PlansPage.vue`). What the choice may
// hold and the limits the operator approved: owned by `schemas/src/lead.ts` § REVIEWS A LEAD RUN MAY ASK FOR.

export interface ReviewableStep {
    id: string;
    title: string;
}

/** The steps a new run can still deliver. A gate is the operator's own decision: it delivers nothing to review. */
export function reviewable_steps({ plan }: Pick<SyncedPlan, 'plan'>): ReviewableStep[] {
    return plan.steps
        .filter((step) => step.state !== 'done' && step.state !== 'dropped' && step.gate !== 'operator')
        .map(({ id, title }) => ({ id, title }));
}

/** What the operator has ticked so far. */
export interface ReviewPicks {
    steps: readonly string[];
    final: boolean;
    /** Reviews beyond one per target, for a chosen step's next commits. */
    repeats: number;
}

export const NO_REVIEWS: ReviewPicks = Object.freeze({ steps: [], final: false, repeats: 0 });

/** One review per ticked step, and the final one. */
export function picked_targets({ steps, final }: ReviewPicks): number {
    return steps.length + (final ? 1 : 0);
}

/** How many more reviews the run's limit leaves for new commits. Only a step gets new commits. */
export function repeats_max(picks: ReviewPicks): number {
    return picks.steps.length === 0 ? 0 : Math.max(0, LEAD_REVIEWS_MAX - picked_targets(picks));
}

/** What the ticks ask for, against the plan as it is mirrored now; null for manual only. */
export function review_choice(picks: ReviewPicks, { synced_at, plan }: Pick<SyncedPlan, 'synced_at' | 'plan'>): LeadReviewChoice | null {
    if (picked_targets(picks) === 0) return null;
    const place = new Map(plan.steps.map((step, index) => [step.id, index]));
    return {
        plan_version: synced_at,
        steps: [...picks.steps].sort((a, b) => (place.get(a) ?? Infinity) - (place.get(b) ?? Infinity)),
        final: picks.final,
        model: lead_review_model_schema.options[0],
        calls_max: picked_targets(picks) + Math.min(picks.repeats, repeats_max(picks)),
        list_usd_max: REVIEW_LIST_USD_MAX,
        wait_seconds: LEAD_REVIEW_WAIT_SECONDS,
    };
}

/** Why a launch cannot be confirmed with this choice, or null. */
export function review_refusal(choice: LeadReviewChoice, plan: Pick<SyncedPlan, 'synced_at' | 'plan'>): string | null {
    const issue = lead_review_choice_issue(choice, plan);
    return issue === null ? null : `Not ready: ${issue}.`;
}

const minutes = (seconds: number): string => (seconds % 60 === 0 ? plural(seconds / 60, 'minute') : plural(seconds, 'second'));

export interface ReviewScope {
    /** The one line that says how many and how much. */
    most: string;
    /** Each review that may run. */
    targets: string[];
    /** What one review may use, whose usage it is, and what it cannot do. */
    terms: string[];
}

/** Exactly which reviews a launch allows and the most they can use, said before it is confirmed. */
export function review_scope(choice: LeadReviewChoice, { plan }: Pick<SyncedPlan, 'plan'>): ReviewScope {
    const { steps, final, model, calls_max, list_usd_max, wait_seconds } = choice;
    const title_of = new Map(plan.steps.map((step) => [step.id, step.title]));
    const repeats = calls_max - steps.length - (final ? 1 : 0);
    return {
        most: `At most ${plural(calls_max, 'review')} and ${usd(review_usd_max(choice))} at list price, on top of the run’s own usage.`,
        targets: [
            ...steps.map((id) => `Step ${id} · ${title_of.get(id) ?? 'not in the plan'}: once, when its work is delivered`),
            ...(repeats > 0 ? [`New commits on ${steps.length === 1 ? 'that step' : 'those steps'}: up to ${repeats} more`] : []),
            ...(final ? ['The whole run: once, before it ends'] : []),
        ],
        terms: [
            `Each review: model ${model}, a limit of ${usd(list_usd_max)} at list price, and the coordinator waits at most ${minutes(wait_seconds)} for it.`,
            'Reviews use your own Claude login and count against its plan. With no login added, none runs and nothing is used.',
            'A review past the plan’s limit is billed if extra usage is on in your Claude account: the rack refuses near the limit, and switching extra usage off there is the sure way.',
            'A review only advises: it never blocks, permits or undoes a merge or a close.',
        ],
    };
}

/** The reviews a launch asks for, bound to one reading of the plan. */
export interface AskedReviews {
    choice: LeadReviewChoice;
    scope: ReviewScope;
    /** Why it cannot be confirmed now, or null. */
    refusal: string | null;
    /** The plan's revision that all of this was read from. A confirmation holds for no other. */
    revision: string | null;
}

/**
 * What the ticks ask for, against the plan as it was last read; null for manual only. While the list says that the plan moved, the
 * steps here are the old ones: they stay on the page, and nothing can be confirmed until the new ones are read.
 */
export function asked_reviews(picks: ReviewPicks, body: PlanBody | undefined): AskedReviews | null {
    const choice = body?.plan ? review_choice(picks, body.plan) : null;
    if (!body?.plan || !choice) return null;
    const waits = {
        current: null,
        reading: 'Not ready: the plan has changed, and its steps are being read again.',
        failed: 'Not ready: the plan’s steps did not load. Trying again.',
    }[body.state];
    return { choice, scope: review_scope(choice, body.plan), refusal: waits ?? review_refusal(choice, body.plan), revision: body.revision };
}

/** `none, manual only`, or what is ticked: the picker's head. */
export function picks_text(picks: ReviewPicks): string {
    const parts = [picks.steps.length ? plural(picks.steps.length, 'step') : '', picks.final ? 'final review' : ''].filter(Boolean);
    return parts.length ? parts.join(' + ') : 'none, manual only';
}

/**
 * The body for START COORDINATOR, or with `runner_trial` its COORDINATOR+RUNNER: a coordinator that starts on the plan `key`
 * names, on AUTO unless RUN AS named an account. A key, never a path; the opt-in is sent only when asked, so a plain press is in the trial's other arm, and
 * a model pair only when RUN AS named one. Reviews go only when the operator confirmed them for this launch.
 */
export function lead_plan_request(
    key: string,
    runner_trial: boolean,
    choice?: Pick<RunAs, 'pair' | 'profile'>,
    reviews?: LeadReviewChoice | null
): LeadLaunchRequest {
    return {
        profile: choice?.profile ?? 'auto',
        plan: key,
        ...(runner_trial ? { runner_trial: true as const } : {}),
        ...choice?.pair,
        ...(reviews ? { reviews } : {}),
    };
}

export interface AskTarget {
    session: string;
    label: string;
    /** A lead does not write files, so NEW PLAN is not offered to it (`bridge/tldrack/plan_ask.py`). */
    lead: boolean;
}

/**
 * The picker's value for "start a session for it", the default. `+` is outside a tmux session name's charset
 * (`[A-Za-z0-9_-]`), so no live session can ever be mistaken for it.
 */
export const NEW_SESSION = '+new';

/** What the picker starts on: the last pick while it is still offered, else a new session. */
export function initial_target(remembered: string | null, targets: readonly AskTarget[]): string {
    return remembered && targets.some((item) => item.session === remembered) ? remembered : NEW_SESSION;
}

/**
 * The body for one press. A new session goes to `cwd` when the page could read the saved directories, else to
 * the bridge's own default (an empty `new_session`): the bridge refuses any directory that is not saved.
 */
export function ask_request(kind: 'new' | 'import', field: string, target: string, cwd: string | null): PlanAskRequest {
    const where = target === NEW_SESSION ? { new_session: cwd ? { cwd } : {} } : { session: target };
    return kind === 'new' ? { kind, about: field.trim(), ...where } : { kind, path: field.trim(), ...where };
}

/**
 * How much of NEW PLAN's room `text` has used, counted as the request carries it (`ask_request` trims the ends),
 * and how far past the limit it is. The field has no `maxlength`: that attribute cuts a paste short without a
 * word, so the page counts, says so, and sends nothing until it fits.
 */
export function about_room(text: string): { used: number; over: number } {
    const used = text.trim().length;
    return { used, over: Math.max(0, used - PLAN_ASK_ABOUT_MAX) };
}

/** The directory a new session starts in: the last one picked while it is still saved, else the saved default. */
export function initial_directory(state: LaunchDirectories | null, remembered: string | null): string | null {
    if (!state) return null;
    return remembered && state.directories.some((row) => row.path === remembered) ? remembered : state.default_path;
}

/** A saved directory's label, for the notice after a start; the path itself when it is not in the list. */
export function directory_label(state: LaunchDirectories | null, path: string): string {
    return state?.directories.find((row) => row.path === path)?.label ?? path;
}

/** The live sessions a request can be put to, by name. A worker is left out: it has one step to do. */
export function ask_targets(sessions: readonly PlanSessionRow[]): AskTarget[] {
    return sessions
        .filter((row) => !row.worker && row.state !== 'unknown')
        .map((row) => ({ session: row.session, label: session_label(row), lead: !!row.lead }))
        .sort((left, right) => left.label.localeCompare(right.label));
}
