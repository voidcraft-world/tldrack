import { parse_session_rows, type SessionStatus } from '../engine/terminal/terminal-status-logic.ts';

/** A missing list preserves a page's last answer. A present, empty list clears it. */
export function snapshot_sessions(body: unknown): SessionStatus[] | null {
    const rows = (body as { sessions?: unknown } | null)?.sessions;
    return Array.isArray(rows) ? parse_session_rows(rows) : null;
}
