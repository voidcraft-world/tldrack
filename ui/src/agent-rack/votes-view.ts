/**
 * What the rack's Votes button and its panel say (`VotesSwitch.vue`), from what their owner holds (`votes-client.ts`). Pure, so
 * it runs under bare `node --test`.
 *
 * A voter that cannot run here (`unavailable`) has no row and is not named. What each one does stands in plain sight in its row,
 * whatever its switch says: one of them sends text off this machine. A figure from a failed read is never drawn (`stale`).
 */
import { VOTERS, type Voter, type VoterState } from '@tldrack/schemas/laya-review.ts';

import { format_bytes } from '../utils/format-bytes.ts';
import { VOTER_NAMES, type VotesView } from './votes-client.ts';

export const VOTES_INTRO = 'Extra votes for training. Laya still sets every mark.';
export const VOTES_STALE = 'The bridge did not answer just now. This is the last it said, without its figures.';

export interface VotesButton {
    /** `Votes off`, or the names of what is on. */
    label: string;
    /** `bad`: one that is on has stopped. */
    tone: 'off' | 'on' | 'bad';
    title: string;
    /** The differing turns to grade, when there are any. */
    count: { text: string; title: string } | null;
}

export interface VoterRow {
    voter: Voter;
    name: string;
    /** The switch, as the bridge last said it. */
    on: boolean;
    /** A press on it is on its way. */
    moving: boolean;
    what: string;
    tone: 'off' | 'on' | 'held' | 'bad';
    state: string;
    /** Which turns count; null while it is on and nobody has said since when. */
    counts: string | null;
    /** What waits, what it holds, what it did today: only what the bridge just said. */
    figures: string[];
}

type Shown = Exclude<VoterState, 'unavailable'>;

const WHAT: Readonly<Record<Voter, string>> = {
    kev: 'Runs on this Mac. Uses up to about 4.6 GB for a short time when a batch runs, nothing otherwise.',
    opus: 'Sends the end of each finished turn, Codex included, to Anthropic. Uses your Claude plan.',
};
const FULL_NAMES: Readonly<Record<Voter, string>> = { ...VOTER_NAMES, opus: 'Opus 5.6' };

/** Each state's colour and sentence. The bridge's own `why` follows the sentence when it sends one. */
const STATES: Readonly<Record<Shown, { tone: VoterRow['tone']; says: string }>> = {
    off: { tone: 'off', says: 'Off.' },
    waiting_for_batch: { tone: 'on', says: 'Saving turns up for the next batch.' },
    waiting_for_mac: { tone: 'held', says: 'A batch is ready and waits until this Mac has room.' },
    waiting_for_plan: { tone: 'held', says: 'A batch is ready and waits until your Claude plan has room.' },
    voting: { tone: 'on', says: 'Answering a batch now.' },
    failed: { tone: 'bad', says: 'Stopped. Turn it off and on to try again.' },
};
const OFF_MEANS: Readonly<Record<Voter, string>> = { kev: 'Nothing runs.', opus: 'Nothing is sent.' };
const MOVING: Readonly<Record<Voter, Readonly<Record<'on' | 'off', string>>>> = {
    kev: { on: 'Turning on.', off: 'Turning off. This waits until its memory is free.' },
    opus: { on: 'Turning on.', off: 'Turning off.' },
};
const FROM_THEN = 'Once on, only turns from then on count.';

function sentence(text: string): string {
    const trimmed = text.trim();
    return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

function counted(n: number, one: string, many = `${one}s`): string {
    return `${n} ${n === 1 ? one : many}`;
}

/** Past this the number says no more, and the header has little room. */
const COUNT_MAX = 99;

function count_of(ungraded: number | null): VotesButton['count'] {
    if (!ungraded) return null;
    const turns = ungraded === 1 ? '1 turn where the models disagree waits' : `${ungraded} turns where the models disagree wait`;
    return { text: ungraded > COUNT_MAX ? `${COUNT_MAX}+` : `${ungraded}`, title: `${turns} for your grade: open them in Laya Review` };
}

const is_on = (state: VoterState): boolean => state !== 'off' && state !== 'unavailable';

/** Null where neither voter can run: no button. */
export function votes_button({ voters, ungraded }: VotesView): VotesButton | null {
    if (VOTERS.every((voter) => voters[voter].state === 'unavailable')) return null;
    const on = VOTERS.filter((voter) => is_on(voters[voter].state));
    const stopped = on.filter((voter) => voters[voter].state === 'failed');
    const bad = stopped.length ? ` ${stopped.map((voter) => VOTER_NAMES[voter]).join(' and ')} stopped.` : '';
    return {
        label: on.length ? on.map((voter) => VOTER_NAMES[voter]).join(' + ') : 'Votes off',
        tone: stopped.length ? 'bad' : on.length ? 'on' : 'off',
        title: `${VOTES_INTRO}${bad} Press to see the switches.`,
        count: count_of(ungraded),
    };
}

/** `30 Dec, 14:05` in this browser's words; null for a stamp that does not read. */
function moment(at: string | null): string | null {
    const ms = at === null ? NaN : Date.parse(at);
    if (!Number.isFinite(ms)) return null;
    return new Date(ms).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}

function figures_of(voter: Voter, { voters, stale }: VotesView): string[] {
    if (stale) return [];
    const { waiting, dropped } = voters[voter];
    const found = [];
    if (waiting !== null) found.push(waiting === 0 ? 'No turn waits' : counted(waiting, 'turn waits', 'turns wait'));
    if (dropped) found.push(`${dropped} skipped: ${dropped === 1 ? 'its' : 'their'} text aged out`);
    if (voter === 'kev') {
        if (voters.kev.memory_bytes) found.push(`Holds ${format_bytes(voters.kev.memory_bytes)} of memory`);
    } else if (is_on(voters.opus.state) || voters.opus.calls_today) {
        found.push(`Today: ${counted(voters.opus.calls_today, 'call')}, ${counted(voters.opus.votes_today, 'turn')} answered`);
    }
    return found;
}

/** One row for each voter that can run here, Kev's first. */
export function voter_rows(view: VotesView): VoterRow[] {
    return VOTERS.flatMap((voter) => {
        const { state, why, since } = view.voters[voter];
        if (state === 'unavailable') return [];
        const asked = view.pressing[voter];
        const on = state !== 'off';
        const { tone, says } = STATES[state];
        const from = moment(since);
        const now = [says, !on && OFF_MEANS[voter], why && sentence(why)].filter(Boolean).join(' ');
        return {
            voter,
            name: FULL_NAMES[voter],
            on,
            moving: asked !== null,
            what: WHAT[voter],
            tone,
            state: asked === null ? now : MOVING[voter][asked ? 'on' : 'off'],
            counts: on ? from && `Only turns since ${from} count.` : FROM_THEN,
            figures: figures_of(voter, view),
        };
    });
}
