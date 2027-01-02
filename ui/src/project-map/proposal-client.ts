/** The ops of /map that make one follow-up a text to hand on (schemas/src/map-proposals.ts), and the words the page has for them. */
import type { z } from 'zod';
import {
    MAP_PROPOSAL_OPS,
    map_proposal_reply_schemas,
    map_proposal_request_schema,
    map_proposals_error_schema,
    type MapProposal,
    type MapProposalBroken,
    type MapProposalEvidence,
    type MapProposalOp,
    type MapProposalRequest,
    type MapQuestionRef,
    type MapTargetRef,
    type MapTextBlocked,
} from '@tldrack/schemas/map-proposals.ts';
import { proposal_drafts as typed } from './idea-drafts.ts';
import { new_press } from '../utils/new-press.ts';
import { MapFailure, send_map } from './client.ts';

type Reply<O extends MapProposalOp> = z.output<(typeof map_proposal_reply_schemas)[O]>;

async function proposal_call<R extends MapProposalRequest>(asked: R, signal: AbortSignal): Promise<Reply<R['op']>> {
    const request = map_proposal_request_schema.safeParse(asked);
    if (!request.success) throw new MapFailure('invalid');
    const body = await send_map(request.data, MAP_PROPOSAL_OPS[asked.op] === 'operator', signal, map_proposals_error_schema);
    const reply = map_proposal_reply_schemas[asked.op].safeParse(body);
    if (!reply.success) throw new MapFailure('fault');
    return reply.data as Reply<R['op']>;
}

/** Why a press was refused. Null: nobody knows whether it landed. */
export const refused_as = (error: unknown) => (error instanceof MapFailure && error.code !== 'fault' ? error.code : null);

/** What one proposal is of. */
export interface ProposalPlace {
    project: string;
    goal: string;
    question: MapQuestionRef;
    target: MapTargetRef | null;
}
const same_target = (one: MapTargetRef | null, other: MapTargetRef | null) => one?.plan === other?.plan && one?.step === other?.step;
function is_of(place: ProposalPlace, said: MapProposal) {
    const { id, kind, ref } = place.question;
    const { question } = said;
    const same = question.id === id && question.kind === kind && question.ref === ref;
    return same && said.goal === place.goal && same_target(said.target, place.target);
}

/** `text`: the operator's. Without it the draft is looked at. */
export async function preview_followup(place: ProposalPlace, text: string | undefined, signal: AbortSignal) {
    const reply = await proposal_call({ op: 'preview_followup', ...place, ...(text !== undefined && { text }) }, signal);
    const same = reply.project.id === place.project && reply.goal.id === place.goal && same_target(reply.target, place.target);
    if (!same || reply.question.id !== place.question.id || (text !== undefined && reply.text.now !== text)) throw new MapFailure('fault');
    return reply;
}

export async function read_proposals(project: string, signal: AbortSignal) {
    const reply = await proposal_call({ op: 'proposals', project }, signal);
    if (reply.project.id !== project) throw new MapFailure('fault');
    return reply;
}

/** Approves a reviewed text, or declines one. The same wish sent again after a lost answer is the same press, so it is kept once. */
export function decision_sender() {
    let last: { said: string; press: string } | undefined;
    return async (place: ProposalPlace, wish: { key: string; text: string } | { if_version: number }, signal: AbortSignal) => {
        const said = JSON.stringify([place, wish]);
        if (last?.said !== said) last = { said, press: new_press() };
        const { press } = last;
        const asked =
            'key' in wish
                ? { op: 'approve_text' as const, press, ...place, ...wish }
                : { op: 'decline_text' as const, press, ...place, ...wish };
        const reply = await proposal_call(asked, signal);
        if (!is_of(place, reply.proposal) || reply.proposal.act !== ('key' in wish ? 'approve' : 'decline')) throw new MapFailure('fault');
        last = undefined;
        return reply;
    };
}

// ── What was typed ────────────────────────────────────────────────────────────────────────────────────────────

/** Words that were typed for a question and not approved, for as long as the page is open: a saved reading draws the checks anew. */
const typed_key = ({ project, goal, question }: Omit<ProposalPlace, 'target'>) => [project, goal, ...Object.values(question)].join('/');
export const typed_text = (place: Omit<ProposalPlace, 'target'>) => typed.get(typed_key(place));
export function keep_typed(place: Omit<ProposalPlace, 'target'>, text: string | undefined) {
    if (text === undefined) typed.delete(typed_key(place));
    else typed.set(typed_key(place), text);
}

/** What changed between two texts, by line: what both begin and end with stays, and between that is what went and what came. */
export function changed_lines(before: string | null, after: string): Array<{ mark: ' ' | '−' | '+'; line: string }> {
    const [old, now] = [before === null ? [] : before.split('\n'), after.split('\n')];
    let head = 0;
    while (head < old.length && head < now.length && old[head] === now[head]) head++;
    let tail = 0;
    while (tail < old.length - head && tail < now.length - head && old.at(-1 - tail) === now.at(-1 - tail)) tail++;
    const as = (mark: ' ' | '−' | '+') => (line: string) => ({ mark, line });
    return [
        ...now.slice(0, head).map(as(' ')),
        ...old.slice(head, old.length - tail).map(as('−')),
        ...now.slice(head, now.length - tail).map(as('+')),
        ...now.slice(now.length - tail).map(as(' ')),
    ];
}

// ── Words ─────────────────────────────────────────────────────────────────────────────────────────────────────

export const STAYS_WORDS = {
    access: 'a worker may not see it now',
    secret: 'it holds a secret or a path of this machine',
    tracking: 'it names an id that means nothing outside this rack',
    lesson: 'it repeats a lesson, and a step that is told one cannot be compared',
} as const;
export const BLOCKED_WORDS: Record<MapTextBlocked, string> = {
    secret: 'It holds a secret or a path of this machine. Take that out.',
    tracking: 'It names an id that means nothing outside this rack. Name the source in words.',
    lesson: 'It repeats a lesson of this project. A step that is told one cannot be compared.',
    private: 'It quotes something that no worker may see now. Say it in your own words.',
    long: 'It is longer than there is room for. Shorten it.',
    there: 'The step says this already.',
};
export const BROKEN_WORDS: Record<MapProposalBroken, string> = {
    superseded: 'a later version replaced it',
    goal: 'the goal changed or is not active',
    question: 'the question is no longer asked in these words',
    evidence: 'the evidence reads otherwise now',
    access: 'a worker may no longer see what it is made of',
    target: 'the plan step changed or is over',
    lesson: 'it repeats a lesson now',
    purged: 'a source was removed, and the words with it',
};
export const SIDE_WORDS: Record<MapProposalEvidence['side'], string> = { against: 'Against', for: 'For', asks: 'What asks' };
export const independent_words = (count: number) =>
    count === 0
        ? 'No other session measured this. The suggestion has only its own side to go by.'
        : `${count} other ${count === 1 ? 'session' : 'sessions'} did work that you read against this case.`;
/** Whether an approved text can be carried on now. */
export const holds_words = ({ broken, there }: Pick<MapProposal, 'broken' | 'there'>) =>
    there
        ? 'Its step has this note.'
        : broken.length
          ? `No longer holds: ${broken.map((why) => BROKEN_WORDS[why]).join(', ')}.`
          : 'Still holds.';
