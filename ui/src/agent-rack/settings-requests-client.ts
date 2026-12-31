/**
 * The requests of agents to change settings, on the page's side: what waits for the operator, their press, and this browser's
 * own settings. The wire and every rule over a request: owned by `schemas/src/settings.ts` and
 * `bridge/tldrack/settings_requests.py`. What the card draws: owned by `settings-requests-view.ts`.
 *
 * WHEN IT ASKS. `/snapshot` names the open requests, so the rack hands each snapshot's to `observe` and one is read when it is
 * new. While one is open it is read again every OPEN_POLL_MS: a value may move under it, and its line then says so before the
 * press. A page with no snapshot (`told: false`, the Settings page) asks at that pace while it is on screen.
 *
 * A PRESS NAMES ONE REQUEST, BY ITS ID, and the bridge refuses an id that is not open any more. So a request that was replaced
 * is never decided by a press that was meant for the old one. What became of the old one is then read and drawn.
 *
 * A DECIDED REQUEST STAYS until the operator closes it: it is the receipt that says how each line went. It is this page's alone.
 *
 * THIS BROWSER'S LINES. The bridge cannot write them. Its answer says `page`; this page applies them (`BrowserSettings.apply`) and
 * posts how each went. Before a press that accepts one, the browser's settings are reported again, so the bridge compares with
 * what is so now.
 *
 * NO ANSWER TO A PRESS means that nobody knows whether it landed. The card stays as it was pressed and the bridge is asked what
 * became of that request, again and again until it says (`learn_fate`): through an outage, and past the moment where it still
 * applies the lines. A decided one is carried on from there. One that reads open had not landed; should it be decided after
 * all, it was this page's press, late (`in_doubt`). The press itself is never sent twice; only a 403, where nothing was done,
 * sends it again with a new secret.
 *
 * THE REPORT of this browser's settings goes out at the start, when the operator comes back, when the bridge is a new process
 * (it holds them in memory, and is then read after it has them, or a line of this browser would read as gone), and once an
 * hour, as it forgets them after a day. One that failed goes out again after REPORT_REST_LOOKS. A change is found by comparing
 * (LOOK_MS), which needs nothing of the modules that write.
 * On a browser's first visit two pages can each make its id at the same moment, and the storage keeps one. So an id that this
 * page has not reported under is read again after CLIENT_SETTLE_MS, and an id that changed later is reported as a change.
 *
 * Off the first paint and free of the DOM at import, like `votes-client.ts`: it runs under bare `node --test`.
 */
import {
    SETTINGS_BROWSER_ROUTE,
    SETTINGS_DECIDE_ROUTE,
    SETTINGS_REQUESTS_ROUTE,
    settings_moved_reply_schema,
    settings_refusal_schema,
    settings_request_reply_schema,
    settings_requests_reply_schema,
    BROWSER_PREFIX,
    type BrowserSetting,
    type SettingsDecide,
    type SettingsRequest,
} from '@tldrack/schemas/settings.ts';
import { z } from 'zod';

import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import {
    apply_browser_lines,
    browser_client,
    browser_device,
    browser_settings,
    type AcceptedLine,
    type LineResult,
} from '../settings/browser-settings.ts';
import { decision_secret_cache, decision_secret_headers, with_decision_secret } from './decision-secret.ts';
import { watch_page_return } from './page-return.ts';
import type { BaseUrl, FetchImpl } from './worktree-client.ts';

export const OPEN_POLL_MS = 10_000;
export const LOOK_MS = 2_000;
export const REPORT_AGAIN_MS = 3_600_000;
const CLIENT_SETTLE_MS = 300;
/** Looks that pass after a report that failed: a bridge that is down is not asked every two seconds. */
export const REPORT_REST_LOOKS = 5;
const READ_TIMEOUT_MS = 6_000;
/** An owner's save may wait for a process to end. */
const DECIDE_TIMEOUT_MS = 90_000;
/** The bridge waits five minutes for the page's word (`PAGE_SECONDS`). */
const RESULT_WAITS_MS = [0, 1_000, 4_000, 15_000, 60_000];
/** The list waits this long for the report that goes before it. */
export const FIRST_REPORT_MS = 1_500;
/** Between two questions after a press with no answer: the first ones, and every one after them. */
const FATE_WAITS_MS = [1_000, 2_000, 5_000];
const FATE_WAIT_MS = 10_000;

const ASKING = 'The bridge did not answer. Asking it what became of your press.';
const APPLYING = 'The bridge is still applying the lines.';
const NOT_LANDED = 'Your press did not reach the bridge, and nothing changed: press again.';
const OVER_BEFORE = 'This press changed nothing: the request was over before it.';
const FORGOTTEN = 'The bridge no longer has this request, so nobody can say what became of your press.';
const NOT_TOLD = 'The bridge did not hear how this browser’s lines went, so `tldrack settings status` cannot say.';

/** One request as the card draws it. Plain data: it crosses to a framed rack. */
export interface ShownRequest {
    request: SettingsRequest;
    /** A press on its way. */
    pressing: 'accept' | 'dismiss' | null;
    /** Why the last press did not land, or what the bridge could not be told. */
    problem: string | null;
}

export interface SettingsRequestsView {
    /** This browser, as a line's `client` names it. Null where it keeps nothing, so no line of its own can be accepted. */
    client: string | null;
    requests: ShownRequest[];
}

/** One press, as the `'settings_request'` action carries it. `close`: put a decided request away. */
const press_schema = z.union([
    z.strictObject({ id: z.string(), accept: z.array(z.string()).min(1) }),
    z.strictObject({ id: z.string(), dismiss: z.literal(true) }),
    z.strictObject({ id: z.string(), close: z.literal(true) }),
]);
export type SettingsPress = z.infer<typeof press_schema>;

/** This browser's settings. Injected by a test. */
export interface BrowserSettings {
    client: () => string | null;
    device: () => string;
    report: () => BrowserSetting[];
    apply: (lines: readonly AcceptedLine[]) => LineResult[];
}

const THIS_BROWSER: BrowserSettings = {
    client: browser_client,
    device: () => browser_device(),
    report: browser_settings,
    apply: apply_browser_lines,
};

export interface SettingsRequestsDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** `/snapshot` tells this page which requests are open (`observe`). */
    told: boolean;
    fetch_impl?: FetchImpl;
    browser?: BrowserSettings;
    visible?: () => boolean;
    wait?: (ms: number) => Promise<void>;
}

export interface SettingsRequestsOwner {
    /** Undefined while no request is open and none was just decided. */
    view: () => SettingsRequestsView | undefined;
    /** The ids that a snapshot names as open. */
    observe: (ids: readonly string[]) => void;
    /** A `SettingsPress` as JSON. Anything else, and a second press on a request that has one on its way, does nothing. */
    act: (value: unknown) => void;
    /** The bridge is a new process, or answers again: it holds no report, and may have another list. */
    renewed: () => void;
    dispose: () => void;
}

export function settings_press(press: SettingsPress): string {
    return JSON.stringify(press);
}

function parse_press(value: unknown): SettingsPress | null {
    if (typeof value !== 'string') return null;
    try {
        return press_schema.safeParse(JSON.parse(value)).data ?? null;
    } catch {
        return null;
    }
}

/** `status` is 0 when no answer came. */
type Reply<T> = { ok: true; data: T } | { ok: false; status: number; error: string; body: unknown };

async function ask<T>(do_fetch: FetchImpl, url: string, schema: z.ZodType<T>, init: RequestInit): Promise<Reply<T>> {
    try {
        const response = await do_fetch(url, init);
        const body: unknown = await response.json().catch(() => null);
        const parsed = response.ok ? schema.safeParse(body) : null;
        if (parsed?.success) return { ok: true, data: parsed.data };
        const said = z.object({ error: z.string() }).safeParse(body);
        const error = said.success ? said.data.error : `the bridge answered ${response.status} with nothing readable`;
        return { ok: false, status: response.status, error, body };
    } catch {
        return { ok: false, status: 0, error: 'the bridge did not answer', body: null };
    }
}

/** A refusal that the same words would get again. A stale secret, a bridge that broke off and a proxy without one may pass. */
const is_final = (status: number): boolean => status >= 400 && status < 500 && status !== 403;

export function create_settings_requests_owner(deps: SettingsRequestsDeps): SettingsRequestsOwner {
    const do_fetch: FetchImpl = deps.fetch_impl ?? ((...args) => local_fetch(...args));
    const visible = deps.visible ?? (() => !document.hidden);
    const wait = deps.wait ?? ((ms) => new Promise<void>((resolve) => setTimeout(resolve, ms)));
    const browser = deps.browser ?? THIS_BROWSER;
    const url = deps.base_url;

    let open: SettingsRequest[] = [];
    /** Decided or refused on this page, until closed: by id, drawn in place of the open one. */
    const kept = new Map<string, SettingsRequest>();
    const pressing = new Map<string, 'accept' | 'dismiss'>();
    const problems = new Map<string, string>();
    /** Pressed here with no answer, and open when asked. */
    const in_doubt = new Map<string, 'accept' | 'dismiss'>();
    /** Decided, and what this browser did with its lines is this page's word: the bridge may not have heard it. */
    const own_word = new Set<string>();
    let process = '';
    /** The list waits for a report (`report_then_read`). */
    let held_back = false;
    let first_reports = 0;
    let told_key = '';
    /** This bridge has no such routes. */
    let absent = false;
    let disposed = false;
    let turn = 0;
    let drawn = '';

    function view(): SettingsRequestsView | undefined {
        const shown = [...kept.values(), ...open.filter((request) => !kept.has(request.id))];
        if (!shown.length) return undefined;
        shown.sort((a, b) => a.created_at - b.created_at);
        return {
            client: browser.client(),
            requests: shown.map((request) => ({
                request,
                pressing: pressing.get(request.id) ?? null,
                problem: problems.get(request.id) ?? null,
            })),
        };
    }

    function show(): void {
        const next = JSON.stringify(view() ?? null);
        if (disposed || next === drawn) return;
        drawn = next;
        deps.on_change();
    }

    function operator_post<T>(route: string, body: unknown, schema: z.ZodType<T>, timeout_ms = READ_TIMEOUT_MS): Promise<Reply<T>> {
        return with_decision_secret(
            decision_secret_cache(url, do_fetch),
            (secret) =>
                ask(do_fetch, url(route), schema, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', ...decision_secret_headers(secret) },
                    body: JSON.stringify(body),
                    signal: AbortSignal.timeout(timeout_ms),
                }),
            (reply) => !reply.ok && reply.status === 403
        ).then((sent) => (sent.ok ? sent.result : { ok: false, status: -1, error: `The press was not sent: ${sent.error}`, body: null }));
    }

    // ── reading ──

    /** The bridge's list. One with a press on its way, or whose press is in doubt, keeps its card until it is known what became
     *  of it. */
    function take(requests: readonly SettingsRequest[]): void {
        const gone = open.filter(({ id }) => !requests.some((request) => request.id === id));
        open = [...requests, ...gone.filter(({ id }) => pressing.has(id) || in_doubt.has(id))];
        for (const { id } of gone) {
            const pressed = in_doubt.get(id);
            if (pressed) with_press(id, pressed, () => learn_fate(id, true));
        }
    }

    async function read(): Promise<void> {
        if (absent || held_back) return;
        const mine = ++turn;
        const reply = await ask(do_fetch, url(SETTINGS_REQUESTS_ROUTE), settings_requests_reply_schema, {
            signal: AbortSignal.timeout(READ_TIMEOUT_MS),
        });
        if (mine !== turn || disposed) return;
        if (reply.ok) {
            // With no snapshot, this is how a bridge that restarted is noticed.
            const other = !deps.told && process !== '' && reply.data.process !== process;
            process = reply.data.process ?? '';
            if (other) {
                renewed();
                return;
            }
            take(reply.data.requests);
        } else if (reply.status === 404) [absent, open] = [true, []];
        show();
        for (const { id } of [...kept.values()].filter(unfinished)) await read_kept(id);
    }

    function read_one(id: string): Promise<Reply<{ request: SettingsRequest | null }>> {
        return ask(do_fetch, url(`${SETTINGS_REQUESTS_ROUTE}?id=${encodeURIComponent(id)}`), settings_request_reply_schema, {
            signal: AbortSignal.timeout(READ_TIMEOUT_MS),
        });
    }

    /** Decided by another page, and drawn here before every line had run. */
    const unfinished = (request: SettingsRequest): boolean => request.state === 'decided' && !request.settled && !own_word.has(request.id);

    async function read_kept(id: string): Promise<void> {
        const reply = await read_one(id);
        const held = kept.get(id);
        if (!reply.ok || !reply.data.request || !held || !unfinished(held)) return;
        kept.set(id, reply.data.request);
        show();
    }

    // ── the operator's press ──

    /** `work` with the card held as pressed. */
    function with_press(id: string, kind: 'accept' | 'dismiss', work: () => Promise<void>): void {
        if (pressing.has(id)) return;
        pressing.set(id, kind);
        void work().finally(() => {
            pressing.delete(id);
            show();
            void read();
        });
    }

    async function decide(id: string, body: SettingsDecide, with_browser: boolean): Promise<void> {
        turn += 1; // a read already out is from before the press
        problems.delete(id);
        show();
        if (with_browser) await report(true);
        const reply = await operator_post(SETTINGS_DECIDE_ROUTE, body, settings_moved_reply_schema, DECIDE_TIMEOUT_MS);
        if (reply.ok) return settle(reply.data.request);
        const refusal = settings_refusal_schema.safeParse(reply.body);
        // It was over: by this page's earlier press, if that one is in doubt, and otherwise before any press here.
        if (refusal.success && refusal.data.code === 'not_open') return learn_fate(id, in_doubt.has(id));
        // An answer that cannot be read, or that broke off in the bridge, leaves the same doubt as none.
        if (reply.status === 0 || reply.status >= 500 || (reply.status >= 200 && reply.status < 300)) {
            in_doubt.set(id, 'accept' in body ? 'accept' : 'dismiss');
            return learn_fate(id, true);
        }
        problems.set(id, reply.error);
    }

    /** Ask what became of a request until the bridge says. `ours`: a decision on it is this page's press. */
    async function learn_fate(id: string, ours: boolean): Promise<void> {
        for (let asked = 0; !disposed; asked += 1) {
            const reply = await read_one(id);
            const now = reply.ok ? reply.data.request : null;
            if (reply.ok && !now?.applying) return conclude(id, now, ours);
            if (!reply.ok && reply.status === 404) return conclude(id, null, ours);
            problems.set(id, reply.ok ? APPLYING : ASKING);
            show();
            await wait(FATE_WAITS_MS[asked] ?? FATE_WAIT_MS);
        }
    }

    function conclude(id: string, now: SettingsRequest | null, ours: boolean): void {
        if (now?.state === 'open') {
            problems.set(id, NOT_LANDED);
            return;
        }
        in_doubt.delete(id);
        if (now && ours && (now.state === 'decided' || now.state === 'dismissed')) return settle(now);
        problems.set(id, now ? OVER_BEFORE : FORGOTTEN);
        const held = open.find((request) => request.id === id);
        if (now) kept.set(id, now);
        else if (held) {
            const lines = held.lines.map((line) => ({ ...line, outcome: 'unknown' as const }));
            kept.set(id, { ...held, state: 'decided', settled: true, lines });
        }
    }

    /** A decided request, drawn; and this browser's lines of it, applied. */
    function settle(request: SettingsRequest): void {
        in_doubt.delete(request.id);
        problems.delete(request.id);
        if (request.state === 'dismissed') {
            open = open.filter((held) => held.id !== request.id);
            return;
        }
        kept.set(request.id, request);
        const client = browser.client();
        const mine = request.lines.filter((line) => line.outcome === 'page' && line.client === client);
        if (!mine.length || client === null) return;
        const bare = (key: string): string => key.slice(BROWSER_PREFIX.length);
        const went = browser.apply(mine.map((line) => ({ key: bare(line.key), seen: line.seen, asked: line.asked })));
        const results = went.map(({ key, ok, note }) => ({ key: BROWSER_PREFIX + key, ok, note }));
        // Drawn now, whatever the bridge hears of it.
        own_word.add(request.id);
        kept.set(request.id, {
            ...request,
            lines: request.lines.map((line) => {
                const said = results.find((result) => result.key === line.key);
                return said ? { ...line, outcome: said.ok ? 'applied' : 'failed', note: said.note } : line;
            }),
        });
        void tell({ op: 'results', id: request.id, client, results });
    }

    /** Tell the bridge how this browser's lines went. The press is over by then: CLOSE works, and the telling goes on. */
    async function tell(body: { op: 'results'; id: string; client: string; results: LineResult[] }): Promise<void> {
        const { id, results } = body;
        let left = results;
        const heard = (request: SettingsRequest): void => {
            void report(true);
            // An answer that came after CLOSE does not bring the card back.
            if (!kept.has(id)) return;
            own_word.delete(id);
            problems.delete(id);
            kept.set(id, request);
            show();
        };
        for (const pause of RESULT_WAITS_MS) {
            if (pause) await wait(pause);
            if (disposed) return;
            const reply = await operator_post(SETTINGS_BROWSER_ROUTE, { ...body, results: left }, settings_moved_reply_schema);
            if (reply.ok) return heard(reply.data.request);
            if (reply.status > 0) {
                // It settles each row by itself, so it may know some already, and refuses a telling that names one of those.
                const now = await read_one(id);
                if (now.ok) {
                    const request = now.data.request;
                    const outcome = (key: string) => request?.lines.find((line) => line.key === key)?.outcome;
                    if (request && results.every(({ key }) => ['applied', 'failed'].includes(outcome(key) ?? ''))) return heard(request);
                    const rest = left.filter(({ key }) => outcome(key) === 'page');
                    // A no to rows that all wait would be the same again.
                    if (!rest.length || (is_final(reply.status) && rest.length === left.length)) break;
                    left = rest;
                }
            }
            if (kept.has(id)) problems.set(id, NOT_TOLD);
            show();
        }
        if (kept.has(id)) problems.set(id, NOT_TOLD);
        show();
    }

    function press(wanted: SettingsPress): void {
        const { id } = wanted;
        if ('close' in wanted) {
            if (!kept.delete(id)) return;
            problems.delete(id);
            own_word.delete(id);
            open = open.filter((held) => held.id !== id);
            show();
            return;
        }
        const held = open.find((request) => request.id === id);
        if (!held || kept.has(id)) return;
        const client = browser.client();
        const accepts_mine = 'accept' in wanted && held.lines.some((line) => line.scope === 'browser' && wanted.accept.includes(line.key));
        const body: SettingsDecide = accepts_mine && client !== null ? { ...wanted, client } : wanted;
        with_press(id, 'accept' in wanted ? 'accept' : 'dismiss', () => decide(id, body, accepts_mine));
    }

    // ── this browser's report ──

    let reported = '';
    let reported_by: string | null = null;
    let reported_at = 0;
    /** Looks to let pass. */
    let resting = 0;
    /** A report that is out: the next one goes after it, so the bridge never keeps the older of two. */
    let reporting: Promise<void> = Promise.resolve();
    let reports_out = 0;

    function report(again: boolean): Promise<void> {
        reports_out += 1;
        const sent = reporting.then(async () => {
            if (browser.client() !== reported_by) await wait(CLIENT_SETTLE_MS);
            const client = browser.client();
            if (client === null || absent || disposed) return;
            const settings = browser.report();
            const said = JSON.stringify([client, settings]);
            if (!again && said === reported && Date.now() - reported_at < REPORT_AGAIN_MS) return;
            const body = { op: 'report', client, device: browser.device(), settings };
            const reply = await operator_post(SETTINGS_BROWSER_ROUTE, body, z.object({ ok: z.literal(true) }));
            if (!reply.ok && reply.status === 404) absent = true;
            // A refusal of what it holds would be the same again. Anything else may pass.
            const over = reply.ok || is_final(reply.status);
            [reported, reported_at, reported_by] = over ? [said, Date.now(), client] : ['', 0, reported_by];
            resting = over ? 0 : REPORT_REST_LOOKS;
        });
        reporting = sent.finally(() => (reports_out -= 1));
        return reporting;
    }

    /** The bridge says of a line whose browser it has not heard from that it is gone, and the card then keeps it unticked: so the
     *  report goes first. One that is slow holds the list for FIRST_REPORT_MS, and the list is read again once it is in. */
    async function report_then_read(): Promise<void> {
        const mine = ++first_reports;
        let is_in = false;
        held_back = true;
        const going = report(true).then(() => (is_in = true));
        await Promise.race([going, wait(FIRST_REPORT_MS)]);
        if (mine !== first_reports || disposed) return;
        held_back = false;
        const in_time = is_in;
        if (wanted()) await read();
        if (in_time) return;
        await going;
        if (mine === first_reports && !disposed && wanted()) await read();
    }

    // ── time ──

    const look = setInterval(() => {
        // One is out: another behind it would only hold up a press.
        if (reports_out > 0) return;
        if (resting > 0) resting -= 1;
        else if (visible()) void report(false);
    }, LOOK_MS);
    const wanted = (): boolean => !deps.told || told_key !== '' || open.length > 0 || [...kept.values()].some(unfinished);
    const poll = setInterval(() => void (visible() && wanted() && read()), OPEN_POLL_MS);
    // Coming back reads and reports at once: the other half of resting while hidden (`page-return.ts` owns why).
    const stop_return = watch_page_return((how) => {
        if (how === 'visible') void report_then_read();
    });
    void report_then_read();

    function renewed(): void {
        absent = false;
        // It holds a new secret too, and a report under the old one is a refusal in the console for nothing.
        decision_secret_cache(url, do_fetch).invalidate();
        turn += 1; // a read already out says that this browser's lines are gone
        void report_then_read();
    }

    return {
        view,
        observe: (ids) => {
            const key = [...ids].sort().join('\n');
            if (key === told_key) return;
            told_key = key;
            if (ids.length) void read();
            else {
                turn += 1;
                take([]);
                show();
            }
        },
        act: (value) => {
            const asked = parse_press(value);
            if (asked) press(asked);
        },
        renewed,
        dispose: () => {
            disposed = true;
            turn += 1;
            clearInterval(look);
            clearInterval(poll);
            stop_return();
        },
    };
}
