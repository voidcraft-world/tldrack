/**
 * The operator's pause: a session set aside to come back to later.
 *
 * What a pause is, how it ends and what a rename, a close and a reopen do to it: owned by
 * `bridge/tldrack/pauses.py` — see the note there. Which band a paused family is drawn in:
 * `engine/terminal/paused-sessions.ts`.
 *
 * This file is the page's half: the one call (`POST /session-pause`), the value that carries the
 * wish across a transport (`RackAction` `'pause'`), and the choices the ⏸ menu offers. A host that
 * embeds the rack serves the action with `parse_pause_value` and `set_pause`.
 */
import { local_fetch } from '../engine/terminal/local-network-gate.ts';

const PAUSE_TIMEOUT_MS = 6000;
const DAY_SECONDS = 86_400;

/** The ⏸ menu, in order. `days: null` holds until the operator resumes it, the default and first. */
export const PAUSE_CHOICES: readonly { key: string; label: string; days: number | null }[] = [
    { key: 'hold', label: 'Until I resume it', days: null },
    { key: '1d', label: 'For a day', days: 1 },
    { key: '3d', label: 'For 3 days', days: 3 },
    { key: '7d', label: 'For a week', days: 7 },
];

/** What a `'pause'` action asks for: resume, or pause with an optional end (epoch seconds). */
export type PauseWish = { paused: false } | { paused: true; until: number | null };

/** The `'pause'` action's `value`: `off`, or a choice's key. A state, never a toggle, so a press
 *  delivered twice (a retry, two windows) lands on the same answer. The end is worked out where the
 *  call is made (`parse_pause_value`), from the clock of the machine that makes it. */
export function pause_value(choice: string | null): string {
    return choice ?? 'off';
}

/** The wish a `'pause'` action carries, or null for anything else: the value crossed a transport. */
export function parse_pause_value(value: unknown, now_ms: number = Date.now()): PauseWish | null {
    if (value === 'off') return { paused: false };
    const choice = PAUSE_CHOICES.find((option) => option.key === value);
    if (!choice) return null;
    return { paused: true, until: choice.days === null ? null : Math.round(now_ms / 1000) + choice.days * DAY_SECONDS };
}

/** The rows these tests read: a row's kind and its pause. */
interface PauseRow {
    kind?: string;
    paused?: boolean;
}

/** Does this bridge keep pauses? Its rows say so (`paused` present); an older bridge's do not. */
export function pause_known(row: PauseRow): row is PauseRow & { paused: boolean } {
    return row.paused !== undefined;
}

/** The ⏸ button's tooltip and accessible name. */
export function pause_button_title(paused: boolean): string {
    return paused
        ? 'Paused: set aside in the PAUSED band. Press to resume it'
        : 'Pause this session: set it aside until you come back to it';
}

/** True when the bridge answered 200. An older bridge answers 404 and nothing changes; the next
 *  snapshot repaints the row truthfully either way. Never throws. */
export async function set_pause(url: (path: string) => string, session: string, wish: PauseWish): Promise<boolean> {
    try {
        const res = await local_fetch(url('/session-pause'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session, ...wish }),
            signal: AbortSignal.timeout(PAUSE_TIMEOUT_MS),
        });
        return res.ok;
    } catch {
        return false;
    }
}
