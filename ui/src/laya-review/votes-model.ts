/**
 * MODELS DISAGREE: what the review page says of each turn, of the score and of an empty list. Pure, so it runs under bare
 * `node --test`; `LayaVotesList.vue` owns only the fetches and the DOM. What is compared, what counts, the order, the agreed
 * sample and the score itself: owned by plugins/laya/laya_bridge/votes.py — see the note there.
 *
 * THE CHECKMARK IS ALL THAT IS SHOWN of an answer: ✅ or "not ✅", never a ⚠️, for which no extra voter has a tested cut. A voter
 * that has not answered yet is "waiting", and one that was off when the turn finished is "not asked". Neither is an agreement.
 *
 * AN AGREED TURN IS NAMED ONLY AFTER ITS GRADE. The list mixes in a few turns where all gave the same answer. Ungraded, such a
 * row is drawn like every other, in the same words and colours and under the same heading; `vote_result` says what it was once
 * it has a grade.
 */
import { VOTERS, type Voter, type VotesRow, type VotesScore, type VotesStatusResult } from '@tldrack/schemas/laya-review.ts';

import { WORK_DONE_EMOJI } from '../config/terminal-status-flags.ts';
import { operator_verdict, verdict_chip, type RecentVerdict } from './recent-model.ts';

const NAMES = { laya: 'Laya', kev: 'Kev', opus: 'Opus' } as const;
type Who = keyof typeof NAMES;
type Answers = Pick<VotesRow, 'laya_checked' | 'kev' | 'opus' | 'waiting' | 'p' | 'done_threshold'>;
export type Voters = VotesStatusResult['voters'];

const YES = WORK_DONE_EMOJI.done;

export interface ShownAnswer {
    who: (typeof NAMES)[Who];
    text: string;
    title: string;
}

function said(who: Who, checked: boolean, p: number, cut: number | null): ShownAnswer {
    const rule = cut === null ? `it had no ${YES} cut then` : `${YES} is under ${cut.toFixed(2)}`;
    const means = checked ? 'the work is done' : 'not surely done';
    return {
        who: NAMES[who],
        text: checked ? YES : `not ${YES}`,
        title: `${NAMES[who]}: ${means} · open-work score ${p.toFixed(3)}, ${rule}`,
    };
}

/** Every answer, always in this order. A voter that cannot run here is left out of a turn it has no answer on. */
export function all_answers(row: Answers, voters: Voters): ShownAnswer[] {
    const extra = VOTERS.flatMap((voter: Voter): ShownAnswer[] => {
        const answer = row[voter];
        const who = NAMES[voter];
        if (answer) return [said(voter, answer.checked, answer.p, answer.cut)];
        if (row.waiting.includes(voter)) return [{ who, text: 'waiting', title: `${who} has not answered this turn yet` }];
        if (voters?.[voter].state === 'unavailable') return [];
        return [{ who, text: 'not asked', title: `${who} was off when this turn finished, or is off now` }];
    });
    return [said('laya', row.laya_checked, row.p, row.done_threshold), ...extra];
}

/** What the grade made of the answers there are; null while the turn has none. */
export function vote_result(row: Pick<VotesRow, 'laya_checked' | 'kev' | 'opus' | 'operator'>): string | null {
    if (operator_verdict(row) === null) return null;
    const answers: [Who, boolean][] = [['laya', row.laya_checked]];
    for (const voter of VOTERS) {
        const answer = row[voter];
        if (answer) answers.push([voter, answer.checked]);
    }
    const agreed = answers.every(([, checked]) => checked === row.laya_checked);
    const every = answers.length === 2 ? 'both' : 'all';
    const is_open = row.operator?.open;
    if (typeof is_open !== 'boolean') return agreed ? `${every} agreed · not counted` : 'not counted';
    const right = answers.filter(([, checked]) => checked !== is_open).map(([who]) => NAMES[who]);
    if (agreed) return `${every} agreed · ${every} ${right.length ? 'right' : 'wrong'}`;
    return `${right.join(' and ')} right`;
}

/** `✓ You: NEEDS YOU`, the chip of a graded turn; null while it has no grade. The buttons' own marks are left out: one ✓ here
 *  says "graded", whatever the grade. */
export function grade_text(row: Pick<VotesRow, 'band' | 'operator'>): string | null {
    const chip = verdict_chip(row);
    return chip ? `✓ You: ${chip.label.replace(/^[^A-Z]+/, '')}` : null;
}

/** The same grade while the bridge has not taken it yet. */
export function sending_text(verdict: RecentVerdict): string {
    return `Sending ${verdict === 'you' ? 'NEEDS YOU' : verdict.toUpperCase()}…`;
}

/** `3 graded · 7 to grade`, over the turns listed. */
export function graded_text(rows: readonly Pick<VotesRow, 'operator'>[]): string {
    const graded = rows.filter((row) => operator_verdict(row) !== null).length;
    return `${graded} graded · ${rows.length - graded} to grade`;
}

// ── the order ────────────────────────────────────────────────────────────────

export interface VotesSection<Row> {
    id: 'missed' | 'other' | 'graded';
    /** Null for a list that needs no heading: one plain run of turns. */
    head: string | null;
    note: string | null;
    rows: Row[];
}

const HEADS: Readonly<Record<VotesSection<unknown>['id'], { head: string; note: string | null }>> = {
    missed: { head: `LOCAL MODELS SAID ${YES}, OPUS DID NOT`, note: 'This may be work that nobody saw. Grade these first.' },
    other: { head: 'MORE TURNS TO GRADE', note: null },
    graded: { head: 'GRADED', note: null },
};

/** Which part of the list each turn stands in, by its decision: read once when the list lands, so a turn keeps its place while
 *  the operator grades. */
export function sections_at(
    rows: readonly Pick<VotesRow, 'decision_id' | 'group' | 'operator'>[]
): Map<string, VotesSection<unknown>['id']> {
    return new Map(
        rows.map((row) => [row.decision_id, operator_verdict(row) !== null ? 'graded' : row.group === 'missed' ? 'missed' : 'other'])
    );
}

/** The parts that hold a turn, `missed` first. Each keeps the bridge's order. */
export function in_sections<Row extends Pick<VotesRow, 'decision_id'>>(
    rows: readonly Row[],
    places: ReadonlyMap<string, VotesSection<unknown>['id']>
): VotesSection<Row>[] {
    const parts = (['missed', 'other', 'graded'] as const)
        .map((id) => ({ id, ...HEADS[id], rows: rows.filter((row) => (places.get(row.decision_id) ?? 'other') === id) }))
        .filter((part) => part.rows.length > 0);
    return parts.length === 1 ? parts.map((part) => (part.id === 'missed' ? part : { ...part, head: null })) : parts;
}

// ── the score ────────────────────────────────────────────────────────────────

export interface ScoreLine {
    text: string;
    /** The same in sentences, with the agreed sample. */
    title: string;
}

/** One line's counts, whichever models it is of: `laya_right`, `kev_right` and so on are read by name. */
interface Tally {
    turns: number;
    differ: { turns: number } & Partial<Record<`${Who}_right`, number>>;
    agreed: { turns: number; right: number; wrong: number };
}

function score_line(who: readonly Who[], { turns, differ, agreed }: Tally): (ScoreLine & { graded: number })[] {
    const right = who.map((name) => ({ name: NAMES[name], n: differ[`${name}_right`] ?? 0 }));
    const graded = right.reduce((sum, { n }) => sum + n, 0); // of two models that differ, exactly one is right
    if (!graded) return [];
    const names = right.map(({ name }) => name).join(', ');
    const sample = `Of ${agreed.turns} sampled where they agree, your grades say ${agreed.right} right and ${agreed.wrong} wrong.`;
    return [
        {
            graded,
            text: `Right: ${right.map(({ name, n }) => `${name} ${n}`).join(' · ')}`,
            title: `${names}: ${turns} turns that each of them answered, and they differ on ${differ.turns}. The figures count the differing turns you graded. ${sample} Every answer is in sight while you grade, so this is a guide and no proof.`,
        },
    ];
}

/** Each line that has a graded disagreement, the one for the top of the page first: all three (`Right: Laya 1 · Kev 3 · Opus
 *  3`), and without it the voter with the most graded. */
export function score_lines({ kev, opus, all }: VotesScore): ScoreLine[] {
    const pair = ({ turns, differ, agreed }: VotesScore['kev'] | VotesScore['opus']): Tally => ({
        turns,
        differ,
        agreed: { turns: agreed.turns, right: agreed.both_right, wrong: agreed.both_wrong },
    });
    const pairs = [...score_line(['laya', 'kev'], pair(kev)), ...score_line(['laya', 'opus'], pair(opus))];
    const agreed = { turns: all.agreed.turns, right: all.agreed.all_right, wrong: all.agreed.all_wrong };
    return [...score_line(['laya', 'kev', 'opus'], { ...all, agreed }), ...pairs.sort((a, b) => b.graded - a.graded)];
}

/** What stands in the score's place while it has no line: as short as one, so the page keeps its height when the first lands. */
export function no_score_text(score: VotesScore | null): string {
    return score === null ? 'The score cannot be read now' : 'No score yet';
}

// ── an empty list ────────────────────────────────────────────────────────────

/** The voters that can run here; none while the bridge has not said. */
function here_of(voters: Voters): Voter[] {
    return voters ? VOTERS.filter((voter) => voters[voter].state !== 'unavailable') : [];
}

/** ` Kev is off: …` while no voter that can run here is on. `voters` null: the bridge did not say. */
function off_hint(voters: Voters): string {
    const here = here_of(voters);
    if (!here.length || here.some((voter) => voters?.[voter].state !== 'off')) return '';
    const names = here.map((voter) => NAMES[voter]).join(' and ');
    const [are, one] = here.length === 1 ? ['is', 'it'] : ['are', 'one'];
    return ` ${names} ${are} off: turn ${one} on with the Votes button beside Settings on the rack.`;
}

/** Why the list has no turn, and what fills it. */
export function votes_empty(score: VotesScore | null, voters: Voters): { head: string; why: string } {
    if (score === null)
        return { head: 'THE VOTES CANNOT BE READ', why: 'The bridge could not read the saved votes. Nothing was lost by asking.' };
    const off = off_hint(voters);
    // The score outlives the list: a turn whose text has aged out leaves the list and keeps its grade in the score.
    const lines = [score.kev, score.opus, score.all];
    if (lines.some((line) => line.differ.turns > 0))
        return { head: 'NOTHING LEFT TO SHOW', why: `The text of every turn where the models differed has aged out.${off}` };
    if (lines.some((line) => line.turns > 0))
        return { head: 'NO DISAGREEMENT YET', why: `The models gave the same answer on every turn compared so far.${off}` };
    const here = here_of(voters);
    const who = here.length === 1 ? `${NAMES[here[0]]} answers` : 'Kev and Opus answer';
    const why = `${who} finished agent turns in batches while switched on, and a turn where the models differ is listed here.`;
    return { head: 'NOTHING TO SHOW YET', why: `${why}${off}` };
}

// ── the cursor ───────────────────────────────────────────────────────────────

/** This many closed turns and the head of the next one fit on a phone. */
const NEAR_ROWS = 3;

/** Whether the turn just graded can stay in sight above the next one, as both are drawn. */
export function stays_in_sight(rows: readonly Pick<VotesRow, 'decision_id'>[], graded: string, next: string): boolean {
    const at = (id: string): number => rows.findIndex((row) => row.decision_id === id);
    const apart = at(next) - at(graded);
    return apart > 0 && apart <= NEAR_ROWS;
}

/** The next turn with no grade after `id`, else the first one before it; null when every listed turn has one. */
export function next_ungraded<Row extends Pick<VotesRow, 'decision_id' | 'operator'>>(rows: readonly Row[], id: string | null): Row | null {
    const at = rows.findIndex((row) => row.decision_id === id);
    const from_here = [...rows.slice(at + 1), ...rows.slice(0, at + 1)];
    return from_here.find((row) => row.decision_id !== id && operator_verdict(row) === null) ?? null;
}
