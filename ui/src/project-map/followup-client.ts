/** The op of /map that follows an approved text back to its question (schemas/src/map-followup.ts), and the words the page has for it. */
import {
    map_followup_reply_schema,
    map_followup_request_schema,
    type MapBook,
    type MapCame,
    type MapTrail,
    type MapTrailLeft,
    type MapTrailName,
    type MapTrailStanding,
    type MapTrailState,
} from '@tldrack/schemas/map-followup.ts';
import { FINDINGS_PAGE } from '../config/pages.ts';
import { STATE_WORDS } from './case-client.ts';
import { MapFailure, send_map } from './client.ts';

export const trail_key = ({ question, proposal, version }: MapTrailName) => [question, proposal, version].join('/');

/** `follow`: without it the newest. */
export async function trace_followup(project: string, follow: MapTrailName | undefined, signal: AbortSignal) {
    const request = map_followup_request_schema.safeParse({ op: 'trace_followup', project, ...(follow && { follow }) });
    if (!request.success) throw new MapFailure('invalid');
    const reply = map_followup_reply_schema.safeParse(await send_map(request.data, true, signal));
    if (!reply.success || reply.data.project.id !== project) throw new MapFailure('fault');
    const { trail } = reply.data;
    if (follow && (!trail || trail_key({ ...trail.approval, question: trail.question }) !== trail_key(follow)))
        throw new MapFailure('fault');
    return reply.data;
}

// ── Words ─────────────────────────────────────────────────────────────────────────────────────────────────────

const ANSWERS: Record<MapTrailState, [title: string, why: string]> = {
    contested: ['Results disagree', 'You read results for this case and against it. Neither overrules the other.'],
    answered: ['You read a result', 'It answers the check you approved.'],
    lapsed: ['The answer no longer holds', 'What you read has changed since, or cannot be read now.'],
    unread: ['A result waits for you', 'Until you read it against the case, it answers nothing.'],
    other_case: ['You read it against another case', 'That is no answer to the case you approved this check for.'],
    untested: ['Work arrived, and nothing tested this', 'A merge or a result about something else is no answer.'],
    under_way: ['Work is under way', 'No result yet.'],
    no_result: ['Work ended without a result', 'The question is as open as it was.'],
    not_run: ['No run of this is known yet', 'An approved text starts nothing.'],
};
/** Where the question stands, and why. One side only says which side. */
export function answer_words({ answer, results }: Pick<MapTrail, 'answer' | 'results'>): [title: string, why: string] {
    const [title, why] = ANSWERS[answer.state];
    if (answer.state !== 'answered') return [title, why];
    const against = results.some(({ role, reading }) => role === 'answer' && !reading?.stale.length && reading?.verdict === 'contradicts');
    return [against ? 'The answer speaks against this case' : 'The answer supports this case', why];
}
export const sessions_words = (count: number) =>
    count === 1 ? 'One session stands behind it.' : count ? `${count} different sessions stand behind it.` : 'No session is named for it.';

/** What the work changed of the case, in one line. */
export function change_words({ was, now }: NonNullable<MapTrail['case']>): string {
    const [before, after] = [was && STATE_WORDS[was], STATE_WORDS[now]];
    if (before === null) return `${after} now, unknown at the approval`;
    return before === after ? `Still ${after.toLowerCase()}` : `${before} → ${after}`;
}

export const ROLE_WORDS: Record<MapCame['role'], string> = {
    answer: 'You read it',
    unread: 'Not read yet',
    other_case: 'Read against another case',
    delivery: 'Delivered, measured nothing',
    elsewhere: 'Does not cover this case',
    apart: 'Not known to come after your approval',
    lost: 'Cannot be read now',
};
export const STANDING_WORDS: Record<MapTrailStanding, string> = {
    exact: 'Proven by its id',
    suggested: 'Suggested, not confirmed',
    confirmed: 'Confirmed by you',
    rejected: 'You said it is not this',
};
export const BOOK_WORDS: Record<MapBook['state'], string> = {
    draft: 'draft waiting for your review',
    saved: 'in the saved playbook',
    superseded: 'a later version is without it',
    archived: 'the playbook is archived',
};
export const LEFT_WORDS: Record<MapTrailLeft, string> = {
    link: 'Did this work come of your text?',
    unread: 'Not read against the case',
    contrary: 'Speaks against the case',
    stale: 'Changed since you read it',
    lost: 'Cannot be read any more',
    delivery: 'Delivered without a measurement',
};

/** The page that a finding is on. A result opens in the map, and a review by its case. */
export const came_page = (ref: string) => (ref.startsWith('f-') ? `${FINDINGS_PAGE}#finding=${ref}` : null);
