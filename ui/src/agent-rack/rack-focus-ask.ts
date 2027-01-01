/**
 * Ask for one session on the rack, from another page. How the two pages find each other, and why the bridge's answer cannot
 * say it: owned by `rack-focus.ts` — see the note there.
 *
 * Free of the DOM at import: it runs under bare `node --test`.
 */
import { RACK_PAGE } from '../config/pages.ts';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import { FOCUS_CHANNEL, session_address, type FocusAnswer } from './rack-focus.ts';
import type { BaseUrl, FetchImpl } from './worktree-client.ts';

const FOCUS_TIMEOUT_MS = 2500;
/** A page that is there answers in milliseconds. It may read the snapshot first, for a session that has just started. */
const ANSWER_MS = 700;

function is_answer(value: unknown, bridge: string, session: string): value is FocusAnswer {
    const answer = value as Partial<FocusAnswer> | null;
    return answer?.bridge === bridge && answer.session === session && typeof answer.shown === 'boolean';
}

/** `shown`: an open rack page went there. `opened`: there was none, so one was opened. `gone`: a rack page is open, and the
 *  session is not live there. `blocked`: the browser refused the new window. */
export type RackFocus = 'shown' | 'opened' | 'gone' | 'blocked';

const FOCUS_WORDS: Readonly<Record<RackFocus, (name: string) => string>> = {
    shown: (name) => `${name} is open on the rack.`,
    opened: () => '',
    gone: (name) => `${name} is not on the rack any more.`,
    blocked: (name) => `Your browser blocked the rack's window. Allow it for this page, or open ${name} on the rack.`,
};
/** What the asking page says of it, by the name that the page gives the session. Nothing when the rack came to the front. */
export const focus_text = (answer: RackFocus, name: string): string => FOCUS_WORDS[answer](name);

export interface RackFocusDeps {
    base_url: BaseUrl;
    fetch_impl?: FetchImpl;
    /** Which session of that name, where the caller knows it: for the address (`rack-focus.ts` `session_address`). */
    lineage?: string;
    /** Opens the address in the rack's own window. False: it was refused. */
    open?: (address: string) => boolean;
    answer_ms?: number;
}

const open_rack = (address: string): boolean => window.open(address, 'tldrack-rack') !== null;

/** Call it from a press: a browser opens a window for a moment after one, and no later. */
export async function show_on_rack(session: string, deps: RackFocusDeps): Promise<RackFocus> {
    const { base_url, lineage, fetch_impl = local_fetch, open = open_rack, answer_ms = ANSWER_MS } = deps;
    const bridge = base_url('');
    const channel = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel(FOCUS_CHANNEL);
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
        return open(session_address(new URL(RACK_PAGE, globalThis.location?.href ?? bridge).href, session, lineage)) ? 'opened' : 'blocked';
    } finally {
        clearTimeout(timer);
        channel?.close();
    }
}
