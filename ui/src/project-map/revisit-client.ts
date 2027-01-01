/** The ops of /map that say which closed branches are worth another look (schemas/src/map-revisit.ts), and the words the page has for them. */
import type { z } from 'zod';
import {
    MAP_REVISIT_OPS,
    map_revisit_reply_schemas,
    map_revisit_request_schema,
    type MapRevisitFact,
    type MapRevisitNotice,
    type MapRevisitOp,
    type MapRevisitRequest,
} from '@tldrack/schemas/map-revisit.ts';
import { new_press } from '../utils/new-press.ts';
import { GROUP_WORDS } from './case-client.ts';
import { MapFailure, send_map } from './client.ts';

type Reply<O extends MapRevisitOp> = z.output<(typeof map_revisit_reply_schemas)[O]>;

async function revisit_call<R extends MapRevisitRequest>(asked: R, signal: AbortSignal): Promise<Reply<R['op']>> {
    const request = map_revisit_request_schema.safeParse(asked);
    if (!request.success) throw new MapFailure('invalid');
    const reply = map_revisit_reply_schemas[asked.op].safeParse(
        await send_map(request.data, MAP_REVISIT_OPS[asked.op] === 'operator', signal)
    );
    if (!reply.success) throw new MapFailure('fault');
    return reply.data as Reply<R['op']>;
}

/** Every notice of a project, the dismissed ones last. */
export async function read_revisits(project: string, signal: AbortSignal) {
    const reply = await revisit_call({ op: 'revisits', project }, signal);
    if (reply.project.id !== project) throw new MapFailure('fault');
    return reply;
}

/** Dismisses a notice or brings it back. The same wish sent again after a lost answer is the same press, so it is kept once. */
export function dismissal_sender() {
    let last: { said: string; press: string } | undefined;
    return async (project: string, { branch, key }: Pick<MapRevisitNotice, 'branch' | 'key'>, dismissed: boolean, signal: AbortSignal) => {
        const said = [project, branch.id, key, dismissed].join('/');
        if (last?.said !== said) last = { said, press: new_press() };
        const asked = { op: 'dismiss_revisit', press: last.press, project, branch: branch.id, key, dismissed } as const;
        const reply = await revisit_call(asked, signal);
        if (reply.branch !== branch.id || reply.dismissed !== dismissed) throw new MapFailure('fault');
        last = undefined;
        return reply;
    };
}

// ── Words ─────────────────────────────────────────────────────────────────────────────────────────────────────

export const CLOSED_WORDS: Record<MapRevisitNotice['branch']['state'], string> = {
    answered: 'Decided',
    settled: 'Settled',
    parked: 'Parked',
    declined: 'Declined',
};
export const RELEVANCE_WORDS: Record<MapRevisitNotice['order']['relevance'], string> = {
    link: 'A known link says so of this choice itself.',
    evidence: 'It is against what this choice rests on.',
    goal: 'It is against a case of the same goal. Nothing links it to this choice itself.',
};
export const CHECK_WORDS: Record<MapRevisitNotice['check']['kind'], string> = {
    compare: 'Read it again as it is now, against',
    repeat: 'Repeat it under these conditions',
    test: 'Run the check that was written down',
    weakest: 'Nobody wrote a check down. It has to cover',
};
export const TURN_WORDS: Record<MapRevisitNotice['turn'], string> = {
    replace: 'consider replacing it',
    reopen: 'consider reopening it',
};

/** One way by which a fact is against the branch. */
export function path_words({ by, title, reason }: MapRevisitFact['paths'][number]): string {
    const said = {
        link: 'A link to this choice',
        evidence: 'A link to what this choice rests on',
        case: `You read it as: ${GROUP_WORDS.contradicts.toLowerCase()} “${title}”`,
    }[by];
    return reason ? `${said} · ${reason}` : said;
}

/** What else the operator should know of a fact, or null. */
export function repeats_words({ repeats }: Pick<MapRevisitFact, 'repeats'>): string | null {
    if (!repeats) return null;
    return repeats === 1 ? '1 other record is of the same test.' : `${repeats} other records are of the same test.`;
}
