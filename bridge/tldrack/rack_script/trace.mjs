// The run trace: what a script's rack calls did, recorded where they are made and posted to the bridge as they
// happen. The bridge's half, its caps and the wire: owned by bridge/tldrack/rack_script/run_trace.py — see the note
// there.
//
// NAMES, SIZES AND TIMES; NEVER A VALUE. An event is the call's group and verb, its target (a session name, a memory
// scope and key, a mission id, a plugin and its path without the query, a step or tell id), when it started, how long
// it took, how many UTF-8 bytes it handed back to the script, and how it ended. No memory value, no captured line, no
// tell body, no argument value and no result goes in. A target is held to TOKEN and cut at TARGET_MAX; a word that is
// not name-shaped is recorded as nothing at all, so a script cannot smuggle a value into the trace as a "key".
//
// ONE EVENT PER API CALL. rack.mjs wraps every public method in `traced` once, and its internals call the unwrapped
// functions, so `lead.workers` (two requests) is one event and `me()` inside it is none.
//
// BOUNDED. The first TRACE_EVENTS_MAX finished calls are kept; past them a call is still counted (totals, by group,
// bytes, sessions and keys) and `dropped` says how many events were not kept.
//
// LIVE. A change is posted within FLUSH_MS, one post at a time, so a 90-second `wait_any` shows as the call the run is
// inside while it waits. At the end `close` posts once more (bounded by FINAL_FLUSH_MS): every call still in flight
// becomes a `cut` event, and `died_in` names the call the run died inside. While a call is in flight or an event is
// unsent, a SIGTERM (the CLI's deadline) runs that last post before the process dies of the same signal; with nothing
// to say the default action stands, so a script stuck in a loop still dies of SIGTERM at once. (One that blocks the
// event loop inside that window cannot run the post: it dies of SIGKILL after the CLI's grace, and the bridge takes
// the last call it heard of as where the run died.)
//
// OFF MEANS OFF. A context without a run id (an older CLI) traces nothing, and a bridge that answers runner_off or
// knows no such run stops the trace for good: nothing more is recorded or posted.

import { request as http_request } from "node:http";
import { performance } from "node:perf_hooks";

export const TRACE_EVENTS_MAX = 200;
export const TARGET_MAX = 128;
/** Session names recorded for one `wait_any`; the rest are counted in `more`. */
export const TARGET_NAMES_MAX = 8;
export const FLUSH_MS = 250;
export const FINAL_FLUSH_MS = 1000;
/** One post's events stop short of this many bytes of JSON (the bridge's body cap is above it). */
export const POST_MAX_BYTES = 48 * 1024;
const POST_TIMEOUT_MS = 2000;
/** Distinct names a run's totals remember; past it the counts stop growing rather than the memory. */
const DISTINCT_MAX = 100_000;
const MAX_REPLY = 64 * 1024;

export const TRACE_ROUTE = "/script-runs/trace";
const TOKEN = /^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$/;
const CODE = /^[a-z][a-z0-9_]{0,31}$/;
const SCOPES = new Set(["rack", "run", "session"]);
/** RackError codes that mean the call failed, not that the bridge said no. */
const FAILURES = new Set(["unreachable", "bad_reply", "route_missing"]);

/** A name as the trace keeps it, or null for anything that is not name-shaped (module header). */
export function token(value) {
  if (typeof value === "number" && Number.isInteger(value) && value >= 0) value = String(value);
  if (typeof value !== "string" || !TOKEN.test(value)) return null;
  return value.slice(0, TARGET_MAX);
}

/** The target fields that are set, or null when none is. */
export function target(fields) {
  const kept = {};
  for (const [key, value] of Object.entries(fields)) {
    if (value === null || value === undefined) continue;
    if (key === "sessions") {
      const names = (Array.isArray(value) ? value : []).map(token).filter((name) => name !== null);
      if (names.length) kept.sessions = names.slice(0, TARGET_NAMES_MAX);
      if (names.length > TARGET_NAMES_MAX) kept.more = names.length - TARGET_NAMES_MAX;
      continue;
    }
    if (key === "scope") {
      if (SCOPES.has(value)) kept.scope = value;
      continue;
    }
    const name = token(value);
    if (name !== null) kept[key] = name;
  }
  return Object.keys(kept).length ? kept : null;
}

function json_bytes(value) {
  if (value === undefined) return 0;
  try {
    const text = JSON.stringify(value);
    return text === undefined ? 0 : Buffer.byteLength(text, "utf8");
  } catch {
    return 0;
  }
}

/** How a call ended: `{outcome, code?, status?}` (run_trace.py `CALL_OUTCOMES`). */
export function ending(thrown) {
  if (thrown?.name !== "RackError") return { outcome: "error", code: "thrown" };
  const code = typeof thrown.code === "string" && CODE.test(thrown.code) ? thrown.code : "refused";
  const status = Number.isInteger(thrown.status) ? { status: thrown.status } : {};
  if (code === "timeout") return { outcome: "timeout", code, ...status };
  return { outcome: FAILURES.has(code) ? "error" : "refused", code, ...status };
}

/** One POST of trace state to the bridge, as this pane. Resolves `{status, code}`; never rejects. */
function post_trace(context, body) {
  const payload = Buffer.from(JSON.stringify(body));
  const headers = { "Content-Type": "application/json", "Content-Length": payload.length, Accept: "application/json" };
  if (context.pane) headers["X-VC-Pane"] = context.pane;
  return new Promise((resolve) => {
    const req = http_request(
      { host: "127.0.0.1", port: context.port, method: "POST", path: TRACE_ROUTE, headers, timeout: POST_TIMEOUT_MS },
      (res) => {
        const chunks = [];
        let size = 0;
        res.on("data", (chunk) => {
          size += chunk.length;
          if (size <= MAX_REPLY) chunks.push(chunk);
        });
        res.on("end", () => {
          let code = null;
          try {
            code = JSON.parse(Buffer.concat(chunks).toString("utf8"))?.code ?? null;
          } catch {
            code = null;
          }
          resolve({ status: res.statusCode ?? 0, code });
        });
        res.on("error", () => resolve({ status: 0, code: null }));
      },
    );
    req.on("timeout", () => req.destroy());
    req.on("error", () => resolve({ status: 0, code: null }));
    req.end(payload);
  });
}

/** A trace that records nothing: no run id, or a test with no bridge. */
export const NO_TRACE = Object.freeze({
  live: false,
  begin: () => null,
  finish: () => {},
  died_in: () => null,
  close: async () => {},
});

export function create_trace(context, { post = post_trace, clock = () => performance.now(), wall = Date.now } = {}) {
  if (!context || typeof context.run_id !== "string" || !context.run_id) return NO_TRACE;
  const t0 = clock();
  const t0_ms = wall();
  let seq = 0;
  let stopped = false;
  let kept = 0;
  let dropped = 0;
  const unsent = [];
  const in_flight = new Map();
  const by_group = {};
  const totals = { calls: 0, errors: 0, intermediate_bytes: 0 };
  const sessions = new Set();
  const keys_read = new Set();
  const keys_written = new Set();
  /** The call each thrown error came out of, so `died_in` can name it after the script rethrows it. */
  const thrown_in = new WeakMap();
  let timer = null;
  let posting = null;
  let dirty = false;

  const since = () => Math.max(0, Math.round(clock() - t0));
  const remember = (set, value) => {
    if (value !== null && set.size < DISTINCT_MAX) set.add(value);
  };
  const descriptor = (call) => ({ seq: call.seq, group: call.group, verb: call.verb, target: call.target, start_ms: call.start_ms });

  function current() {
    let latest = null;
    for (const call of in_flight.values()) if (latest === null || call.seq > latest.seq) latest = call;
    return latest === null ? null : descriptor(latest);
  }

  function state() {
    return {
      run: context.run_id,
      t0_ms,
      current: current(),
      in_flight: in_flight.size,
      dropped,
      totals: {
        ...totals,
        by_group: { ...by_group },
        sessions: sessions.size,
        keys_read: keys_read.size,
        keys_written: keys_written.size,
      },
    };
  }

  /** SIGTERM while there is something to say: say it, then die of the same signal (module header). */
  function on_sigterm() {
    void close({ died_in: current() }).finally(() => {
      process.removeListener("SIGTERM", on_sigterm);
      process.kill(process.pid, "SIGTERM");
    });
  }
  let guarding = false;
  function guard() {
    const wanted = !stopped && (in_flight.size > 0 || unsent.length > 0 || dirty);
    if (wanted && !guarding) process.on("SIGTERM", on_sigterm);
    if (!wanted && guarding) process.removeListener("SIGTERM", on_sigterm);
    guarding = wanted;
  }

  function stop() {
    stopped = true;
    unsent.length = 0;
    dirty = false;
    if (timer !== null) clearTimeout(timer);
    timer = null;
    guard();
  }

  /** Post what changed, in pieces under POST_MAX_BYTES; one post at a time. */
  async function flush(extra = {}) {
    while (posting !== null) await posting;
    if (stopped) return;
    let retry = false;
    const work = (async () => {
      do {
        dirty = false;
        const events = [];
        let size = 0;
        while (unsent.length && (events.length === 0 || size + json_bytes(unsent[0]) < POST_MAX_BYTES)) {
          size += json_bytes(unsent[0]);
          events.push(unsent.shift());
        }
        const done = unsent.length === 0;
        const answer = await post(context, { ...state(), events, ...(done ? extra : {}) });
        if (answer.status === 403 || answer.status === 404) {
          stop(); // the runner went off, or the bridge holds no such run: off means off
          return;
        }
        if (answer.status !== 200) {
          unsent.unshift(...events); // tried again; the bridge keeps an event once, by its seq
          retry = true;
          return;
        }
      } while (unsent.length);
    })();
    posting = work;
    try {
      await work;
    } finally {
      posting = null;
      if (retry && !stopped) schedule();
      guard();
    }
  }

  function schedule() {
    dirty = true;
    guard();
    if (timer !== null || stopped) return;
    timer = setTimeout(() => {
      timer = null;
      void flush();
    }, FLUSH_MS);
    timer.unref?.();
  }

  function begin(group, verb, fields) {
    if (stopped) return null;
    seq += 1;
    const call = { seq, group, verb, target: target(fields), start_ms: since(), started: clock() };
    in_flight.set(seq, call);
    totals.calls += 1;
    by_group[group] = (by_group[group] ?? 0) + 1;
    const named = Array.isArray(fields.sessions) ? fields.sessions : [];
    for (const name of [fields.session, fields.of, ...named]) remember(sessions, token(name));
    schedule();
    return call;
  }

  function keep(event) {
    if (kept < TRACE_EVENTS_MAX) {
      kept += 1;
      unsent.push(event);
    } else {
      dropped += 1;
    }
  }

  function finish(call, { value, thrown, failed = false }) {
    if (call === null || !in_flight.has(call.seq)) return;
    in_flight.delete(call.seq);
    const event = {
      seq: call.seq,
      group: call.group,
      verb: call.verb,
      target: call.target,
      start_ms: call.start_ms,
      ms: Math.max(0, Math.round(clock() - call.started)),
      bytes: failed ? json_bytes(thrown?.body ?? undefined) : json_bytes(value),
      ...(failed ? ending(thrown) : { outcome: "ok" }),
    };
    if (failed) {
      totals.errors += 1;
      if (thrown !== null && typeof thrown === "object" && !thrown_in.has(thrown)) thrown_in.set(thrown, descriptor(call));
    } else {
      const key = call.target?.key ? `${call.target.scope}:${call.target.key}` : null;
      if (call.group === "memory" && call.verb === "get") remember(keys_read, key);
      if (call.group === "memory" && call.verb === "list") {
        for (const record of value?.records ?? []) remember(keys_read, token(record?.key) && `${record.scope}:${token(record.key)}`);
      }
      if (call.group === "memory" && (call.verb === "set" || call.verb === "delete")) {
        remember(keys_written, key);
        const rev = call.verb === "set" ? value?.rev : value?.removed_rev;
        if (Number.isInteger(rev) && rev >= 0) event.rev = rev;
      }
    }
    totals.intermediate_bytes += event.bytes;
    keep(event);
    schedule();
  }

  /** The call `thrown` came out of, else the newest call still in flight, else null. */
  function died_in(thrown) {
    if (thrown !== null && typeof thrown === "object" && thrown_in.has(thrown)) return thrown_in.get(thrown);
    return current();
  }

  /** The last post (module header): calls in flight are cut, `died_in` names where the run ended. */
  async function close({ died_in: where = null } = {}) {
    if (stopped) return;
    if (timer !== null) clearTimeout(timer);
    timer = null;
    for (const call of [...in_flight.values()].sort((a, b) => a.seq - b.seq)) {
      in_flight.delete(call.seq);
      keep({ ...descriptor(call), ms: Math.max(0, Math.round(clock() - call.started)), bytes: 0, outcome: "cut" });
    }
    let timed_out;
    const limit = new Promise((resolve) => {
      timed_out = setTimeout(resolve, FINAL_FLUSH_MS);
      timed_out.unref?.();
    });
    await Promise.race([flush({ final: true, died_in: where }), limit]);
    clearTimeout(timed_out);
    stop();
  }

  return Object.freeze({ live: true, begin, finish, died_in, close });
}

/** `fn` as the API hands it to a script: one event per call (module header). `fields` names the target from the
 *  arguments and reads names only; `verb` is a word, or a function of the arguments for `lead.call`. */
export function traced(trace, group, verb, fields, fn) {
  const named = (args) => {
    try {
      return fields(...args) ?? {};
    } catch {
      return {};
    }
  };
  return async (...args) => {
    const call = trace.begin(group, typeof verb === "function" ? verb(...args) : verb, named(args));
    let value;
    try {
      value = await fn(...args);
    } catch (thrown) {
      trace.finish(call, { thrown, failed: true });
      throw thrown;
    }
    trace.finish(call, { value });
    return value;
  };
}
