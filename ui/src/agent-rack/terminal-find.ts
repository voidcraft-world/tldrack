/**
 * A FOR YOU task's text, marked in the terminal of the session that asked it.
 *
 * The terminal is ttyd's page in a frame, so the page cannot read or mark its screen: it posts
 * `MESSAGE_TERMINAL_FIND`, and the bridge's injected script does the search, the paging back and
 * the mark (`bridge/tldrack/index_patch.py` owns how, and why the text is never typed).
 *
 * WHY A FIND IS KEPT, NOT JUST POSTED. A press on a task of another session first selects that
 * session: a post made now can land in the page that is leaving. So the find is kept for `PENDING_MS` and
 * posted again on every `load` of the frame, and when its page says that it is attached (`deliver`).
 *
 * WHY THE SESSION RIDES ALONG. Between the press and that `load` the frame still shows the previous
 * session, and its page would start paging through the wrong conversation. The injected script
 * runs a find only when the session it names is the one its own URL shows, so every post here is
 * safe to make early, late or twice.
 */
import { MESSAGE_TERMINAL_FIND } from '../events/messages.ts';

/** How long a find waits for its session's page to load. Past it, a load posts nothing. */
export const PENDING_MS = 15_000;

export interface TerminalFindOptions {
    /** The terminal frame's window, or nothing while there is none. */
    frame: () => Pick<Window, 'postMessage'> | null | undefined;
    /** Injected by tests; defaults to `Date.now`. */
    now?: () => number;
}

export interface TerminalFind {
    /** Mark `text` in `session`'s terminal: now if the frame shows it, else at its next load. */
    ask: (session: string, text: string) => void;
    /** The frame fired `load`, or its page said that it is attached. */
    deliver: () => void;
}

export function create_terminal_find(opts: TerminalFindOptions): TerminalFind {
    const now = opts.now ?? Date.now;
    let pending: { session: string; text: string; at: number } | null = null;

    function deliver(): void {
        if (!pending) return;
        if (now() - pending.at > PENDING_MS) {
            pending = null;
            return;
        }
        // `'*'`: the frame can be cross-origin (useTtydFontStep.ts owns why).
        opts.frame()?.postMessage({ type: MESSAGE_TERMINAL_FIND, session: pending.session, text: pending.text }, '*');
    }

    return {
        ask(session, text) {
            pending = { session, text, at: now() };
            deliver();
        },
        deliver,
    };
}
