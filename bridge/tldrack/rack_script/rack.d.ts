// The rack API of `tldrack run`, version 1. EXPERIMENTAL and off unless the operator switched it on.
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

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
type State = 'busy' | 'background' | 'attention' | 'free' | 'unknown';
type Scope = 'rack' | 'run' | 'session';

interface Rack {
    me(): Promise<Row | null>; // this session's row
    sessions(): Promise<Row[]>; // every row, trimmed
    status(name: string): Promise<Status>;
    wait(name: string, states: State[], options?: { timeout_ms?: number }): Promise<Waited>; // refused for a LEAD
    wait_any(names: string[], states: State[], options?: { timeout_ms?: number }): Promise<WaitedAny>; // refused for a LEAD
    capture(name: string, lines?: number): Promise<{ session: string; lines: string[]; live: boolean }>; // visible rows only

    memory: {
        get(key: string, options?: { scope?: Scope }): Promise<MemoryRecord | null>;
        set(key: string, value: Json, options: { scope?: Scope; if_rev: number }): Promise<MemoryRecord>; // if_rev 0 creates
        delete(key: string, options: { scope?: Scope; if_rev: number }): Promise<{ key: string; removed_rev: number }>;
        list(options?: { scope?: Scope; prefix?: string; limit?: number; before?: number }): Promise<{ records: MemoryRecord[]; next_before: number | null }>;
    }; // scope defaults to 'rack'; a stale if_rev throws code 'stale_rev' with `current`

    plan: {
        set(items: (string | { text: string; state?: ItemState })[], options?: { title?: string }): Promise<Checklist>; // this session's checklist
        step(id: string, state?: ItemState, options?: { of?: string }): Promise<Checklist>; // default 'done'
        get(session?: string): Promise<Checklist | null>; // yours, or the nearest above you
        list(): Promise<Json>; // the rack's plans, as the PLANS page reads them
    };

    lead: {
        state(): Promise<Json>; // every run; reads, consumes nothing
        workers(): Promise<Worker[]>; // your run's steps joined with their rows
        call(verb: LeadVerb, payload?: { [key: string]: Json }): Promise<Json>;
    };

    mission: {
        status(mission?: string): Promise<Json>; // yours by default
        note(text: string): Promise<void>;
    };

    plugin(name: string): { get(subpath: string, query?: { [key: string]: string }): Promise<Json> };
    readonly scratch_dir: string;
}

/** Reads and tells only: `status` (it marks news read), `wait`, spawn, close, merge and the rest stay in `tldrack lead`. */
type LeadVerb = 'whoami' | 'receipt' | 'question' | 'peek' | 'tell' | 'brief' | 'ask' | 'progress';
type ItemState = 'todo' | 'working' | 'done';

interface Progress { done: number; total: number; current: string | null; title?: string }
interface Row {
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
    plan: Progress | null; // a LEAD's run, or the session's own checklist
    tasks: Progress | null;
    stuck: boolean;
    worker: { run: string; step: string } | null;
    lead: { run: string } | null;
}
interface Status { session: string; state: string; age_seconds: number | null; message: string | null }
interface Waited { session: string | null; state: string | null; matched: boolean; replaced: boolean; timed_out: boolean; waited_ms: number }
interface WaitedAny extends Waited { sessions: { session: string; state: string; outcome: string }[] }
interface MemoryRecord { scope: Scope; key: string; value: Json; rev: number; author: { lineage: string; name: string }; updated_at: number }
interface Checklist { owner: string; session: string | null; title: string; items: { id: string; text: string; state: ItemState }[]; progress: Progress }
interface Worker {
    step_id: string;
    title: string;
    kind: string;
    state: string;
    session: string | null;
    branch: string | null;
    pr_url: string | null;
    ci: string | null;
    row: Row | null; // null while no live session holds the step
}

/** What every refused call throws. `code`: route_missing, refused, off, stale_rev, no_key, lead_never_waits, no_time, unreachable, timeout, bad_reply, not_allowed. */
interface RackError extends Error {
    name: 'RackError';
    code: string;
    verb: string;
    status: number | null;
    current?: MemoryRecord | null;
}
