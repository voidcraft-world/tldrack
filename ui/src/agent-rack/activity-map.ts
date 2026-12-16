import type { RackSession } from '../engine/terminal/multi-terminal-layout.ts';
import { map_station, type StationId } from './activity-stations.ts';
import type { ActivityHistory } from './activity-history.ts';
import type { BoardSize } from './activity-map-layout.ts';
import { draw_activity_map, STATIONS, truncate } from './activity-map-renderer.ts';
export type { StationId } from './activity-stations.ts';

interface Board extends ActivityHistory {
    model?: string;
    context?: number;
}

/** Format characters draw nothing and some reorder the text after them, so they go. A joiner
 * between two emoji stays: without it one glyph becomes several. */
const INVISIBLE = /[^\P{Cf}‍]|(?<![\p{Extended_Pictographic}\p{Emoji_Modifier}️])‍|‍(?!\p{Extended_Pictographic})/gu;
/** Controls, line and paragraph separators and unpaired surrogates each become one space. */
const BREAKS = /[\p{Cc}\p{Zl}\p{Zp}\p{Cs} ]+/gu;

function activity_label(value: string, limit: number): string {
    return truncate(value.replace(INVISIBLE, '').replace(BREAKS, ' ').trim(), limit);
}

export interface ActivityMap {
    session: string;
    name: string;
    state: RackSession['state'];
    active: StationId | null;
    board: Board;
    label: string;
}

export function activity_map(history: ActivityHistory, row: RackSession): ActivityMap {
    const station = map_station(row);
    const label = !row.live
        ? 'Session ended'
        : row.state === 'attention'
          ? 'Waiting for you'
          : row.state === 'done'
            ? 'Reply ready'
            : row.state === 'free'
              ? 'Idle'
              : row.state === 'background'
                ? 'Background work'
                : row.state === 'unknown'
                  ? 'Activity unavailable'
                  : activity_label(row.activity?.tool ?? 'Working', 80);
    const board: Board = {
        ...history,
        ...(row.model_label ? { model: activity_label(row.model_label, 60) } : {}),
        ...(typeof row.context_left === 'number' && Number.isFinite(row.context_left)
            ? { context: 100 - Math.max(0, Math.min(100, row.context_left)) }
            : {}),
    };
    return {
        session: row.session,
        name: activity_label(row.auto_name || row.session, 80),
        state: row.state,
        active: station,
        board,
        label,
    };
}

export const ACTIVITY_LIMITS = [3, 4, 5] as const;
export type ActivityLimit = (typeof ACTIVITY_LIMITS)[number];

export function activity_limit(value: string | null): ActivityLimit {
    return ACTIVITY_LIMITS.find((limit) => String(limit) === value) ?? 3;
}

// Ties follow the first observation. The current station never displaces a ranked one.
export function ranked_activity(map: ActivityMap, limit: ActivityLimit | 'all'): StationId[] {
    const counts = map.board.counts;
    const ranked = (Object.keys(counts) as StationId[]).sort((a, b) => (counts[b] ?? 0) - (counts[a] ?? 0));
    if (limit === 'all') return ranked.concat((Object.keys(STATIONS) as StationId[]).filter((id) => !(id in counts)));
    const rows = ranked.slice(0, limit);
    if (map.active && !rows.includes(map.active)) rows.push(map.active);
    return rows;
}

/** A stale sample keeps its history but cannot claim a current tool, even in the full map. */
export function activity_view(map: ActivityMap, stale: boolean): ActivityMap {
    return stale ? { ...map, state: 'unknown', active: null, label: 'Waiting for fresh data' } : map;
}

/** Only file tools with a basename detail (bridge/tldrack/activity.py) add a target.
 * Commands, prompts and search terms stay out of this view. */
export function activity_target(agent: RackSession): string {
    const activity = agent.activity;
    if (agent.state !== 'busy' || !activity?.detail || !activity.tool) return '';
    if (!/^(Read|Write|Edit|NotebookEdit)$/.test(activity.tool)) return '';
    const prefix = activity.tool.toLowerCase() + ': ';
    if (!activity.detail.startsWith(prefix)) return '';
    const name = activity.detail.slice(prefix.length);
    return /[/\\]/.test(name) ? '' : activity_label(name, 80);
}

/** Render as an image document, never executable inline markup. SMIL is removed while stale,
 * idle or reduced-motion; no background animation timer is needed in either surface.
 * An unpaired surrogate becomes U+FFFD first: `encodeURIComponent` throws on one, and a session
 * name the label cleaner emptied falls back to the raw session id. */
export function activity_map_image(map: ActivityMap, _now: number, animate: boolean, size?: BoardSize): string {
    const svg = draw_activity_map(map, animate, size).replace(/\p{Cs}/gu, '�');
    return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}
