import { z } from 'zod';
import type { RackSession } from '../engine/terminal/multi-terminal-layout.ts';
import { is_service_session } from '../engine/terminal/service-sessions.ts';
import { fnv1a } from '../utils/fnv1a.ts';
import { map_station, STATION_IDS } from './activity-stations.ts';

export const MAP_SAMPLE_LIMIT = 200;
const station = z.enum(STATION_IDS);
const entry = z.object({
    signature: z.number().int().min(0).max(0xffffffff),
    counts: z.partialRecord(station, z.number().int().nonnegative()),
    trail: z.array(z.object({ id: station, at: z.number().int().nonnegative().max(8.64e15) })).max(MAP_SAMPLE_LIMIT),
});
export type ActivityHistory = z.infer<typeof entry>;
export type Histories = Map<string, ActivityHistory>;

/** A rack launch has a stable id across renames. External tmux sessions have a birth time instead. */
export function activity_key(row: RackSession): string {
    return row.lineage?.id ?? `tmux:${row.created_at ?? ''}:${row.session}`;
}

/** Only the category and observation time enter the trail. A fingerprint lets a refresh
 * recognize the same snapshot without saving tool arguments, commands or file names. */
export function observe_activity(previous: ActivityHistory | undefined, row: RackSession, at: number): ActivityHistory {
    const signature = fnv1a(JSON.stringify([row.state, row.activity ?? null]));
    if (previous?.signature === signature) return previous;
    const counts = previous?.counts ?? {};
    const trail = previous?.trail ?? [];
    const id = map_station(row);
    if (!id) return { signature, counts, trail };
    return {
        signature,
        counts: { ...counts, [id]: (counts[id] ?? 0) + 1 },
        trail: [...trail.slice(1 - MAP_SAMPLE_LIMIT), { id, at }],
    };
}

/** Only a fresh, complete rack can tell us an agent has left. */
export function sample_rack(histories: Histories, rows: readonly RackSession[], at = Date.now()): void {
    const live = new Set<string>();
    for (const row of rows) {
        if (!row.live || is_service_session(row.session)) continue;
        const key = activity_key(row);
        live.add(key);
        const prior = histories.get(key);
        const next = observe_activity(prior, row, at);
        if (next !== prior) histories.set(key, next);
    }
    for (const key of histories.keys()) if (!live.has(key)) histories.delete(key);
}

const saved = z.record(z.string(), entry);
export function restore_histories(raw: string | null): Histories {
    if (raw) {
        try {
            const result = saved.safeParse(JSON.parse(raw));
            if (result.success) return new Map(Object.entries(result.data));
        } catch {
            /* Invalid tab data starts empty. */
        }
    }
    return new Map();
}
