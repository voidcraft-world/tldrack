/** The rack samples LAST activity, not tool lifecycle events. Never invent completions,
 * durations, parallel calls or hook outcomes from it. A repeated snapshot is not another call.
 * Session history is owned by activity-history.ts. TLDRack's renderer owns drawing (`activity-map-renderer.ts`).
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

export const STATION_IDS = ['agents', 'browser', 'files', 'hooks', 'memory', 'model', 'shell', 'skills', 'web', 'you'] as const;
export type StationId = (typeof STATION_IDS)[number];

const TOOL_STATIONS = new Map<string, StationId>([
    ['Agent', 'agents'],
    ['Workflow', 'agents'],
    ['SendMessage', 'agents'],
    ['TaskStop', 'agents'],
    ['Read', 'files'],
    ['Write', 'files'],
    ['Edit', 'files'],
    ['NotebookEdit', 'files'],
    ['Glob', 'files'],
    ['Grep', 'files'],
    ['ToolSearch', 'skills'],
    ['Skill', 'skills'],
    ['AskUserQuestion', 'you'],
    ['SendUserFile', 'you'],
    ['Artifact', 'web'],
    ['WebFetch', 'web'],
    ['WebSearch', 'web'],
]);

const MCP_STATIONS = new Map<string, StationId>([
    ['memory', 'memory'],
    ['claude-in-chrome', 'browser'],
    ['terminal', 'shell'],
    ['visualize', 'you'],
    ['plugin-authoring', 'skills'],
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
    return match ? mcp_station(match[1]) : (TOOL_STATIONS.get(tool) ?? 'shell');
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
