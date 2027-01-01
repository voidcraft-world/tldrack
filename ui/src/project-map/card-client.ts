/** The ops of /map that are about cards (schemas/src/map-cards.ts), and the words the page has for how a card stands. */
import type { z } from 'zod';
import {
    MAP_CARD_OPS,
    map_card_replies,
    map_card_requests,
    type MapCardDoubt,
    type MapCardEnd,
    type MapCardWait,
} from '@tldrack/schemas/map-cards.ts';
import { map_digest_any_request_schema, map_digest_reply_schemas, type MapDigestRequest } from '@tldrack/schemas/map-digest.ts';
import { MAP_LINE_MAX, MAP_TEXT_MAX, type Result } from '@tldrack/schemas/project-map.ts';
import { is_local_access_blocked } from '../engine/terminal/local-network-gate.ts';
import { MapFailure, send_map } from './client.ts';
import type { Draft } from './idea-drafts.ts';

type Op = keyof typeof MAP_CARD_OPS;
type Asked<O extends Op> = Omit<z.input<(typeof map_card_requests)[O]>, 'op'>;
type Reply<O extends Op> = z.output<(typeof map_card_replies)[O]>;

export async function card_call<O extends Op>(op: O, asked: Asked<O>, signal: AbortSignal): Promise<Reply<O>> {
    const request = { op, ...asked };
    if (!map_card_requests[op].safeParse(request).success) throw new MapFailure('invalid');
    const reply = map_card_replies[op].safeParse(await send_map(request, MAP_CARD_OPS[op] === 'operator', signal));
    if (!reply.success || reply.data.project.id !== asked.project) throw new MapFailure('fault');
    return reply.data as Reply<O>;
}

type DigestReply<R extends MapDigestRequest> = z.output<(typeof map_digest_reply_schemas)[R['op']]>;

export async function digest_call<R extends MapDigestRequest>(request: R, signal: AbortSignal): Promise<DigestReply<R>> {
    if (!map_digest_any_request_schema.safeParse(request).success) throw new MapFailure('invalid');
    const reply = map_digest_reply_schemas[request.op].safeParse(await send_map(request, true, signal));
    if (!reply.success) throw new MapFailure('fault');
    const value = reply.data;
    if ('project' in value && (!('project' in request) || value.project.id !== request.project)) throw new MapFailure('fault');
    if ('card' in value && (request.op !== 'mark_seen' || value.card !== request.card)) throw new MapFailure('fault');
    if (request.op === 'digest_limit' && (!('limit' in value) || value.limit !== request.limit)) throw new MapFailure('fault');
    return value as DigestReply<R>;
}

/** A lost receipt leaves the opened result readable. A loss of access still clears it. */
export async function mark_seen(project: string, card: string, rev: number, signal: AbortSignal): Promise<boolean> {
    try {
        const saved = await digest_call({ op: 'mark_seen', project, card, rev }, signal);
        return saved.seen_at !== null;
    } catch (error) {
        if (is_local_access_blocked(error)) throw error;
        if (error instanceof MapFailure && !['full', 'fault', 'stale_rev', 'ahead'].includes(error.code)) throw error;
        return false;
    }
}

export const SETTLED: Record<MapCardEnd, string> = {
    report: 'Its step closed with a saved report.',
    merge: 'The pull request of its step was verified as merged.',
    turn: 'The turn that wrote it is over.',
};
export const WAITS: Record<MapCardWait, string> = {
    turn: 'Nothing shows yet that its turn is over.',
    step: 'The step it was for is still open.',
    unindexed: 'The session ledger does not have its turn yet.',
    ledger: 'The session ledger is unavailable, so nothing shows whether its turn is over.',
    open_pr: 'Its step closed while the pull request was still open.',
    other_commit: 'The commit that was merged is not the one this work was on.',
    unproven: 'Its step closed without a report or a merge that could be verified.',
    abandoned: 'Its step was abandoned.',
    unread: 'The run it belongs to cannot be read.',
    full: 'The map has no room to record what ended it.',
};
export const DOUBTS: Record<MapCardDoubt, string> = {
    changed: 'What settled this card has changed since.',
    removed: 'What settled this card is no longer there.',
    unreadable: 'What settled this card cannot be read now.',
};

/** A card's next decision as the start of an idea. A title is one short line, so a longer decision goes into the details whole. */
export function next_as_idea({ card }: Result): Draft['fields'] | undefined {
    const next = card?.next;
    if (!next) return undefined;
    const line = next.decision.replace(/\s+/g, ' ').trim();
    const long = line.length > MAP_LINE_MAX;
    const detail = [long && next.decision, next.changes && 'What would change: ' + next.changes, next.unless && 'Stop if: ' + next.unless];
    return {
        title: long ? line.slice(0, MAP_LINE_MAX - 1).trimEnd() + '…' : line,
        detail: detail.filter(Boolean).join('\n\n').slice(0, MAP_TEXT_MAX),
    };
}

/** The first or the last second of a day that a date field names, in the reader's own time. */
export function day_edge(date: string, end: boolean): number | null {
    if (!date) return null;
    const at = new Date(date + 'T00:00:00');
    if (end) at.setDate(at.getDate() + 1);
    return Number.isNaN(at.getTime()) ? null : Math.max(0, at.getTime() / 1000 - (end ? 1 : 0));
}
