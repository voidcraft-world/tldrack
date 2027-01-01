import {
    MAP_TIMELINE_OPS,
    map_timeline_reply_schema,
    map_timeline_request_schema,
    type Moment,
    type TimelineReply,
    type TimelineRequest,
} from '@tldrack/schemas/map-timeline.ts';
import { MapFailure, send_map } from './client.ts';
import { same_selection } from './selection.ts';

// Identical timestamps are one inclusive stop. Keep only times when scrubbing backwards.
export function stops(events: Moment[]): number[] {
    const merges = events.filter(({ source }) => source.kind === 'merge' && source.proof && source.at !== null);
    const dates = (merges.length ? merges : events).flatMap(({ source }) => (source.at === null ? [] : [source.at]));
    return [...new Set(dates)].sort((a, b) => a - b);
}

export function local_day(seconds: number): string {
    const day = new Date(seconds * 1000);
    return new Date(day.getTime() - day.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

export function end_of_day(day: string, now: number): number | null {
    if (!day) return null;
    const date = new Date(day + 'T23:59:59');
    if (!Number.isFinite(date.getTime()) || local_day(date.getTime() / 1000) !== day) throw new MapFailure('invalid');
    return Math.min(now, date.getTime() / 1000);
}

async function read_cut(request: TimelineRequest, signal: AbortSignal): Promise<TimelineReply> {
    const parsed = map_timeline_request_schema.safeParse(request);
    if (!parsed.success) throw new MapFailure('invalid');
    const result = map_timeline_reply_schema.safeParse(await send_map(parsed.data, MAP_TIMELINE_OPS.timeline_at === 'operator', signal));
    if (!result.success) throw new MapFailure('fault');
    const { selection } = result.data;
    if (
        !same_selection(selection, request) ||
        selection.cutoff !== request.cutoff ||
        selection.feature !== request.feature ||
        selection.file !== request.file
    )
        throw new MapFailure('fault');
    return result.data;
}

export function timeline_reader(read = read_cut) {
    let pending: AbortController | undefined;
    function cancel() {
        pending?.abort();
    }
    async function load(request: TimelineRequest): Promise<TimelineReply | undefined> {
        cancel();
        pending = new AbortController();
        const { signal } = pending;
        try {
            const reply = await read(request, signal);
            if (!signal.aborted) return reply;
        } catch (error) {
            if (!signal.aborted) throw error;
        }
    }
    return { load, cancel };
}
