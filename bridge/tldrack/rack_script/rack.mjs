// The `rack` a `tldrack run` script holds: the typed rack API, version 1. Its types, which `tldrack run
// --api` prints, are rack.d.ts; this file is what they promise.
//
// ONE DOOR. Every method builds a request and hands it to `call`, the only function here that reaches the
// bridge. `call` holds the request to ROUTES, a closed table of methods and paths, before anything leaves
// this process, so a script reaches exactly the documented surface and nothing an operator keeps for
// themselves (spawn, kill, shutdown, settings writes, inbox answers, a plugin POST).
//
// ONE TRACE. Every method the script holds is its inner function wrapped once in `traced` (`api` below), and
// the inner functions call each other unwrapped: one API call is one event in the run trace, its group, verb,
// target, time, bytes handed back and outcome, never a value. Owned by trace.mjs — see the note there.
//
// WHO ASKS. The request names this pane (`X-VC-Pane`), as every `tldrack` verb does, so the bridge resolves
// the caller itself. The context comes from cli.py (`rack_context`): the status port, the pane, the session,
// the role, the run's deadline, the script's words and, for a LEAD, the relay's socket.
//
// THE LEAD GROUP is the lead's alone: reads and tells (LEAD_VERBS), for the session that IS the lead, and it
// refuses every other caller before any request. Its key never enters this process: a keyed verb goes to
// the CLI's relay (lead_relay.py), which adds the key the `tldrack lead` CLI resolves and forwards that verb
// and no other. So no script, however it pries at this module or at Node's HTTP layer, can read the key.
//
// A LEAD NEVER WAITS IN A SCRIPT. A blocked lead reads as busy and its wake is typed only into a free row,
// so `wait` and `wait_any` refuse a LEAD at once, with no request. Every other wait is clamped to the
// time the run has left, less RESERVE_MS for the script to return; with no time left it refuses, also at once.
//
// AN OLDER BRIDGE. A bare 404 (the core's `unknown path`, no `ok`) is a bridge from before the route, and
// reads as code `route_missing` with a sentence that says so. A route that answers its own 404 (`ok: false`)
// is a refusal like any other.
//
// Errors are RackError: `code`, `verb`, `status`, and `body` (what the bridge said). Values are never copied
// anywhere but the script's own hands.

import { request as http_request } from "node:http";

import { NO_TRACE, traced } from "./trace.mjs";

export const API_VERSION = 1;
/** Kept back from every wait so the script still has time to return. */
export const RESERVE_MS = 2000;
/** A wait shorter than this is not worth a request: the run is out of time. */
export const MIN_WAIT_MS = 250;
/** A wait with no timeout of its own: the bridge's default. */
export const DEFAULT_WAIT_MS = 60_000;
/** Every other call: the bridge answers these in milliseconds; a tell reaches a pane's typist. */
export const CALL_TIMEOUT_MS = 15_000;
/** The largest answer read: a whole snapshot of a full rack fits many times over. */
export const MAX_REPLY_BYTES = 16 * 1024 * 1024;

/** Reads and tells only (rack.d.ts `LeadVerb`; lead_relay.py `RELAY_VERBS` is the same list). `status` marks news
 *  read, so a script that read it would hide it from the lead; spawn, merge, close, escalate, end and hold stay in
 *  `tldrack lead`. */
export const LEAD_VERBS = Object.freeze(["whoami", "receipt", "question", "peek", "tell"]);

const PLUGIN_NAME = /^[a-z0-9][a-z0-9-]{0,63}$/;
const PLUGIN_SUBPATH = /^[A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)*$/;

/** Every request a script can make. A path is exact, or a pattern for a plugin's GET. */
export const ROUTES = Object.freeze([
  ["GET", "/snapshot"],
  ["GET", "/status"],
  ["GET", "/capture"],
  ["GET", "/wait"],
  ["GET", "/wait-any"],
  ["GET", "/memory"],
  ["POST", "/memory"],
  ["POST", "/checklist/tick"],
  ["POST", "/checklist/mine"],
  ["GET", "/lead/state"],
  ...LEAD_VERBS.map((verb) => ["POST", `/lead/${verb}`]),
  ["GET", "/missions"],
  ["POST", "/missions"],
  ["GET", /^\/plugin\/[a-z0-9][a-z0-9-]{0,63}\/[A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)*$/],
]);

export class RackError extends Error {
  constructor(code, verb, message, { status = null, body = null } = {}) {
    super(message);
    this.name = "RackError";
    this.code = code;
    this.verb = verb;
    this.status = status;
    this.body = body;
    if (code === "stale_rev") this.current = body?.current ?? null;
    if (typeof body?.feature === "string") this.feature = body.feature;
  }
}

export function route_allowed(method, path) {
  return ROUTES.some(([m, p]) => m === method && (typeof p === "string" ? p === path : p.test(path)));
}

/** A row as a script needs it: names, states and counts, never the agent's own text (rack.d.ts `RackRow`). */
export function trim_row(row) {
  const progress = (value) =>
    value && typeof value === "object" && Number.isInteger(value.done) && Number.isInteger(value.total)
      ? { done: value.done, total: value.total, current: typeof value.current === "string" ? value.current : null, ...(typeof value.title === "string" ? { title: value.title } : {}) }
      : null;
  const worker = row.worker && typeof row.worker.run === "string" ? { run: row.worker.run, step: String(row.worker.step ?? "") } : null;
  const lead = row.lead && typeof row.lead.run === "string" ? { run: row.lead.run } : null;
  const number = (value) => (typeof value === "number" && Number.isFinite(value) ? value : null);
  const text = (value) => (typeof value === "string" ? value : null);
  return {
    name: String(row.session),
    state: String(row.state ?? "unknown"),
    live: row.live !== false,
    age_seconds: number(row.age_seconds),
    profile: text(row.profile),
    model: text(row.model),
    context_left: number(row.context_left),
    branch: text(row.work_tree?.branch),
    lineage: text(row.lineage?.id),
    parent: text(row.lineage?.parent_id),
    plan: progress(row.plan),
    tasks: progress(row.tasks),
    stuck: Boolean(row.stuck),
    worker,
    lead,
  };
}

function states_param(states, verb) {
  if (!Array.isArray(states) || states.length === 0) throw new RackError("not_allowed", verb, "name the states to wait for");
  return states.join(",");
}

/** One HTTP exchange with the bridge. Resolves `{status, body, bytes}`; rejects only for no answer at all. */
function exchange(context, { method, path, query, body, relay, timeout_ms }) {
  const target = query && Object.keys(query).length ? `${path}?${new URLSearchParams(query)}` : path;
  const payload = body === undefined ? null : Buffer.from(JSON.stringify(body));
  const headers = { Accept: "application/json" };
  if (payload) Object.assign(headers, { "Content-Type": "application/json", "Content-Length": payload.length });
  if (context.pane) headers["X-VC-Pane"] = context.pane;
  // A keyed LEAD verb goes to the relay, which adds the key (file header); everything else to the bridge.
  const where = relay ? { socketPath: context.lead_socket } : { host: "127.0.0.1", port: context.port };
  return new Promise((resolve, reject) => {
    const req = http_request({ ...where, method, path: target, headers, timeout: timeout_ms }, (res) => {
      const chunks = [];
      let bytes = 0;
      res.on("data", (chunk) => {
        bytes += chunk.length;
        if (bytes > MAX_REPLY_BYTES) {
          req.destroy(Object.assign(new Error(`an answer over ${MAX_REPLY_BYTES} bytes`), { code: "TOO_LARGE" }));
          return;
        }
        chunks.push(chunk);
      });
      res.on("end", () => resolve({ status: res.statusCode ?? 0, text: Buffer.concat(chunks).toString("utf8"), bytes }));
      res.on("error", reject);
    });
    req.on("timeout", () => req.destroy(Object.assign(new Error(`no answer in ${timeout_ms} ms`), { code: "TIMEOUT" })));
    req.on("error", reject);
    if (payload) req.write(payload);
    req.end();
  });
}

/** Did the route itself answer this 404, or is it a bridge from before the route? (mission_cli.py `route_answered`) */
function route_answered(body) {
  return body !== null && typeof body === "object" && ("ok" in body || "outcome" in body);
}

export function create_rack(context, trace = NO_TRACE) {
  const remaining_ms = () => context.deadline_ms - Date.now() - RESERVE_MS;

  /** THE ONE DOOR (file header). `verb` is the API's name for the call, `request` what goes on the wire. */
  async function call(verb, request) {
    const method = request.method ?? "GET";
    if (!route_allowed(method, request.path)) {
      throw new RackError("not_allowed", verb, `${method} ${request.path} is not part of the rack API`);
    }
    if (request.relay && !context.lead_socket) {
      throw new RackError("no_key", verb, `${verb}: this shell holds no lead key; any \`tldrack lead\` command in the lead's pane binds one`);
    }
    let answer;
    try {
      answer = await exchange(context, { ...request, method, timeout_ms: request.timeout_ms ?? CALL_TIMEOUT_MS });
    } catch (thrown) {
      if (thrown?.code === "TIMEOUT") throw new RackError("timeout", verb, `${verb}: the bridge did not answer in time`);
      if (thrown?.code === "TOO_LARGE") throw new RackError("bad_reply", verb, `${verb}: ${thrown.message}`);
      throw new RackError("unreachable", verb, `${verb}: bridge not reachable on port ${context.port}: ${thrown?.message ?? thrown}`);
    }
    let body = null;
    try {
      body = answer.text ? JSON.parse(answer.text) : null;
    } catch {
      if (answer.status < 400) throw new RackError("bad_reply", verb, `${verb}: the bridge's answer is not JSON`, { status: answer.status });
    }
    if (answer.status < 400) return body;
    const options = { status: answer.status, body };
    if (answer.status === 404 && !route_answered(body)) {
      throw new RackError("route_missing", verb, `${verb}: this bridge predates ${request.path}: update and restart it`, options);
    }
    const said = typeof body?.error === "string" && body.error ? body.error : `the bridge answered ${answer.status}`;
    const code = answer.status === 503 && typeof body?.feature === "string" ? "off" : typeof body?.code === "string" ? body.code : "refused";
    throw new RackError(code, verb, `${verb}: ${said}`, options);
  }

  function wait_ms(verb, requested) {
    if (context.role === "lead") {
      throw new RackError("lead_never_waits", verb, `${verb}: a LEAD never waits inside a script; read and tell, then end the turn`);
    }
    const left = remaining_ms();
    if (left < MIN_WAIT_MS) throw new RackError("no_time", verb, `${verb}: the run has no time left to wait`);
    const wanted = Number.isInteger(requested) && requested > 0 ? requested : DEFAULT_WAIT_MS;
    return Math.min(wanted, left);
  }

  async function snapshot_rows(verb) {
    const body = await call(verb, { path: "/snapshot" });
    return Array.isArray(body?.sessions) ? body.sessions.filter((row) => typeof row?.session === "string") : [];
  }

  async function me() {
    if (!context.session) return null;
    const row = (await snapshot_rows("me")).find((candidate) => candidate.session === context.session);
    return row ? trim_row(row) : null;
  }

  const memory_scope = (options) => options?.scope ?? "rack";
  /** A method as the script holds it: `inner`, traced (file header). `fields` names its target from its arguments. */
  const api = (group, verb, fields, inner) => traced(trace, group, verb, fields, inner);
  const no_target = () => ({});
  const one_session = (name) => ({ session: name });

  async function own_run(verb) {
    if (context.run) return context.run;
    const row = await me();
    const run = row?.lead?.run ?? row?.worker?.run;
    if (!run) throw new RackError("no_run", verb, `${verb}: this session is in no LEAD run`);
    return run;
  }

  async function own_mission(verb) {
    if (!context.session) throw new RackError("refused", verb, `${verb}: not inside a tmux session`);
    const listed = await call(verb, { path: "/missions" });
    const found = (listed?.missions ?? []).find((mission) => (mission.members ?? []).some((member) => member.session === context.session));
    if (!found) throw new RackError("refused", verb, `${verb}: ${context.session} is not on a mission`);
    return found.id;
  }

  /** The LEAD group's gate (file header): the lead's session, or a refusal with no request. */
  function lead_only(verb) {
    if (context.role !== "lead") throw new RackError("not_lead", verb, `${verb}: only the session that leads a run may use rack.lead`);
  }

  /** A lead verb's body names this session when it has one, as `tldrack lead` does. A script never binds a key
   *  (no `binds`): a lead with none is refused `no_key`, and any `tldrack lead` call in its pane binds one. */
  function lead_body(payload) {
    return { ...(context.session ? { session: context.session } : {}), ...payload };
  }

  const rack = {
    me: api("session", "me", no_target, me),
    sessions: api("session", "sessions", no_target, async () => (await snapshot_rows("sessions")).map(trim_row)),
    status: api("session", "status", one_session, (name) => call("status", { path: "/status", query: { session: name } })),
    wait: api("session", "wait", one_session, async (name, states, options) => {
      const timeout = wait_ms("wait", options?.timeout_ms);
      return call("wait", {
        path: "/wait",
        query: { session: name, for: states_param(states, "wait"), timeout_ms: String(timeout) },
        timeout_ms: timeout + 5000,
      });
    }),
    wait_any: api("session", "wait_any", (names) => ({ sessions: names }), async (names, states, options) => {
      const timeout = wait_ms("wait_any", options?.timeout_ms);
      if (!Array.isArray(names) || names.length === 0) throw new RackError("not_allowed", "wait_any", "name the sessions to wait on");
      return call("wait_any", {
        path: "/wait-any",
        query: { sessions: names.join(","), for: states_param(states, "wait_any"), timeout_ms: String(timeout) },
        timeout_ms: timeout + 5000,
      });
    }),
    capture: api("session", "capture", one_session, (name, lines) =>
      call("capture", { path: "/capture", query: { session: name, ...(lines !== undefined ? { lines: String(lines) } : {}) } }),
    ),

    memory: Object.freeze({
      get: api("memory", "get", (key, options) => ({ scope: memory_scope(options), key }), async (key, options) => {
        return (await call("memory.get", { path: "/memory", query: { scope: memory_scope(options), key } }))?.record ?? null;
      }),
      // The value is the second argument: the target reads the key and the scope only.
      set: api("memory", "set", (key, _value, options) => ({ scope: memory_scope(options), key }), async (key, value, options) => {
        const body = { op: "set", scope: memory_scope(options), key, if_rev: options?.if_rev, value };
        return (await call("memory.set", { method: "POST", path: "/memory", body }))?.record;
      }),
      delete: api("memory", "delete", (key, options) => ({ scope: memory_scope(options), key }), async (key, options) => {
        const body = { op: "rm", scope: memory_scope(options), key, if_rev: options?.if_rev };
        const answer = await call("memory.delete", { method: "POST", path: "/memory", body });
        return { key: answer?.key, removed_rev: answer?.removed_rev };
      }),
      list: api("memory", "list", (options) => ({ scope: memory_scope(options), prefix: options?.prefix }), async (options) => {
        const query = { scope: memory_scope(options) };
        if (options?.prefix) query.prefix = options.prefix;
        if (options?.limit !== undefined) query.limit = String(options.limit);
        if (options?.before !== undefined) query.before = String(options.before);
        const answer = await call("memory.list", { path: "/memory", query });
        return { records: answer?.records ?? [], next_before: answer?.next_before ?? null };
      }),
    }),

    plan: Object.freeze({
      step: api("plan", "step", (id, _state, options) => ({ item: id, of: options?.of }), async (id, state, options) => {
        const body = { item: String(id), state: state ?? "done", ...(options?.of ? { of: options.of } : {}) };
        return (await call("plan.step", { method: "POST", path: "/checklist/tick", body }))?.checklist;
      }),
      get: api("plan", "get", (session) => ({ of: session }), async (session) => {
        try {
          const body = session ? { of: session } : {};
          return (await call("plan.get", { method: "POST", path: "/checklist/mine", body }))?.checklist ?? null;
        } catch (thrown) {
          if (thrown instanceof RackError && thrown.status === 404 && thrown.code !== "route_missing") return null;
          throw thrown;
        }
      }),
    }),

    lead: Object.freeze({
      state: api("lead", "state", no_target, async () => {
        lead_only("lead.state");
        return call("lead.state", { path: "/lead/state" });
      }),
      workers: api("lead", "workers", no_target, async () => {
        lead_only("lead.workers");
        const run_id = await own_run("lead.workers");
        const [state, rows] = await Promise.all([call("lead.workers", { path: "/lead/state" }), snapshot_rows("lead.workers")]);
        const run = (state?.runs ?? []).find((candidate) => candidate.id === run_id);
        if (!run) throw new RackError("no_run", "lead.workers", `lead.workers: the bridge lists no run ${run_id}`);
        const live = new Map(rows.filter((row) => row.live !== false).map((row) => [row.session, row]));
        return (run.steps ?? []).map((step) => {
          const row = step.worker_session ? live.get(step.worker_session) : undefined;
          return {
            step_id: step.step_id,
            title: step.title,
            kind: step.kind,
            state: step.state,
            session: step.worker_session ?? null,
            branch: step.branch ?? null,
            pr_url: step.pr_url ?? null,
            ci: step.ci ?? null,
            row: row ? trim_row(row) : null,
          };
        });
      }),
      // The verb is the lead verb asked for (`call` for one outside LEAD_VERBS); the target is its ids, never a body.
      call: api(
        "lead",
        (verb) => (LEAD_VERBS.includes(verb) ? verb : "call"),
        (_verb, payload) => ({ step: payload?.step, tell: payload?.tell, question: payload?.question }),
        async (verb, payload) => {
          if (verb === "wait") throw new RackError("lead_never_waits", "lead.call", "lead.call: a LEAD never waits inside a script");
          if (!LEAD_VERBS.includes(verb)) {
            throw new RackError(
              "not_allowed",
              "lead.call",
              `lead.call: '${verb}' is not a script verb (${LEAD_VERBS.join(", ")}); the rest stay in \`tldrack lead\``,
            );
          }
          lead_only(`lead.${verb}`);
          return call(`lead.${verb}`, { method: "POST", path: `/lead/${verb}`, body: lead_body(payload), relay: true });
        },
      ),
    }),

    mission: Object.freeze({
      status: api("mission", "status", (mission) => ({ mission }), async (mission) => {
        const ref = mission ?? (await own_mission("mission.status"));
        return call("mission.status", { path: "/missions", query: { mission: ref } });
      }),
      // The note's text is a value: the target is empty.
      note: api("mission", "note", no_target, async (text) => {
        if (!context.session) throw new RackError("refused", "mission.note", "mission.note: not inside a tmux session");
        await call("mission.note", { method: "POST", path: "/missions", body: { op: "note", session: context.session, text: String(text) } });
      }),
    }),

    plugin(name) {
      if (typeof name !== "string" || !PLUGIN_NAME.test(name)) throw new RackError("not_allowed", "plugin", `plugin: ${JSON.stringify(name)} is not a plugin name`);
      const clean_path = (subpath) => String(subpath ?? "").replace(/^\/+/, "");
      return Object.freeze({
        // The target is the plugin and its path; the query is never recorded.
        get: api("plugin", "get", (subpath) => ({ plugin: name, path: clean_path(subpath) }), (subpath, query) => {
          const clean = clean_path(subpath);
          if (!PLUGIN_SUBPATH.test(clean) || clean.split("/").some((part) => part === "." || part === "..")) {
            return Promise.reject(new RackError("not_allowed", `plugin.${name}`, `plugin: ${JSON.stringify(subpath)} is not a plugin path`));
          }
          return call(`plugin.${name}`, { path: `/plugin/${name}/${clean}`, query: query ?? undefined });
        }),
      });
    },

    scratch_dir: context.scratch_dir,
  };
  return Object.freeze(rack);
}
