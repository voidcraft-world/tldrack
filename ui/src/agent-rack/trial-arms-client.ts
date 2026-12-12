/**
 * The rack's TRIAL section: the script runner trial's two arms side by side, read from the session ledger
 * (`GET /ledger/trial-arms`). Every number, and what each one leaves out, is owned by
 * `bridge/tldrack/ledger/trial_arms.py` — see the note there. This file decides when to ask, and reads the answer
 * defensively: a figure this page cannot read is drawn as missing, never as zero.
 *
 * TWO GATES, BOTH BEFORE ANY REQUEST.
 *
 *   the switch  The trial exists only while the operator has the script runner on for this rack. The page's one
 *               reading of that is `script-runs-client.ts`'s `on()`, handed in as `runner_on`: off (or not read yet)
 *               grows no section and sends nothing, and a section that was open is folded and forgotten.
 *   the head    The section starts folded on every page load, and a folded section asks nothing. Opening it reads
 *               the comparison ONCE; so does choosing the other sample, and REFRESH. There is no poll: the answer
 *               changes only when the ledger's next ingest lands, and a read walks whole transcripts on the bridge.
 *
 * A LATE ANSWER IS DROPPED. Every open, close, sample change, refresh and dispose starts a new generation, and an
 * answer is kept only when it was asked in the generation still current: one that lands after the section folded,
 * after the runner went off or after the page went to another bridge changes nothing.
 *
 * An older bridge without the route answers 404 (`missing`); a bridge whose switch went off answers 403 and the
 * section goes away; a 503 (no ledger yet, or a comparison already being read) is said in one line, kept until the
 * operator presses REFRESH.
 *
 * OFF THE FIRST PAINT: loaded by dynamic `import()` from `rack-http-transport.ts`, and its component from
 * `AgentRackComponent.vue`, for the reason `shared-memory-client.ts` gives (OFF THE FIRST PAINT there).
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import { poller_io, type BaseUrl, type PollerIoDeps } from './worktree-client.ts';

export const TRIAL_ARMS_ROUTE = '/ledger/trial-arms';
/** The bridge's named samples (`trial_arms.py` `SAMPLES`); the first is its default. */
export const TRIAL_SAMPLES = ['phase2', 'all'] as const;
export type TrialSample = (typeof TRIAL_SAMPLES)[number];
/** The arms, in the order they are drawn. */
export const TRIAL_ARM_NAMES = ['on', 'off'] as const;
export type TrialArmName = (typeof TRIAL_ARM_NAMES)[number];
export const TRIAL_COHORTS = ['lead', 'worker', 'plain'] as const;
/** A read walks transcripts on the bridge: a longer budget than a status poll's. */
const TRIAL_TIMEOUT_MS = 30_000;
const ERROR_CHARS = 200;

/** One figure: a number, or null where the bridge had none (no conversation, no cost). Never a guessed zero. */
export type Figure = number | null;

export interface TrialArm {
    conversations: number;
    by_cohort: Record<(typeof TRIAL_COHORTS)[number], number>;
    outside_sample: number;
    transcripts_missing: number;
    ids_not_in_ledger: number;
    ids_outside_window: number;
    calls: number;
    matched: number;
    unmatched: number;
    coverage: Figure;
    observed_bytes: number;
    rack_bytes: { lower: number; estimate: number; upper: number };
    share: Figure;
    turns: number;
    cost: { costed: number; missing: number; partial: number; usd: number };
    runner: { conversations: number; calls: number };
    per_conversation: { rack_calls: Figure; rack_bytes: Figure; turns: Figure; usd: Figure };
}

export interface TrialReport {
    sample: TrialSample;
    sample_rule: string;
    /** Epoch seconds of the first arm logged, or null: none yet. */
    trial_start: Figure;
    logged_conversations: number;
    /** Null when the ledger holds no sessions at all. */
    window: { start: number; end: number; days: number } | null;
    arms: Record<TrialArmName, TrialArm> | null;
    pre_trial: number;
    unassigned: number;
    crossed: number;
    reconcile: { conversations: number; accounted: number; ok: boolean } | null;
    /** Epoch seconds of the ingest this was read from, or null. */
    indexed_at: Figure;
}

export type TrialStatus = 'idle' | 'loading' | 'ready' | 'missing' | 'failed';

/** The payload's `trial_arms`: present only while the runner is on (`RackPayload.trial_arms`). */
export interface TrialArmsView {
    open: boolean;
    sample: TrialSample;
    status: TrialStatus;
    /** The last report read in this opening; kept through a REFRESH that fails. */
    report: TrialReport | null;
    /** Why the last read failed, as the bridge said it. */
    error: string | null;
}

export type TrialAction = 'open' | 'close' | 'refresh' | TrialSample;

export function parse_trial_action(value: unknown): TrialAction | null {
    return value === 'open' || value === 'close' || value === 'refresh' || TRIAL_SAMPLES.includes(value as TrialSample)
        ? (value as TrialAction)
        : null;
}

// ── reading the answer ───────────────────────────────────────────────────────

type Raw = Record<string, unknown>;
const is_object = (value: unknown): value is Raw => typeof value === 'object' && value !== null && !Array.isArray(value);
const count = (value: unknown): number | null =>
    typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
/** A figure the bridge may leave null: a number at or above zero, else null. */
const figure = (value: unknown): Figure => count(value);

function counts<K extends string>(raw: unknown, keys: readonly K[]): Record<K, number> | null {
    if (!is_object(raw)) return null;
    const out = {} as Record<K, number>;
    for (const key of keys) {
        const value = count(raw[key]);
        if (value === null) return null;
        out[key] = value;
    }
    return out;
}

/** One arm, or null when a count the section draws is absent: the section then says it could not read the arm. */
export function parse_trial_arm(raw: unknown): TrialArm | null {
    if (!is_object(raw) || !is_object(raw.rack) || !is_object(raw.per_conversation)) return null;
    const top = counts(raw, [
        'conversations',
        'outside_sample',
        'transcripts_missing',
        'ids_not_in_ledger',
        'ids_outside_window',
        'turns',
    ] as const);
    const rack = counts(raw.rack, ['calls', 'matched', 'unmatched', 'observed_bytes'] as const);
    const by_cohort = counts(raw.by_cohort, TRIAL_COHORTS);
    const rack_bytes = counts(raw.rack.rack_bytes, ['lower', 'estimate', 'upper'] as const);
    const cost = counts(raw.cost, ['costed', 'missing', 'partial', 'usd'] as const);
    const runner = counts(raw.runner, ['conversations', 'calls'] as const);
    if (!top || !rack || !by_cohort || !rack_bytes || !cost || !runner) return null;
    const per = raw.per_conversation;
    return {
        ...top,
        by_cohort,
        calls: rack.calls,
        matched: rack.matched,
        unmatched: rack.unmatched,
        observed_bytes: rack.observed_bytes,
        coverage: figure(raw.rack.coverage),
        rack_bytes,
        share: is_object(raw.rack.share) ? figure(raw.rack.share.estimate) : null,
        cost,
        runner,
        per_conversation: {
            rack_calls: figure(per.rack_calls),
            rack_bytes: figure(per.rack_bytes),
            turns: figure(per.turns),
            usd: figure(per.usd),
        },
    };
}

export function parse_trial_report(body: unknown): TrialReport | null {
    if (!is_object(body)) return null;
    const sample = TRIAL_SAMPLES.find((name) => name === body.sample);
    const logged = count(body.logged_conversations);
    if (sample === undefined || logged === null) return null;
    const head = {
        sample,
        sample_rule: typeof body.sample_rule === 'string' ? body.sample_rule : '',
        trial_start: figure(body.trial_start),
        logged_conversations: logged,
        indexed_at: figure(body.indexed_at),
    };
    // No sessions in the ledger at all: the bridge says so with no window and no arms.
    if (body.window === null || body.window === undefined) {
        return { ...head, window: null, arms: null, pre_trial: 0, unassigned: 0, crossed: 0, reconcile: null };
    }
    const window = counts(body.window, ['start', 'end', 'days'] as const);
    const rest = counts(body, ['pre_trial', 'unassigned', 'crossed'] as const);
    const reconcile = counts(body.reconcile, ['conversations', 'accounted'] as const);
    if (!window || !rest || !reconcile || !is_object(body.arms) || !is_object(body.reconcile)) return null;
    const on = parse_trial_arm(body.arms.on);
    const off = parse_trial_arm(body.arms.off);
    if (!on || !off) return null;
    return {
        ...head,
        window,
        arms: { on, off },
        ...rest,
        reconcile: { ...reconcile, ok: body.reconcile.ok === true },
    };
}

/** `ok` with a report, `off` (403: the switch went off), `missing` (404: a bridge before the route), or a failure. */
export type TrialRead =
    | { kind: 'ok'; report: TrialReport }
    | { kind: 'off' }
    | { kind: 'missing' }
    | { kind: 'failed'; error: string };

function error_of(body: unknown, fallback: string): string {
    const said = is_object(body) && typeof body.error === 'string' ? body.error : fallback;
    return said.slice(0, ERROR_CHARS);
}

export async function fetch_trial_arms(
    base_url: BaseUrl,
    fetch_impl: NonNullable<PollerIoDeps['fetch_impl']>,
    sample: TrialSample,
): Promise<TrialRead> {
    let response: Response;
    try {
        response = await fetch_impl(base_url(`${TRIAL_ARMS_ROUTE}?sample=${sample}`), {
            signal: AbortSignal.timeout(TRIAL_TIMEOUT_MS),
        });
    } catch {
        return { kind: 'failed', error: 'the bridge did not answer' };
    }
    if (response.status === 403) return { kind: 'off' };
    if (response.status === 404) return { kind: 'missing' };
    let body: unknown = null;
    try {
        body = await response.json();
    } catch {
        body = null;
    }
    if (!response.ok) return { kind: 'failed', error: error_of(body, `the bridge answered ${response.status}`) };
    const report = parse_trial_report(body);
    return report === null ? { kind: 'failed', error: 'the answer was not a comparison this page can read' } : { kind: 'ok', report };
}

// ── the owner ────────────────────────────────────────────────────────────────

export interface TrialArmsOwnerDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** The runner is on for this rack: `script-runs-client.ts`'s `on()` (file header § the switch). */
    runner_on: () => boolean;
    /** Asked when a read says the switch went off, so the page rereads it now. */
    on_off?: () => void;
}

export interface TrialArmsOwner {
    /** Undefined while the runner is off: no section at all. */
    view: () => TrialArmsView | undefined;
    act: (value: unknown) => void;
    dispose: () => void;
}

const FOLDED: TrialArmsView = { open: false, sample: TRIAL_SAMPLES[0], status: 'idle', report: null, error: null };

export function create_trial_arms_owner(deps: TrialArmsOwnerDeps): TrialArmsOwner {
    const { do_fetch } = poller_io(deps);
    let state: TrialArmsView = { ...FOLDED };
    let generation = 0;
    let disposed = false;

    function set(next: TrialArmsView): void {
        state = next;
        deps.on_change();
    }

    function fold(): void {
        generation += 1;
        state = { ...FOLDED, sample: state.sample };
    }

    async function read(): Promise<void> {
        const asked = ++generation;
        set({ ...state, status: 'loading', error: null });
        const got = await fetch_trial_arms(deps.base_url, do_fetch, state.sample);
        if (disposed || asked !== generation || !state.open) return;
        if (got.kind === 'off') {
            fold();
            deps.on_off?.();
            deps.on_change();
            return;
        }
        if (got.kind === 'missing') set({ ...state, status: 'missing', report: null });
        else if (got.kind === 'failed') set({ ...state, status: 'failed', error: got.error });
        else set({ ...state, status: 'ready', report: got.report, error: null });
    }

    return {
        view: () => {
            if (deps.runner_on()) return state;
            // Off: the section goes, and an open one is forgotten, so switching back on starts folded.
            if (state.open) fold();
            return undefined;
        },
        act: (value) => {
            const action = parse_trial_action(value);
            if (action === null || disposed || !deps.runner_on()) return;
            if (action === 'close') {
                fold();
                deps.on_change();
                return;
            }
            if (action === 'open') {
                if (state.open) return;
                state = { ...state, open: true, report: null };
                void read();
                return;
            }
            if (!state.open) return;
            if (action === 'refresh') {
                void read();
                return;
            }
            if (action === state.sample) return;
            state = { ...state, sample: action, report: null };
            void read();
        },
        dispose: () => {
            disposed = true;
            generation += 1;
        },
    };
}
