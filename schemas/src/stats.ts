/**
 * `GET /stats?days=N`: what TLDRack itself uses, beside what the operator's sessions cost and how often Laya was asked.
 *
 * - **Two kinds of model use, never added up.** `calls` are the ones the bridge makes for itself: a session's name, a
 *   review, a branch brief. `sessions` is what the agents on the rack cost, which is the operator's own work.
 * - **`list_usd` is not a charge.** It is the list-price equivalent the CLI reports, and these calls run on a
 *   subscription. Null: no call of that row reported one.
 * - **A failed call** ended with no usable answer. Its usage may be unknown, so its tokens can read low.
 * - **`laya` null** is "nobody can say": the plugin is not mounted, or predates the count. An empty list is no calls.
 * - **CPU is percent of ONE core**, so a part can pass 100. The agents are not in it, nor is the browser that draws the
 *   page: what is counted, and how, is owned by `bridge/tldrack/rack_load.py` — see the note there.
 * - A **day** is the bridge's local calendar date. `at` is seconds since the epoch, at the start of a step.
 *
 * Every list is oldest first. A day, hour or part that nothing was recorded for is absent, never a zero.
 */
import { z } from 'zod';

export const STATS_ROUTE = '/stats';
export const STATS_DAYS_MAX = 90;

/** Who made a model call, in the order the page stacks them: a feature keeps its colour whatever else is drawn. */
export const STATS_FEATURES = ['names', 'reviews', 'lessons', 'briefs', 'ranking', 'agents', 'votes'] as const;
/** The rack's own processes. */
export const STATS_PARTS = ['bridge', 'terminal', 'laya', 'helpers'] as const;

const day_schema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
const count_schema = z.number().int().nonnegative();
const usd_schema = z.number().nonnegative();
const window_schema = z.object({ used_percentage: z.number(), resets_at: z.number() });

export const stats_call_schema = z.object({
    day: day_schema,
    feature: z.enum(STATS_FEATURES),
    profile: z.string(),
    model: z.string(),
    calls: count_schema,
    failed: count_schema,
    input_tokens: count_schema,
    output_tokens: count_schema,
    list_usd: usd_schema.nullable(),
    ms: count_schema,
});
export type StatsCall = z.infer<typeof stats_call_schema>;

export const stats_laya_schema = z.object({ day: day_schema, surface: z.string(), calls: count_schema, ms: count_schema });
export type StatsLaya = z.infer<typeof stats_laya_schema>;

export const stats_point_schema = z.object({
    at: z.number(),
    part: z.enum(STATS_PARTS),
    cpu_percent: z.number().nonnegative().nullable(),
    rss_bytes: count_schema,
    rss_max_bytes: count_schema,
});
export type StatsPoint = z.infer<typeof stats_point_schema>;

export const stats_part_schema = z.object({
    part: z.enum(STATS_PARTS),
    cpu_percent: z.number().nonnegative().nullable(),
    rss_bytes: count_schema,
    processes: count_schema,
});

export const stats_account_schema = z.object({
    id: z.string(),
    label: z.string(),
    kind: z.string(),
    usage: z
        .object({ five_hour: window_schema.optional(), seven_day: window_schema.optional(), age_seconds: z.number().optional() })
        .nullable(),
});
export type StatsAccount = z.infer<typeof stats_account_schema>;

export const stats_schema = z.object({
    days: count_schema.min(1).max(STATS_DAYS_MAX),
    first_day: day_schema,
    today: day_schema,
    /** When the oldest row still kept was recorded; null before the first. */
    since: z.number().nullable(),
    /** The operator's `rack_stats` switch. Off: nothing new is recorded, and what was stays readable. */
    recording: z.boolean(),
    /** The model family that names sessions, or null while the namer is off. */
    namer: z.string().nullable(),
    accounts: z.array(stats_account_schema),
    calls: z.array(stats_call_schema),
    sessions: z.array(z.object({ day: day_schema, list_usd: usd_schema })),
    laya: z.array(stats_laya_schema).nullable(),
    load: z.object({
        /** The last full minute; null while recording is off and in the first minute after a start. */
        now: z.object({ at: z.number(), parts: z.array(stats_part_schema) }).nullable(),
        /** Seconds in one step of `points`: an hour, or a day over a long range. */
        step: count_schema,
        points: z.array(stats_point_schema),
        cores: count_schema.nullable(),
        memory_bytes: count_schema.nullable(),
    }),
});
export type Stats = z.infer<typeof stats_schema>;
