/**
 * The ONE owner of `GET /plugin/coordinator/live` — the second agent source.
 *
 * `/snapshot` sees tmux sessions. A Claude process started in a plain terminal
 * window, or by a desktop app, or by another agent, never had one — and on many
 * machines that is the common case. The
 * coordinator plugin reads Claude Code's own pid index (`~/.claude/sessions/
 * <pid>.json`, pid-checked) and ships it here with the cwd `~`-collapsed, so the
 * harbor can put a lamp on the island a non-tmux agent is standing on.
 *
 * Alias-free and dep-injected exactly like `agent-rack/worktree-client.ts`, for
 * the same reason: bare `node --test` loads it. The bridge status port is the
 * caller's to supply; nothing here knows a number.
 */

import type { BaseUrl, FetchImpl } from '../../agent-rack/worktree-client.ts';
import { local_fetch } from './local-network-gate.ts';

/** The four states Claude Code writes; the plugin coerces anything else to
 *  `idle` and so does `parse_live_agents`, so the union is closed on both sides.
 *  `shell` = idle with background work running: owned by
 *  bridge/tldrack/agent_index.py — see § BACKGROUND WORK there. */
export type LiveAgentStatus = 'busy' | 'shell' | 'idle' | 'waiting';

export interface LiveAgent {
    pid: number;
    session_id: string;
    /** `~`-collapsed; null when the index entry carried no cwd. */
    cwd: string | null;
    status: LiveAgentStatus;
    /** The session's display name (`nameSource: auto` names are real names). */
    name: string | null;
    /** `interactive`, `print`, … — Claude Code's `kind`, or null. */
    kind: string | null;
    /** Unix SECONDS (the plugin normalises the index's epoch-ms). */
    updated_at: number | null;
}

/** Matches the 2.5 s budget every plugin GET on the status port gets: the
 *  route is ~20 small files plus `kill(pid, 0)` — never work. */
const LIVE_TIMEOUT_MS = 2500;

const LIVE_STATUSES: readonly LiveAgentStatus[] = ['busy', 'shell', 'idle', 'waiting'];

function as_status(value: unknown): LiveAgentStatus {
    return LIVE_STATUSES.includes(value as LiveAgentStatus) ? (value as LiveAgentStatus) : 'idle';
}

function string_or_null(value: unknown): string | null {
    return typeof value === 'string' && value !== '' ? value : null;
}

/**
 * The document → rows. Total over the shape: `null` only when `agents` is not
 * an array at all (the plugin is not the one we know); a row without a real pid
 * is dropped, because the pid IS the identity — everything else takes a null.
 */
export function parse_live_agents(body: unknown): LiveAgent[] | null {
    if (!body || typeof body !== 'object') return null;
    const agents = (body as Record<string, unknown>).agents;
    if (!Array.isArray(agents)) return null;
    const out: LiveAgent[] = [];
    for (const entry of agents) {
        if (!entry || typeof entry !== 'object') continue;
        const raw = entry as Record<string, unknown>;
        const pid = raw.pid;
        if (typeof pid !== 'number' || !Number.isInteger(pid) || pid <= 0) continue;
        const updated_at = raw.updated_at;
        out.push({
            pid,
            session_id: typeof raw.session_id === 'string' ? raw.session_id : '',
            cwd: string_or_null(raw.cwd),
            status: as_status(raw.status),
            name: string_or_null(raw.name),
            kind: string_or_null(raw.kind),
            updated_at: typeof updated_at === 'number' && Number.isFinite(updated_at)
                ? updated_at : null,
        });
    }
    return out;
}

/**
 * `GET /plugin/coordinator/live`, or `null` when the plugin is absent, predates
 * the route, or did not answer in time — and null means "tmux is the only agent
 * source", never "no agents". The harbor keeps drawing its tmux lamps.
 */
export async function fetch_live_agents(
    base_url: BaseUrl,
    fetch_impl: FetchImpl = (...args) => local_fetch(...args),
): Promise<LiveAgent[] | null> {
    try {
        const response = await fetch_impl(base_url('/plugin/coordinator/live'), {
            signal: AbortSignal.timeout(LIVE_TIMEOUT_MS),
        });
        if (!response.ok) return null;
        return parse_live_agents(await response.json());
    } catch {
        return null;
    }
}
