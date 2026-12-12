// The rack API of `tldrack run`, version 1: the one documented surface. EXPERIMENTAL and off unless the
// operator switched it on.
//
// A script is a BODY (`return` its result; `rack`, `args` and `scratch_dir` are in scope; no static
// `import`, use `await import()`) or an ES MODULE (`export default` a value, or a function that gets
// `{ rack, args, scratch_dir }`). Only the result enters your context: return what you need, trimmed.
// Every call is one request to the bridge, as your own pane. A refusal throws a RackError; a bridge
// that predates a call throws code 'route_missing'. Waits are clamped to the run's time left.

declare const rack: Rack;
/** The words after the script on the command line: `tldrack run FILE a b` → ['a', 'b']. */
declare const args: readonly string[];
/** This run's private directory; files written here stay on this machine. */
declare const scratch_dir: string;

type RackJson = null | boolean | number | string | RackJson[] | { [key: string]: RackJson };
type WaitState = 'busy' | 'background' | 'attention' | 'free' | 'unknown';
type MemoryScope = 'rack' | 'run' | 'session';

interface Rack {
    me(): Promise<RackRow | null>; // this session's row
    sessions(): Promise<RackRow[]>; // every row, trimmed
    status(name: string): Promise<RackStatus>;
    wait(name: string, states: WaitState[], options?: { timeout_ms?: number }): Promise<WaitResult>; // refused for a LEAD
    wait_any(names: string[], states: WaitState[], options?: { timeout_ms?: number }): Promise<WaitAnyResult>; // refused for a LEAD
    capture(name: string, lines?: number): Promise<{ session: string; lines: string[]; live: boolean }>; // visible rows only

    memory: {
        get(key: string, options?: { scope?: MemoryScope }): Promise<MemoryRecord | null>;
        set(key: string, value: RackJson, options: { scope?: MemoryScope; if_rev: number }): Promise<MemoryRecord>; // if_rev 0 creates
        delete(key: string, options: { scope?: MemoryScope; if_rev: number }): Promise<{ key: string; removed_rev: number }>;
        list(options?: { scope?: MemoryScope; prefix?: string; limit?: number; before?: number }): Promise<{ records: MemoryRecord[]; next_before: number | null }>;
    }; // scope defaults to 'rack'; a stale if_rev throws code 'stale_rev' with `current`; switched off: code 'off'

    plan: {
        // A session's own checklist (`tldrack plan sync FILE.md` makes it): yours, or the nearest above you, or `of`'s.
        step(item: string, state?: ChecklistState, options?: { of?: string }): Promise<RackChecklist>; // id or number; default 'done'
        get(session?: string): Promise<RackChecklist | null>;
    };

    lead: {
        // Only for the session that leads a run (else code 'not_lead'). Its key stays in `tldrack run`, never here.
        state(): Promise<RackJson>; // every run; reads, consumes nothing
        workers(): Promise<RackWorker[]>; // your run's steps joined with their rows
        call(verb: LeadVerb, payload?: { [key: string]: RackJson }): Promise<RackJson>;
    };

    mission: {
        status(mission?: string): Promise<RackJson>; // yours by default
        note(text: string): Promise<void>;
    };

    plugin(name: string): { get(subpath: string, query?: { [key: string]: string }): Promise<RackJson> };
    readonly scratch_dir: string;
}

/** Reads and tells only: `status` (it marks news read), `wait`, spawn, merge, close, escalate, end, hold stay in `tldrack lead`. */
type LeadVerb = 'whoami' | 'receipt' | 'question' | 'peek' | 'tell';
type ChecklistState = 'todo' | 'working' | 'done';

interface RackProgress { done: number; total: number; current: string | null; title?: string }
interface RackRow {
    name: string;
    state: string;
    live: boolean;
    age_seconds: number | null;
    profile: string | null;
    model: string | null;
    context_left: number | null;
    branch: string | null;
    lineage: string | null;
    parent: string | null; // the lineage of the session that started it
    plan: RackProgress | null; // a LEAD's run, or the session's own checklist
    tasks: RackProgress | null;
    stuck: boolean;
    worker: { run: string; step: string } | null;
    lead: { run: string } | null;
}
interface RackStatus { session: string; state: string; age_seconds: number | null; message: string | null }
interface WaitResult { session: string | null; state: string | null; matched: boolean; replaced: boolean; timed_out: boolean; waited_ms: number }
interface WaitAnyResult extends WaitResult { sessions: { session: string; state: string; outcome: string }[] }
interface MemoryRecord { scope: MemoryScope; key: string; value: RackJson; rev: number; author: { lineage: string; name: string }; updated_at: number }
interface RackChecklist { owner: string; session: string | null; title: string; items: { id: string; text: string; state: ChecklistState }[]; progress: RackProgress }
interface RackWorker {
    step_id: string;
    title: string;
    kind: string;
    state: string;
    session: string | null;
    branch: string | null;
    pr_url: string | null;
    ci: string | null;
    row: RackRow | null; // null while no live session holds the step
}

/** What every refused call throws. `code`: route_missing, refused, off, stale_rev, not_lead, no_key, lead_never_waits, no_time, unreachable, timeout, bad_reply, not_allowed, or the bridge's own. */
interface RackError extends Error {
    name: 'RackError';
    code: string;
    verb: string;
    status: number | null;
    current?: MemoryRecord | null; // stale_rev: the record as it stands
    feature?: string; // off: the switch, such as 'shared_memory'
}
