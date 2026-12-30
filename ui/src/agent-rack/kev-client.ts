/**
 * Kev beside Laya on the rack: the switch's owner. It reads `GET /plugin/laya/kev`, sends the operator's press to `POST
 * /plugin/laya/kev`, and hands the payload what `KevSwitch.vue` draws. What Kev is, and every rule over its votes: owned by
 * plugins/laya/laya_bridge/kev_votes.py — see the note there.
 *
 * WHEN IT ASKS. Nothing on the rack waits for this answer, so there is one slow timer:
 *   - once at the start, when the operator comes back to the page, and when the bridge's plugins change (`refresh`);
 *   - every KEV_POLL_MS while Kev can run here and the page is on screen;
 *   - every KEV_STARTING_MS while it says `starting`, at most KEV_STARTING_READS times: a load the operator is waiting for.
 *
 * NOTHING AT ALL WHERE KEV CANNOT RUN. `unavailable`, a bridge from before the route and a rack with no Laya plugin give no
 * view, so no button is drawn, and no timer.
 *
 * A COUNT IS WHAT THE BRIDGE JUST SAID. A read that failed keeps the last state and drops the number.
 *
 * A PRESS IS SENT ONCE, as the state asked for and never as a toggle. OFF is answered when Kev's memory is free, which can
 * take a while, so `pressing` is drawn until then. A read that left before the press is dropped. No answer means nobody
 * knows whether it landed: it is said, and the bridge is asked.
 *
 * Off the first paint: owned by `shared-memory-client.ts` — see the note there. Free of the DOM, like `devices-client.ts`:
 * it runs under bare `node --test`.
 */
import { kevStatusResultSchema, type KevLiveStatus } from '@tldrack/schemas/laya-review.ts';

import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import { watch_page_return } from './page-return.ts';
import type { BaseUrl, FetchImpl } from './worktree-client.ts';

export const KEV_ROUTE = '/plugin/laya/kev';
export const KEV_POLL_MS = 60_000;
export const KEV_STARTING_MS = 3_000;
export const KEV_STARTING_READS = 40;
const READ_TIMEOUT_MS = 5_000;
/** OFF waits for the reader's whole process group to end. */
const PRESS_TIMEOUT_MS = 60_000;
const ERROR_CHARS = 200;

/** The payload's `kev`. Plain data: it crosses to a framed rack. */
export interface KevView {
    status: KevLiveStatus;
    /** The differing turns with no grade; null while the bridge has not said. */
    ungraded: number | null;
    /** What a press on its way asks for; null with none. */
    pressing: boolean | null;
}

export interface KevOwnerDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** One sentence for the rack's notice line: a press that was refused, or not answered. */
    on_failure: (message: string) => void;
    fetch_impl?: FetchImpl;
    /** The page is on screen. Absent: the document says (`document.hidden`). */
    visible?: () => boolean;
}

export interface KevOwner {
    /** Undefined while there is no button to draw (file header). */
    view: () => KevView | undefined;
    /** `'on'` or `'off'`; anything else, or a press during another, does nothing. */
    act: (value: unknown) => void;
    refresh: () => void;
    dispose: () => void;
}

/** What one request came back with. `absent`: this bridge has no such route. */
type Reply = { kind: 'said'; status: KevLiveStatus; ungraded: number | null } | { kind: 'absent' } | { kind: 'failed'; message: string };

/** One request, read at the boundary. Never throws. */
async function ask(do_fetch: FetchImpl, url: string, init: RequestInit): Promise<Reply> {
    try {
        const response = await do_fetch(url, init);
        if (response.status === 404) return { kind: 'absent' };
        const parsed = kevStatusResultSchema.safeParse(await response.json().catch(() => null));
        if (!parsed.success) return { kind: 'failed', message: `Kev: the bridge answered ${response.status} with nothing readable` };
        const { ok, message, status, ungraded } = parsed.data;
        if (response.ok && ok && status) return { kind: 'said', status, ungraded };
        return { kind: 'failed', message: `Kev: ${message}`.slice(0, ERROR_CHARS) };
    } catch {
        return { kind: 'failed', message: 'Kev: the bridge did not answer, so the press may not have landed' };
    }
}

export function create_kev_owner(deps: KevOwnerDeps): KevOwner {
    const do_fetch: FetchImpl = deps.fetch_impl ?? ((...args) => local_fetch(...args));
    const visible = deps.visible ?? (() => !document.hidden);
    let status: KevLiveStatus | null = null;
    let ungraded: number | null = null;
    let pressing: boolean | null = null;
    /** Moved by every read, press and dispose: only the newest request's answer is used. */
    let turn = 0;
    let starting_reads = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let drawn = '';

    const view = (): KevView | undefined => (status && status.state !== 'unavailable' ? { status, ungraded, pressing } : undefined);

    function show(): void {
        const next = JSON.stringify(view() ?? null);
        if (next === drawn) return;
        drawn = next;
        deps.on_change();
    }

    function take(reply: Reply): void {
        if (reply.kind === 'said') ({ status, ungraded } = reply);
        else {
            ungraded = null;
            if (reply.kind === 'absent') status = null;
        }
        starting_reads = status?.state === 'starting' ? starting_reads + 1 : 0;
    }

    /** The next slow read. A hidden page sets no timer: coming back to it reads. `failed` with nothing known yet is tried again. */
    function rest(reply: Reply): void {
        clearTimeout(timer);
        if (!visible() || (reply.kind !== 'failed' && !view())) return;
        const starting = status?.state === 'starting' && starting_reads < KEV_STARTING_READS;
        timer = setTimeout(() => void (visible() && read()), starting ? KEV_STARTING_MS : KEV_POLL_MS);
    }

    async function read(): Promise<void> {
        if (pressing !== null) return; // its answer is newer than any read's
        const mine = ++turn;
        const reply = await ask(do_fetch, deps.base_url(KEV_ROUTE), { signal: AbortSignal.timeout(READ_TIMEOUT_MS) });
        if (mine !== turn) return;
        take(reply);
        show();
        rest(reply);
    }

    async function press(on: boolean): Promise<void> {
        const mine = ++turn;
        clearTimeout(timer);
        pressing = on;
        starting_reads = 0;
        show();
        const reply = await ask(do_fetch, deps.base_url(KEV_ROUTE), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ on }),
            signal: AbortSignal.timeout(PRESS_TIMEOUT_MS),
        });
        if (mine !== turn) return;
        pressing = null;
        if (reply.kind === 'said') {
            take(reply);
            show();
            rest(reply);
            return;
        }
        show();
        deps.on_failure(reply.kind === 'failed' ? reply.message : 'Kev: this bridge has no switch for it any more');
        void read();
    }

    // Coming back reads at once: the other half of resting while hidden (`page-return.ts` owns why).
    const stop_return = watch_page_return((how) => {
        if (how === 'visible') void read();
    });
    void read();

    return {
        view,
        act: (value) => {
            if ((value === 'on' || value === 'off') && pressing === null && view()) void press(value === 'on');
        },
        refresh: () => void read(),
        dispose: () => {
            turn += 1;
            clearTimeout(timer);
            stop_return();
        },
    };
}
