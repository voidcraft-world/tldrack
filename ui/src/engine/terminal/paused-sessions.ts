/**
 * The PAUSED band: sessions the operator set aside to come back to later.
 *
 * WHY A BAND. A session whose work is unfinished and not wanted now (a thought to
 * resume in a few days) otherwise sits among the working rows and costs reading
 * time on every look. The operator pauses it (⏸, `POST /session-pause`); what a
 * pause is, how it ends and what a rename, a close and a reopen do to it is
 * owned by `bridge/tldrack/pauses.py` — see the note there. The band trails
 * COMPLETE, folded by default, and its families are among the first to go
 * behind `+N MORE` (`multi-terminal-layout.ts` `PAUSED_RANK`).
 *
 * THE RULE. A family sits in PAUSED while its head session is paused and every
 * member is quiet:
 *
 *  1. **The head is paused, and alive.** A family moves as one
 *     (`attention-rows.ts`), so pausing a LEAD sets its workers aside with it,
 *     and a paused worker under an unpaused head stays with its family, wearing
 *     its ⏸. A head that is gone is a different fact (`— session gone —`), never
 *     tucked away.
 *  2. **No turn runs in it.** A busy row is drawn where working rows go. A
 *     `background` row is not busy: its turn is over and only a job is left. A
 *     LEAD keeps a watcher shell running for its whole life, so counting jobs as
 *     work meant that no LEAD could ever be set aside (2026-12-26).
 *  3. **Nothing NEW in it asks.** A question, a ⚠️ or an answer to read lifts
 *     the family to the top of its directory, unless it was already on screen at
 *     the press (`pause_seen`: owned by `bridge/tldrack/pauses.py`). The band's
 *     caller checks asks first (`attention_rows`), a task group's trouble
 *     included; `session_asks` is the row's own half, so the row budget agrees.
 *
 * Its one import has type-only imports itself, so `multi-terminal-layout.ts`
 * still loads under bare `node --test`.
 */
import { answer_to_read_shown, open_work_badge_shown, type OpenWorkMarkInput } from '../../config/terminal-status-flags.ts';
import type { TerminalDisplayState } from './terminal-status-logic.ts';

/** The band's header, in the case the other attention bands use. */
export const PAUSED_COHORT_LABEL = 'Paused';

/** The fields this rule reads, which a layout session and a rack row both carry. */
export interface PauseFacts {
    state?: TerminalDisplayState;
    /** A rack row's `!live`. */
    dim?: boolean;
    paused?: boolean;
    pause_seen?: true;
    asks_settings?: string;
    open_work?: OpenWorkMarkInput;
    work_done?: { answer?: true } | null;
}

/** Does this session's own row want the operator: a question or dialog, a ⚠️, or an answer to read,
 *  that no pause has seen (rule 3)? Or its request to change settings: a pause does not know of one, so it always asks. */
export function session_asks(entry: PauseFacts): boolean {
    const dead = entry.dim === true;
    if (entry.asks_settings && !dead) return true;
    if (entry.pause_seen) return false;
    if (entry.state === 'attention') return true;
    if (open_work_badge_shown(entry.state, entry.open_work ? true : null, dead, entry.open_work ?? {})) return true;
    return answer_to_read_shown(entry.state, entry.work_done, dead);
}

/** No turn running, nothing new asked (rules 2 and 3), whether or not this session is paused. */
function is_quiet(entry: PauseFacts): boolean {
    return entry.state !== 'busy' && !session_asks(entry);
}

/** A paused session that is quiet: what ranks a family past every other for the row budget. */
export function is_set_aside(entry: PauseFacts & { live?: boolean }): boolean {
    return entry.live !== false && entry.paused === true && is_quiet(entry);
}

/** Does this family (head first) belong in the PAUSED band? Rules 1 to 3. `heads`: the ones rule 1 asks, when the first row
 *  is no session. */
export function is_paused_family(members: readonly PauseFacts[], heads: readonly PauseFacts[] = members.slice(0, 1)): boolean {
    return heads.length > 0 && heads.every((head) => head.paused === true && head.dim !== true) && members.every(is_quiet);
}

/** The ⏸ mark's tooltip: until when, the operator or a time. */
export function paused_title(until: number | undefined, now: number = Date.now()): string {
    if (until === undefined) return 'Paused until you resume it';
    return `Paused until ${until_label(until, now)}`;
}

/** `until` as the operator reads it: a weekday within the week, else a date. Local time. */
export function until_label(until: number, now: number = Date.now()): string {
    const when = new Date(until * 1000);
    const days = (until * 1000 - now) / 86_400_000;
    const time = when.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
    if (days < 6) return `${when.toLocaleDateString(undefined, { weekday: 'short' })} ${time}`;
    return `${when.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })} ${time}`;
}
