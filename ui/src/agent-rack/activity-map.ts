/** The rack samples LAST activity, not tool lifecycle events. Never invent completions,
 * durations, parallel calls or hook outcomes from it. Counts are observations since opening
 * this view; a repeated snapshot is not another call. TLDRack's renderer owns drawing (`activity-map-renderer.ts`).
 *
 * The ten stations, `TOOL_STATIONS`, `MCP_STATIONS` and the MCP tool-name pattern are adapted from
 * lot-map (https://github.com/alexeyw/lot-map at 2b48eb0deef33619f1b0efabc838024c44ac9ba5), which
 * earlier versions of TLDRack vendored whole. Those portions stay under its licence:
 *
 * MIT License
 *
 * Copyright (c) 2026 Aleksei Volodin
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */
import type { RackSession } from '../engine/terminal/multi-terminal-layout.ts';
import { is_service_session } from '../engine/terminal/service-sessions.ts';
import type { BoardSize } from './activity-map-layout.ts';
import { draw_activity_map, STATIONS, truncate } from './activity-map-renderer.ts';

export type StationId = 'agents' | 'browser' | 'files' | 'hooks' | 'memory' | 'model' | 'shell' | 'skills' | 'web' | 'you';

interface Board {
    counts: Partial<Record<StationId, number>>;
    /** The station of each observed change, oldest first. A station and nothing else: the rack
     * never learns how a call ended or how long it ran. */
    trail: StationId[];
    model?: string;
    context?: number;
}

const TOOL_STATIONS = new Map<string, StationId>([
    ['Agent', 'agents'], ['Workflow', 'agents'], ['SendMessage', 'agents'], ['TaskStop', 'agents'],
    ['Read', 'files'], ['Write', 'files'], ['Edit', 'files'], ['NotebookEdit', 'files'], ['Glob', 'files'], ['Grep', 'files'],
    ['ToolSearch', 'skills'], ['Skill', 'skills'], ['AskUserQuestion', 'you'], ['SendUserFile', 'you'],
    ['Artifact', 'web'], ['WebFetch', 'web'], ['WebSearch', 'web'],
]);

const MCP_STATIONS = new Map<string, StationId>([
    ['memory', 'memory'], ['claude-in-chrome', 'browser'], ['terminal', 'shell'],
    ['visualize', 'you'], ['plugin-authoring', 'skills'],
]);

/** A plugin's server is named `plugin_<plugin>_<server>` and a connector's `claude_ai_<name>`.
 * Either part may hold underscores, so a scoped name is tried whole and then by every tail. */
function mcp_station(server: string): StationId {
    if (server.startsWith('ccd_')) return 'you';
    const scoped = /^(?:plugin|claude_ai)_/.test(server);
    for (let name = server; ; name = name.slice(name.indexOf('_') + 1)) {
        const station = MCP_STATIONS.get(name);
        if (station) return station;
        if (!scoped || !name.includes('_')) return 'web';
    }
}

function tool_station(tool: string): StationId {
    const match = /^mcp__([^_].*?)__(.+)$/.exec(tool);
    return match ? mcp_station(match[1]) : TOOL_STATIONS.get(tool) ?? 'shell';
}

/** Format characters draw nothing and some reorder the text after them, so they go. A joiner
 * between two emoji stays: without it one glyph becomes several. */
const INVISIBLE = /[^\P{Cf}‍]|(?<![\p{Extended_Pictographic}\p{Emoji_Modifier}️])‍|‍(?!\p{Extended_Pictographic})/gu;
/** Controls, line and paragraph separators and unpaired surrogates each become one space. */
const BREAKS = /[\p{Cc}\p{Zl}\p{Zp}\p{Cs} ]+/gu;

function activity_label(value: string, limit: number): string {
    return truncate(value.replace(INVISIBLE, '').replace(BREAKS, ' ').trim(), limit);
}

export const MAP_SAMPLE_LIMIT = 40;

export interface ActivityMap {
    session: string;
    name: string;
    state: RackSession['state'];
    active: StationId | null;
    signature: string;
    board: Board;
    label: string;
}

export function map_station(row: RackSession): StationId | null {
    if (!row.live || is_service_session(row.session) || row.state === 'unknown') return null;
    if (row.state === 'attention' || row.state === 'done') return 'you';
    if (row.state !== 'busy') return null;
    const activity = row.activity;
    if (!activity) return 'model';
    const tool = activity.tool ?? '';
    if (/browser|playwright|cua/i.test(tool)) return 'browser';
    if (/spawn_agent|send_message|wait_agent|followup_task|^Task$/.test(tool)) return 'agents';
    if (/request_user_input/.test(tool)) return 'you';
    if (/apply_patch/.test(tool)) return 'files';
    if (activity.zone === 'codebase') return 'files';
    if (activity.zone === 'web' || activity.zone === 'aws') return 'web';
    return tool_station(tool);
}

export function observe_activity(previous: ActivityMap | null, row: RackSession): ActivityMap {
    const prior = previous?.session === row.session ? previous : null;
    const station = map_station(row);
    const label = !row.live ? 'Session ended'
        : row.state === 'attention' ? 'Waiting for you'
        : row.state === 'done' ? 'Reply ready'
        : row.state === 'free' ? 'Idle'
        : row.state === 'background' ? 'Background work'
        : row.state === 'unknown' ? 'Activity unavailable'
        : activity_label(row.activity?.tool ?? 'Working', 80);
    const signature = JSON.stringify([row.state, row.live, row.activity ?? null]);
    const board: Board = {
        trail: prior?.board.trail ?? [],
        counts: prior?.board.counts ?? {},
        ...(row.model_label ? { model: activity_label(row.model_label, 60) } : {}),
        ...(typeof row.context_left === 'number' && Number.isFinite(row.context_left)
            ? { context: 100 - Math.max(0, Math.min(100, row.context_left)) } : {}),
    };
    if (station && prior?.signature !== signature) {
        board.trail = [...board.trail, station].slice(-MAP_SAMPLE_LIMIT);
        board.counts = { ...board.counts, [station]: (board.counts[station] ?? 0) + 1 };
    }
    return { session: row.session, name: activity_label(row.auto_name || row.session, 80), state: row.state, active: station, signature, board, label };
}

export const ACTIVITY_LIMITS = [3, 4, 5] as const;
export type ActivityLimit = (typeof ACTIVITY_LIMITS)[number];

export function activity_limit(value: string | null): ActivityLimit {
    return ACTIVITY_LIMITS.find(limit => String(limit) === value) ?? 3;
}

// Ties follow the first observation. The current station never displaces a ranked one.
export function ranked_activity(map: ActivityMap, limit: ActivityLimit | 'all'): StationId[] {
    const counts = map.board.counts;
    const ranked = (Object.keys(counts) as StationId[]).sort((a, b) => (counts[b] ?? 0) - (counts[a] ?? 0));
    if (limit === 'all') return ranked.concat((Object.keys(STATIONS) as StationId[]).filter(id => !(id in counts)));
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
