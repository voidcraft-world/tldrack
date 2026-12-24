/**
 * Show one session on the rack, from another page. The PLAYBOOKS board does it for a step. This file is the rack page's half,
 * and the words both halves share; the page that asks is `rack-focus-ask.ts`, apart so that the rack does not load it.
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
import { is_valid_session_name } from '../engine/terminal/session-name.ts';

export const FOCUS_CHANNEL = 'tldrack:rack-focus';
const SESSION_HASH = '#session=';

/** What a rack page says when it heard the command. `shown`: false when it has no such live session. */
export interface FocusAnswer {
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
    const channel = new BroadcastChannel(FOCUS_CHANNEL);
    channel.postMessage(answer);
    channel.close();
}
