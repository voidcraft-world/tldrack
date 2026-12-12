/**
 * The rack's RECENT RUNS readout: the newest few `tldrack run` scripts, as the bridge's ring holds them
 * (`GET /script-runs`; `bridge/tldrack/rack_script/script_runs.py`). Metadata only: who ran, which outcome, how
 * long, how many bytes came back. Never a value, a log line or a path: the bridge has none to give.
 *
 * MINIMAL ON PURPOSE. The script runner is an experiment; a run trace (each call's verb, target, time, bytes and
 * outcome) and then a SCRIPT RUNS timeline replace this readout in follow-on steps. Until then it is a head and a
 * handful of rows, with no state of its own to keep.
 *
 * THE SWITCH FIRST, THEN THE RING. The runner is experimental and off on every install until the operator switches
 * it on for their own rack (`bridge/tldrack/features.py`, key `script_runner`; `rack_script/trial.py` owns who may
 * then run). The page reads that switch from `GET /features` (`feature-switch.ts`), and asks `/script-runs` only
 * while it says on: with the runner off the page sends ZERO `/script-runs` requests and grows no section. On, it
 * reads the ring every SCRIPT_RUNS_POLL_MS. Hidden, it asks nothing. A ring read the bridge refuses (403, the switch
 * went off between two reads) or does not know (404, a bridge from before the route) is no section, and rereads
 * the switch at once. A read that fails keeps the last answer: a bridge that hiccups does not fold the section.
 *
 * `on()` is the page's one readable "the runner is on for this rack": the LAUNCH fork's RUNNER is drawn
 * from it (`RackPayload.script_runner`), and so will a later SCRIPT RUNS view be.
 *
 * OFF THE FIRST PAINT: loaded by dynamic `import()` from `rack-http-transport.ts`, and its component from
 * `AgentRackComponent.vue`, for the reason `shared-memory-client.ts` gives (OFF THE FIRST PAINT there).
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import { create_feature_switch } from './feature-switch.ts';
import { watch_page_return } from './page-return.ts';
import { create_plugin_poller, type PluginPoller } from './plugin-poller.ts';
import { poller_io, type BaseUrl, type FetchImpl, type PollerIoDeps } from './worktree-client.ts';

export const SCRIPT_RUNS_ROUTE = '/script-runs';
/** The switch's key in `GET /features`. */
export const SCRIPT_RUNNER_FEATURE = 'script_runner';
/** Rows drawn. The ring holds more; the readout is the newest. */
export const SCRIPT_RUNS_SHOWN = 5;
export const SCRIPT_RUNS_POLL_MS = 5_000;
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
}

export interface ScriptRunsOwner {
    /** The payload's `script_runs`: undefined while the runner is off or the bridge does not serve the ring. */
    view: () => ScriptRunsView | undefined;
    /** The runner is on for this rack: its switch says so (file header). */
    on: () => boolean;
    /** Ask now, whatever the interval says: the page came back. */
    tick: () => Promise<void>;
    dispose: () => void;
}

/** The switch and the ring together, started: the switch first, the ring only while it says on (file header). */
export function create_script_runs_owner(deps: ScriptRunsOwnerDeps): ScriptRunsOwner {
    const visible = deps.visible ?? (() => !document.hidden);
    const { do_fetch } = poller_io(deps);
    const on = (): boolean => runner_switch.state() === true;
    const runner_switch = create_feature_switch({
        ...deps,
        key: SCRIPT_RUNNER_FEATURE,
        wanted: visible,
        on_change: () => {
            // Switched on: read the ring now, not a poll later. Switched off: `view` is already undefined.
            if (on()) void poller.tick();
            deps.on_change();
        },
    });
    const poller: PluginPoller<ScriptRunsRead> = create_plugin_poller<ScriptRunsRead>({
        ...deps,
        fetch: async () => {
            const read = await fetch_script_runs(deps.base_url, do_fetch);
            // The bridge says off while the page thought on: the switch moved since its last read.
            if (read?.kind === 'off') void runner_switch.tick();
            return read ?? poller.state();
        },
        signature: (read) =>
            read?.kind === 'on'
                ? JSON.stringify(read.view.runs.map((run) => [run.id, run.outcome, run.seconds, run.result_bytes]))
                : 'off',
        wanted: () => visible() && on(),
        poll_interval_ms: SCRIPT_RUNS_POLL_MS,
    });
    async function tick(): Promise<void> {
        await runner_switch.tick();
        await poller.tick();
    }
    const stop_return = watch_page_return((how) => {
        if (how === 'visible') void tick();
    });
    runner_switch.start();
    poller.start();
    return {
        view: () => {
            const read = poller.state();
            return on() && read?.kind === 'on' ? read.view : undefined;
        },
        on,
        tick,
        dispose: () => {
            stop_return();
            runner_switch.stop();
            poller.stop();
        },
    };
}
