/** The ops of /map that say what shows the cases of a goal (schemas/src/map-cases.ts), and the words the page has for them. */
import type { z } from 'zod';
import {
    MAP_CASE_GROUPS,
    MAP_CASE_OPS,
    MAP_CASE_STATES,
    map_case_reply_schemas,
    map_case_request_schema,
    map_cases_error_schema,
    type MapCaseEvidence,
    type MapCaseGoal,
    type MapCaseGroup,
    type MapCaseNear,
    type MapCaseOp,
    type MapCaseRequest,
    type MapCaseRow,
    type MapCaseState,
    type MapCaseVerdict,
} from '@tldrack/schemas/map-cases.ts';
import type { MapCoverage } from '@tldrack/schemas/project-map.ts';
import { FINDINGS_PAGE } from '../config/pages.ts';
import { is_local_access_blocked } from '../engine/terminal/local-network-gate.ts';
import { new_press } from '../utils/new-press.ts';
import { MapFailure, send_map } from './client.ts';

type Reply<O extends MapCaseOp> = z.output<(typeof map_case_reply_schemas)[O]>;

async function case_call<R extends MapCaseRequest>(asked: R, signal: AbortSignal): Promise<Reply<R['op']>> {
    const request = map_case_request_schema.safeParse(asked);
    if (!request.success) throw new MapFailure('invalid');
    const body = await send_map(request.data, MAP_CASE_OPS[asked.op] === 'operator', signal, map_cases_error_schema);
    const reply = map_case_reply_schemas[asked.op].safeParse(body);
    if (!reply.success) throw new MapFailure('fault');
    return reply.data as Reply<R['op']>;
}

/** The moment that a page is at. Null is now. */
const at = (known_at: number | null) => (known_at === null ? {} : { known_at });

export async function read_cases(project: string, goal: string | null, known_at: number | null, signal: AbortSignal) {
    const reply = await case_call({ op: 'cases_at', project, ...(goal !== null && { goal }), ...at(known_at) }, signal);
    if (reply.project.id !== project || reply.as_of !== known_at || (goal !== null && reply.goal !== goal)) throw new MapFailure('fault');
    return reply;
}

/** One case of a goal, at the revision of the goal that the reader has before them. */
export interface CasePlace {
    project: string;
    goal: string;
    goal_rev: number;
    case: string;
}

export async function read_case_evidence(place: CasePlace, known_at: number | null, signal: AbortSignal) {
    const reply = await case_call({ op: 'case_evidence', ...place, ...at(known_at) }, signal);
    const same = reply.project.id === place.project && reply.goal === place.goal && reply.goal_rev === place.goal_rev;
    if (!same || reply.case.id !== place.case || reply.as_of !== known_at) throw new MapFailure('fault');
    return reply;
}

/** What the operator makes of one record. No `verdict` takes the last reading back. */
export interface CaseReading {
    ref: string;
    if_read: number;
    verdict: MapCaseVerdict | null;
    reason: string | null;
    conditions: string | null;
}

/** Sends a reading. The same reading sent again after a lost answer is the same press, so it is kept once. */
export function reading_sender() {
    let last: { said: string; press: string } | undefined;
    return async (place: CasePlace, reading: CaseReading, signal: AbortSignal) => {
        const said = JSON.stringify([place, reading]);
        if (last?.said !== said) last = { said, press: new_press() };
        const reply = await case_call({ op: 'read_case', press: last.press, ...place, ...reading }, signal);
        if (reply.case !== place.case || reply.ref !== reading.ref) throw new MapFailure('fault');
        last = undefined;
        return reply;
    };
}

/** Whether a failure takes the whole map away, and not only this part of it. */
export function is_map_lost(error: unknown): boolean {
    const codes = ['off', 'unsupported', 'unknown_project', 'unplaced', 'no_session', 'not_operator'];
    return is_local_access_blocked(error) || (error instanceof MapFailure && codes.includes(error.code));
}

// ── Words ─────────────────────────────────────────────────────────────────────────────────────────────────────

export const STATE_WORDS: Record<MapCaseState, string> = {
    supported: 'Supported',
    contradicted: 'Contradicted',
    unmeasured: 'Unmeasured',
    unavailable: 'Unavailable',
    excluded: 'Excluded',
};
export const GROUP_WORDS: Record<MapCaseGroup, string> = {
    supports: 'Supports',
    contradicts: 'Contradicts',
    elsewhere: 'Does not cover',
    unavailable: 'Unavailable',
    unread: 'Not read yet',
};
export const NEAR_WORDS: Record<MapCaseNear, string> = {
    contradicts: 'a link says it contradicts a record that was read here',
    decision: 'it is work on a decision of this goal',
    plan: 'it is work on a plan of this goal',
    feature: 'it is work in a feature of this goal',
};
export const STALE_WORDS = {
    case: 'The case was reworded after this was read.',
    record: 'The record or its source changed after this was read.',
    replaced: 'Another result replaced this one.',
} as const;

/** What a goal's cases come to, as counts of cases. */
export function tally_words({ of, tally }: MapCaseGoal): string {
    const parts = MAP_CASE_STATES.filter((state) => tally[state] > 0).map((state) => `${tally[state]} ${STATE_WORDS[state].toLowerCase()}`);
    return [`${of} ${of === 1 ? 'case' : 'cases'} to prove`, ...parts].join(' · ');
}

export function coverage_words({ state, reason }: MapCoverage): string {
    return [state, reason?.replaceAll('_', ' ')].filter(Boolean).join(' · ');
}

export const case_words = ({ title, conditions }: Pick<MapCaseRow, 'title' | 'conditions'>) =>
    conditions ? `${title} · ${conditions}` : title;

/** What a cell says to somebody who does not see its row and its column. */
export function cell_label(row: MapCaseRow, group: MapCaseGroup): string {
    const count = row.counts[group];
    return `${GROUP_WORDS[group]}: ${count} ${count === 1 ? 'record' : 'records'}. ${case_words(row)}. ${STATE_WORDS[row.state]}.`;
}

/** The page that a finding or a review is on. Anything else opens in the map. */
export function owner_page({ owner, kind }: Pick<MapCaseEvidence, 'owner' | 'kind'>): string | null {
    return owner === null ? null : `${FINDINGS_PAGE}#${kind}=${owner}`;
}

/** Where a key takes the focus from a cell, or null for a key that is not of the table. */
export function grid_move(key: string, [row, column]: [number, number], rows: number, whole = false): [number, number] | null {
    const last = MAP_CASE_GROUPS.length - 1;
    const clamp = (value: number, most: number) => Math.min(Math.max(value, 0), most);
    switch (key) {
        case 'ArrowUp':
            return [clamp(row - 1, rows - 1), column];
        case 'ArrowDown':
            return [clamp(row + 1, rows - 1), column];
        case 'ArrowLeft':
            return [row, clamp(column - 1, last)];
        case 'ArrowRight':
            return [row, clamp(column + 1, last)];
        case 'Home':
            return [whole ? 0 : row, 0];
        case 'End':
            return [whole ? rows - 1 : row, last];
        default:
            return null;
    }
}
