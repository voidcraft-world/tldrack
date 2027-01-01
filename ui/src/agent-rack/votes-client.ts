/**
 * The votes beside Laya on the rack: the owner of the two switches. It reads `GET /plugin/laya/votes`, sends the operator's
 * press to `POST /plugin/laya/votes`, and hands the payload what `VotesSwitch.vue` draws. What Kev and Opus are, and every rule
 * over their votes: owned by plugins/laya/laya_bridge/votes.py — see the note there.
 *
 * WHEN IT ASKS. Nothing on the rack waits for this answer, so there is one slow timer:
 *   - once at the start, when the operator comes back to the page, when the bridge's plugins change (`refresh`), and when the
 *     panel is opened (`VOTES_READ`), and when a grade landed on the review page (`votes-channel.ts`);
 *   - every VOTES_POLL_MS while a voter can run here and the page is on screen.
 *
 * NOTHING AT ALL WHERE NEITHER CAN RUN. Both `unavailable`, a bridge from before the route and a rack with no Laya plugin give
 * no view, so no button is drawn, and no timer.
 *
 * A FIGURE IS WHAT THE BRIDGE JUST SAID. A read that failed keeps the last states and says `stale`: no count, no memory and no
 * figure of today is drawn from it.
 *
 * A PRESS IS SENT ONCE, for one voter, as the state asked for and never as a toggle. Kev's OFF is answered when its memory is
 * free, which can take a while, so each voter has its own `pressing` and one never holds the other's switch. A switch moves only
 * once the bridge has said so. A read that left before a press is dropped. No answer means nobody knows whether it landed: it is
 * said, and the bridge is asked. Two presses that overlapped are followed by a read, as their answers may come in either order.
 *
 * ON CARRIES THE DECISION SECRET, which shows that the press came from the operator's page: owned by `decision-secret.ts` — see
 * the note there. OFF goes without it: the bridge asks for none, and a secret that cannot be had must never keep a voter on.
 *
 * Off the first paint: owned by `shared-memory-client.ts` — see the note there. Free of the DOM, like `devices-client.ts`:
 * it runs under bare `node --test`.
 */
import {
    VOTERS,
    votesStatusResultSchema,
    votesSwitchRequestSchema,
    type Voter,
    type VotesStatusResult,
    type VotesSwitchRequest,
} from '@tldrack/schemas/laya-review.ts';

import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import { decision_secret_cache, decision_secret_headers, with_decision_secret } from './decision-secret.ts';
import { watch_page_return } from './page-return.ts';
import { press_fate } from './press-fate.ts';
import { on_votes_graded } from './votes-channel.ts';
import type { BaseUrl, FetchImpl } from './worktree-client.ts';

export const VOTES_ROUTE = '/plugin/laya/votes';
export const VOTES_POLL_MS = 60_000;
/** The `'votes'` action's other value: the panel was opened, so ask now. */
export const VOTES_READ = 'read';
export const VOTER_NAMES: Readonly<Record<Voter, string>> = { kev: 'Kev', opus: 'Opus' };
const READ_TIMEOUT_MS = 5_000;
/** Kev's OFF waits for its whole process group to end. */
const PRESS_TIMEOUT_MS = 60_000;
const ERROR_CHARS = 200;

export type VoterStatuses = NonNullable<VotesStatusResult['voters']>;

/** The payload's `votes`. Plain data: it crosses to a framed rack. */
export interface VotesView {
    voters: VoterStatuses;
    /** The differing turns with no grade; null while the bridge has not said. */
    ungraded: number | null;
    /** What a press on its way asks of each voter; null with none. */
    pressing: Readonly<Record<Voter, boolean | null>>;
    /** The last read failed: the states are the last ones known, and their figures are old. */
    stale: boolean;
}

export interface VotesOwnerDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** One sentence for the rack's notice line: a press that was refused, or not answered. */
    on_failure: (message: string) => void;
    fetch_impl?: FetchImpl;
    /** The page is on screen. Absent: the document says (`document.hidden`). */
    visible?: () => boolean;
}

export interface VotesOwner {
    /** Undefined while there is no button to draw (file header). */
    view: () => VotesView | undefined;
    /** `VOTES_READ`, or a `votes_press`; anything else, or a second press on a switch that is moving, does nothing. */
    act: (value: unknown) => void;
    refresh: () => void;
    dispose: () => void;
}

/** One press, as the `'votes'` action carries it. */
export function votes_press(voter: Voter, on: boolean): string {
    return JSON.stringify({ voter, on } satisfies VotesSwitchRequest);
}

function parse_press(value: unknown): VotesSwitchRequest | null {
    if (typeof value !== 'string') return null;
    try {
        return votesSwitchRequestSchema.safeParse(JSON.parse(value)).data ?? null;
    } catch {
        return null;
    }
}

/** What one request came back with. `absent`: this bridge has no such route. `refused`: a 403, so nothing was done. */
type Reply =
    | { kind: 'said'; voters: VoterStatuses; ungraded: number | null }
    | { kind: 'absent' }
    | { kind: 'failed'; message: string; refused?: boolean };

/** One request, read at the boundary. Never throws. */
async function ask(do_fetch: FetchImpl, url: string, init: RequestInit): Promise<Reply> {
    try {
        const response = await do_fetch(url, init);
        if (response.status === 404) return { kind: 'absent' };
        const refused = response.status === 403;
        const parsed = votesStatusResultSchema.safeParse(await response.json().catch(() => null));
        if (!parsed.success) {
            const so = press_fate(response.status, false) === 'unknown' ? ', so the press may not have landed' : '';
            return { kind: 'failed', message: `the bridge answered ${response.status} with nothing readable${so}`, refused };
        }
        const { ok, message, voters, ungraded } = parsed.data;
        if (response.ok && ok && voters) return { kind: 'said', voters, ungraded };
        return { kind: 'failed', message, refused };
    } catch {
        return { kind: 'failed', message: 'the bridge did not answer, so the press may not have landed' };
    }
}

/** One press, sent once; ON is sent again only after a 403, with a new secret (file header). */
async function send_press(do_fetch: FetchImpl, base_url: BaseUrl, voter: Voter, on: boolean): Promise<Reply> {
    const send = (headers: Record<string, string>): Promise<Reply> =>
        ask(do_fetch, base_url(VOTES_ROUTE), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', ...headers },
            body: votes_press(voter, on),
            signal: AbortSignal.timeout(PRESS_TIMEOUT_MS),
        });
    if (!on) return send({});
    const sent = await with_decision_secret(
        decision_secret_cache(base_url, do_fetch),
        (secret) => send(decision_secret_headers(secret)),
        (reply) => reply.kind === 'failed' && reply.refused === true
    );
    return sent.ok ? sent.result : { kind: 'failed', message: `the press was not sent: ${sent.error}` };
}

export function create_votes_owner(deps: VotesOwnerDeps): VotesOwner {
    const do_fetch: FetchImpl = deps.fetch_impl ?? ((...args) => local_fetch(...args));
    const visible = deps.visible ?? (() => !document.hidden);
    let voters: VoterStatuses | null = null;
    let ungraded: number | null = null;
    let stale = false;
    let pressing: Record<Voter, boolean | null> = { kev: null, opus: null };
    /** Two presses were out at once since the last read. */
    let overlapped = false;
    let disposed = false;
    /** Moved by every read, press and dispose: a read is used only while it is the newest request. */
    let turn = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let drawn = '';

    const is_pressing = (): boolean => VOTERS.some((voter) => pressing[voter] !== null);
    const view = (): VotesView | undefined =>
        voters && VOTERS.some((voter) => voters?.[voter].state !== 'unavailable') ? { voters, ungraded, pressing, stale } : undefined;

    function show(): void {
        const next = JSON.stringify(view() ?? null);
        if (next === drawn) return;
        drawn = next;
        deps.on_change();
    }

    function take(reply: Reply): void {
        stale = reply.kind === 'failed';
        if (reply.kind === 'said') ({ voters, ungraded } = reply);
        else {
            ungraded = null;
            if (reply.kind === 'absent') voters = null;
        }
    }

    /** The next slow read. A hidden page sets no timer: coming back to it reads. `failed` with nothing known yet is tried again. */
    function rest(is_wanted: boolean): void {
        clearTimeout(timer);
        if (visible() && is_wanted) timer = setTimeout(() => void (visible() && read()), VOTES_POLL_MS);
    }

    async function read(): Promise<void> {
        if (is_pressing()) return; // its answer is newer than any read's
        overlapped = false;
        const mine = ++turn;
        const reply = await ask(do_fetch, deps.base_url(VOTES_ROUTE), { signal: AbortSignal.timeout(READ_TIMEOUT_MS) });
        if (mine !== turn) return;
        take(reply);
        show();
        rest(reply.kind === 'failed' || view() !== undefined);
    }

    async function press(voter: Voter, on: boolean): Promise<void> {
        turn += 1;
        clearTimeout(timer);
        overlapped ||= is_pressing();
        pressing = { ...pressing, [voter]: on };
        show();
        const reply = await send_press(do_fetch, deps.base_url, voter, on);
        if (disposed) return;
        pressing = { ...pressing, [voter]: null };
        if (reply.kind === 'said') take(reply);
        else {
            const why = reply.kind === 'failed' ? reply.message : 'this bridge has no switch for it any more';
            deps.on_failure(`${VOTER_NAMES[voter]}: ${why}`.slice(0, ERROR_CHARS));
        }
        show();
        if (is_pressing()) return; // the last one to land settles what comes next
        if (reply.kind !== 'said' || overlapped) void read();
        else rest(view() !== undefined);
    }

    // Coming back reads at once: the other half of resting while hidden (`page-return.ts` owns why).
    const stop_return = watch_page_return((how) => {
        if (how === 'visible') void read();
    });
    const stop_graded = on_votes_graded(() => {
        if (visible() && view()) void read();
    });
    void read();

    return {
        view,
        act: (value) => {
            if (!view()) return;
            if (value === VOTES_READ) {
                void read();
                return;
            }
            const asked = parse_press(value);
            if (asked && pressing[asked.voter] === null && voters?.[asked.voter].state !== 'unavailable') void press(asked.voter, asked.on);
        },
        refresh: () => void read(),
        dispose: () => {
            disposed = true;
            turn += 1;
            clearTimeout(timer);
            stop_return();
            stop_graded();
        },
    };
}
