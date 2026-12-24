/**
 * Show one session on the rack, from another page. The PLAYBOOKS board does it for a step.
 *
 * `POST /focus?target=rack` asks every open rack page to go to the session. What it answers cannot say whether there is a
 * rack page: `delivered` counts every open event stream, and the asking page may hold one itself. So a rack page that hears
 * the command says so on a channel that only this browser's pages of this origin share. With no word from one, the asking page
 * opens a rack at that session (`session_address`).
 *
 * The command moves the rack's focus and does nothing else: `follow_focus` goes only to a session that the rack lists as live,
 * as a press on its row does, so no command can start, stop or type into one.
 *
 * Free of the DOM at import: it runs under bare `node --test`.
 */
import { RACK_PAGE } from '../config/pages.ts';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import { is_valid_session_name } from '../engine/terminal/session-name.ts';
import type { BaseUrl, FetchImpl } from './worktree-client.ts';

const CHANNEL = 'tldrack:rack-focus';
const FOCUS_TIMEOUT_MS = 2500;
/** A page that is there answers in milliseconds. It may read the snapshot first, for a session that has just started. */
const ANSWER_MS = 700;
const SESSION_HASH = '#session=';

/** What a rack page says when it heard the command. `shown`: false when it has no such live session. */
interface FocusAnswer {
    /** The bridge that page talks to: a rack of another machine answers for that machine alone. */
    bridge: string;
    session: string;
    shown: boolean;
}

export function session_address(rack: string, session: string): string {
    return `${rack}${SESSION_HASH}${session}`;
}

/** The session an address names, or null for any other hash. */
export function addressed_session(hash: string): string | null {
    const name = hash.startsWith(SESSION_HASH) ? hash.slice(SESSION_HASH.length) : '';
    return is_valid_session_name(name) ? name : null;
}

/** The session this page was opened at, once: the name leaves the address, so a reload does not go back to it. */
export function take_addressed_session(): string | null {
    const session = addressed_session(window.location?.hash ?? '');
    if (session) window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search);
    return session;
}

export interface RackFocusTarget {
    /** The bridge this rack page talks to. */
    bridge: string;
    /** The live sessions that a press can go to now. */
    live: () => readonly string[];
    /** Read the sessions again. */
    reread: () => Promise<unknown>;
    /** What a press on the session's row does. */
    select: (session: string) => void;
}

/**
 * The rack page's half of the command. A name that the rack does not list as live is not followed, because the pane's address
 * can CREATE the session it names. One that started a moment ago may not be in the last snapshot, so it is read again once.
 */
export async function follow_focus({ session, target }: { session: string; target: string }, rack: RackFocusTarget): Promise<void> {
    if (target !== 'rack') return;
    if (!rack.live().includes(session)) await rack.reread();
    const shown = rack.live().includes(session);
    if (shown) rack.select(session);
    answer_focus({ bridge: rack.bridge, session, shown });
}

/** Say what came of the command. */
export function answer_focus(answer: FocusAnswer): void {
    if (typeof BroadcastChannel === 'undefined') return;
    const channel = new BroadcastChannel(CHANNEL);
    channel.postMessage(answer);
    channel.close();
}

function is_answer(value: unknown, bridge: string, session: string): value is FocusAnswer {
    const answer = value as Partial<FocusAnswer> | null;
    return answer?.bridge === bridge && answer.session === session && typeof answer.shown === 'boolean';
}

/** `shown`: an open rack page went there. `opened`: there was none, so one was opened. `gone`: a rack page is open, and the
 *  session is not live there. `blocked`: the browser refused the new window. */
export type RackFocus = 'shown' | 'opened' | 'gone' | 'blocked';

export interface RackFocusDeps {
    base_url: BaseUrl;
    fetch_impl?: FetchImpl;
    /** Opens the address in the rack's own window. False: it was refused. */
    open?: (address: string) => boolean;
    answer_ms?: number;
}

const open_rack = (address: string): boolean => window.open(address, 'tldrack-rack') !== null;

/** Call it from a press: a browser opens a window for a moment after one, and no later. */
export async function show_on_rack(session: string, deps: RackFocusDeps): Promise<RackFocus> {
    const { base_url, fetch_impl = local_fetch, open = open_rack, answer_ms = ANSWER_MS } = deps;
    const bridge = base_url('');
    const channel = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel(CHANNEL);
    let settle: (shown: boolean | null) => void = () => {};
    const heard = new Promise<boolean | null>((resolve) => {
        settle = resolve;
    });
    if (channel) {
        channel.onmessage = ({ data }: MessageEvent) => {
            if (is_answer(data, bridge, session)) settle(data.shown);
        };
    }
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
        const response = await fetch_impl(base_url(`/focus?session=${encodeURIComponent(session)}&target=rack`), {
            method: 'POST',
            signal: AbortSignal.timeout(FOCUS_TIMEOUT_MS),
        }).catch(() => null);
        if (channel && response?.ok) timer = setTimeout(() => settle(null), answer_ms);
        else settle(null);
        const shown = await heard;
        if (shown !== null) return shown ? 'shown' : 'gone';
        return open(session_address(new URL(RACK_PAGE, globalThis.location?.href ?? bridge).href, session)) ? 'opened' : 'blocked';
    } finally {
        clearTimeout(timer);
        channel?.close();
    }
}
