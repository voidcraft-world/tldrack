/**
 * The rack's RECENT RUNS readout: the newest few `tldrack run` scripts, as the bridge's ring holds them
 * (`GET /script-runs`; `bridge/tldrack/rack_script/script_runs.py`). Metadata only: who ran, which outcome, how
 * long, how many bytes came back. Never a value, a log line or a path: the bridge has none to give.
 *
 * MINIMAL ON PURPOSE. The script runner is an experiment; a run trace (each call's verb, target, time, bytes and
 * outcome) and then a SCRIPT RUNS timeline replace this readout in follow-on steps. Until then it is a head and a
 * handful of rows, with no state of its own to keep.
 *
 * ONE GATE: THE BRIDGE'S OWN ANSWER. The route refuses (403 `runner_off`) while the runner is off for this rack,
 * which is every install until the operator switches it on, and a bridge from before the route answers 404. Both
 * grow no section. While off the page asks once every SCRIPT_RUNS_OFF_POLL_MS (and when it is looked at again), so
 * a switch turned on shows here within that; while on, every SCRIPT_RUNS_POLL_MS. Hidden, it asks nothing. A read
 * that fails keeps the last answer: a bridge that hiccups does not fold the section.
 *
 * OFF THE FIRST PAINT: loaded by dynamic `import()` from `rack-http-transport.ts`, and its component from
 * `AgentRackComponent.vue`, for the reason `shared-memory-client.ts` gives (OFF THE FIRST PAINT there).
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import { watch_page_return } from './page-return.ts';
import { create_plugin_poller, type PluginPoller } from './plugin-poller.ts';
import { poller_io, type BaseUrl, type FetchImpl, type PollerIoDeps } from './worktree-client.ts';

export const SCRIPT_RUNS_ROUTE = '/script-runs';
/** Rows drawn. The ring holds more; the readout is the newest. */
export const SCRIPT_RUNS_SHOWN = 5;
export const SCRIPT_RUNS_POLL_MS = 5_000;
export const SCRIPT_RUNS_OFF_POLL_MS = 60_000;
const SCRIPT_RUNS_TIMEOUT_MS = 2500;
/** The bridge's outcome words (script_runs.py `OUTCOMES`, `LOST`), and the readout's own word for a run still going. */
export const RUN_OUTCOMES = ['ok', 'error', 'timeout', 'killed', 'lost'] as const;
export type RunOutcome = (typeof RUN_OUTCOMES)[number] | 'running';

export interface ScriptRunRow {
    id: string;
    session: string;
    outcome: RunOutcome;
    /** Epoch seconds. */
    started_at: number;
    /** Null while it runs, or for a run nobody ended. */
    seconds: number | null;
    result_bytes: number | null;
    timeout_s: number;
}

/** The payload's `script_runs`. Present only while the bridge serves the ring (`RackPayload.script_runs`). */
export interface ScriptRunsView {
    runs: ScriptRunRow[];
    /** How many of `runs` are still going. */
    running: number;
}

const is_count = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0;

/** One ring entry, or null for anything that is not one: a row this page cannot read is left out, never guessed. */
export function parse_script_run(raw: unknown): ScriptRunRow | null {
    if (typeof raw !== 'object' || raw === null) return null;
    const run = raw as Record<string, unknown>;
    if (typeof run.id !== 'string' || typeof run.session !== 'string' || !is_count(run.started_at) || !is_count(run.timeout_s)) {
        return null;
    }
    const outcome = run.outcome === null ? 'running' : RUN_OUTCOMES.find((word) => word === run.outcome);
    if (outcome === undefined) return null;
    return {
        id: run.id,
        session: run.session,
        outcome,
        started_at: run.started_at,
        seconds: is_count(run.seconds) ? run.seconds : null,
        result_bytes: is_count(run.result_bytes) ? run.result_bytes : null,
        timeout_s: run.timeout_s,
    };
}

export function parse_script_runs(body: unknown): ScriptRunsView | null {
    const listed = typeof body === 'object' && body !== null ? (body as { runs?: unknown }).runs : undefined;
    if (!Array.isArray(listed)) return null;
    const runs = listed
        .map(parse_script_run)
        .filter((run): run is ScriptRunRow => run !== null)
        .slice(0, SCRIPT_RUNS_SHOWN);
    return { runs, running: runs.filter((run) => run.outcome === 'running').length };
}

/** `on` with the ring, `off` (refused, or a bridge from before the route), or null: no answer, keep the last. */
export type ScriptRunsRead = { kind: 'on'; view: ScriptRunsView } | { kind: 'off' };

export async function fetch_script_runs(base_url: BaseUrl, fetch_impl: FetchImpl): Promise<ScriptRunsRead | null> {
    let response: Response;
    try {
        response = await fetch_impl(base_url(`${SCRIPT_RUNS_ROUTE}?limit=${SCRIPT_RUNS_SHOWN}`), {
            signal: AbortSignal.timeout(SCRIPT_RUNS_TIMEOUT_MS),
        });
    } catch {
        return null;
    }
    if (response.status === 403 || response.status === 404) return { kind: 'off' };
    if (!response.ok) return null;
    try {
        const view = parse_script_runs(await response.json());
        return view === null ? null : { kind: 'on', view };
    } catch {
        return null;
    }
}

export interface ScriptRunsOwnerDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** The page is on screen. Absent: the document says (`document.hidden`). */
    visible?: () => boolean;
    /** The clock the off-interval is read against; a test's own. */
    now?: () => number;
}

export interface ScriptRunsOwner {
    /** The payload's `script_runs`: undefined while the bridge does not serve the ring. */
    view: () => ScriptRunsView | undefined;
    /** Ask now, whatever the interval says: the page came back. */
    tick: () => Promise<void>;
    dispose: () => void;
}

export function create_script_runs_owner(deps: ScriptRunsOwnerDeps): ScriptRunsOwner {
    const visible = deps.visible ?? (() => !document.hidden);
    const now = deps.now ?? Date.now;
    const { do_fetch } = poller_io(deps);
    /** When an `off` was last asked, so the next ask waits SCRIPT_RUNS_OFF_POLL_MS (file header). */
    let off_asked_at: number | null = null;
    let force = false;
    const poller: PluginPoller<ScriptRunsRead> = create_plugin_poller<ScriptRunsRead>({
        ...deps,
        fetch: async () => {
            const read = await fetch_script_runs(deps.base_url, do_fetch);
            if (read?.kind === 'off') off_asked_at = now();
            if (read?.kind === 'on') off_asked_at = null;
            return read ?? poller.state();
        },
        signature: (read) =>
            read?.kind === 'on'
                ? JSON.stringify(read.view.runs.map((run) => [run.id, run.outcome, run.seconds, run.result_bytes]))
                : 'off',
        wanted: () => {
            if (!visible()) return false;
            if (force || off_asked_at === null) return true;
            return now() - off_asked_at >= SCRIPT_RUNS_OFF_POLL_MS;
        },
        poll_interval_ms: SCRIPT_RUNS_POLL_MS,
    });
    async function tick(): Promise<void> {
        force = true;
        try {
            await poller.tick();
        } finally {
            force = false;
        }
    }
    const stop_return = watch_page_return((how) => {
        if (how === 'visible') void tick();
    });
    poller.start();
    return {
        view: () => {
            const read = poller.state();
            return read?.kind === 'on' ? read.view : undefined;
        },
        tick,
        dispose: () => {
            stop_return();
            poller.stop();
        },
    };
}
