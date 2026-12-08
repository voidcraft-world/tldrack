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
 *  2. **Nothing in it is working.** A busy or background turn is drawn where
 *     working rows go: a pause hides a session, never activity.
 *  3. **Nothing in it asks.** A question, a ⚠️ or an answer to read lifts the
 *     family to NEEDS YOU, because hiding an ask is how work gets lost. The
 *     band's caller checks asks first (`attention_rows`); this module repeats
 *     the row-local half, so the row budget agrees.
 *
 * Dependency-free at runtime, so `multi-terminal-layout.ts` still loads under
 * bare `node --test`.
 */

/** The band's header, in the case the other attention bands use. */
export const PAUSED_COHORT_LABEL = 'Paused';

/** States that mean the agent is doing something: a pause never hides one (rule 2). */
const WORKING_STATES: ReadonlySet<string> = new Set(['busy', 'background', 'attention']);

/** The fields this rule reads, which a layout session and a rack row both carry. */
export interface PauseFacts {
    state?: string;
    /** A rack row's `!live`. */
    dim?: boolean;
    paused?: boolean;
    open_work?: unknown;
    work_done?: { answer?: true } | null;
}

/** Nothing working, nothing asking (rules 2 and 3), whether or not this session is paused. */
export function is_quiet(entry: PauseFacts): boolean {
    if (entry.state !== undefined && WORKING_STATES.has(entry.state)) return false;
    return !entry.open_work && !entry.work_done?.answer;
}

/** A paused session that is quiet: what ranks a family past every other for the row budget. */
export function is_set_aside(entry: PauseFacts & { live?: boolean }): boolean {
    return entry.live !== false && entry.paused === true && is_quiet(entry);
}

/** Does this family (head first) belong in the PAUSED band? Rules 1 to 3. */
export function is_paused_family(members: readonly PauseFacts[]): boolean {
    const head = members[0];
    return head?.paused === true && head.dim !== true && members.every(is_quiet);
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
