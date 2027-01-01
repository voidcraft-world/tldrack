/**
 * What the FINDINGS tab says and sends (`ProblemsTab.vue`, `ProblemPane.vue`): the findings as problems, their order, what
 * a search finds, and the actions that a press makes. Where one problem stands: owned by `schemas/src/findings.ts`
 * (`finding_problem`) — see the note there. When the bridge is asked: owned by `agent-rack/findings-client.ts`.
 *
 * A PROBLEM IS WHAT THE OPERATOR GROUPED, AND NOTHING ELSE. Findings that only look alike stay apart here. A bridge from
 * before problems does not say what is grouped, so there each finding stands alone and is decided alone.
 *
 * A NUMBER FROM A LIST THAT WAS NOT READ TO ITS END SAYS SO (`12+`).
 *
 * WHAT AN AGENT WORKS ON IS NOT IN WAITING: it is in FIXING and nowhere else beside ALL, and what its fix made ready is the first
 * of WAITING. Whether one works is the fix jobs' to say (`fix-rows.ts`), so without them nothing is in FIXING.
 *
 * Pure: it runs under bare `node --test`.
 */
import {
    FINDING_GROUP_MAX,
    FINDING_STANDINGS,
    FINDING_TRANSITIONS,
    finding_next_state,
    finding_problem,
    finding_reason_schema,
    type FindingAction,
    type FindingDecision,
    type FindingEntry,
    type FindingFix,
    type FindingRecord,
    type FindingStanding,
    type FindingState,
} from '@tldrack/schemas/findings.ts';

import type { FindingsCommand, FindingsOutcome } from '../agent-rack/findings-client.ts';
import { STATE_WORDS, make_decision, type SessionLabel } from '../agent-rack/findings-view.ts';
import { head_and_rest } from '../agent-rack/first-sentence.ts';
import type { FixStage } from './fix-rows.ts';
import { review_in_hash } from './page-tabs.ts';

/** Several reports of one bug, in one row. */
export interface Problem {
    /** Its head's id. */
    id: string;
    /** Its head first, then what is grouped under it, newest first. */
    findings: readonly [FindingRecord, ...FindingRecord[]];
    /** Its head was not read, so the first of `findings` is not it, and nothing can be decided about it here. */
    headless: boolean;
    /** The bridge says what is grouped, so it can be grouped and decided whole. */
    knows_groups: boolean;
    /** Every time that it was reported: each finding, and each repeat on one. */
    reports: number;
    state: FindingState;
    standing: FindingStanding;
    fix: FindingFix | null;
    /** Epoch seconds: the first report and the last. */
    first: number;
    last: number;
    /** When it was last resolved or dismissed; null when it never was, or an older bridge does not say. */
    settled: number | null;
    /** A session resolved it, with the proof of a fix that had landed. */
    by_agent: boolean;
    /** The sessions it was seen in, each once, by lineage. */
    places: readonly FindingRecord['source'][];
}

export const STANDING_WORDS: Readonly<Record<FindingStanding, string>> = {
    came_back: 'Came back',
    fix_waits: 'Fix waits',
    ...STATE_WORDS,
};

/** `1 report`, `25 reports`. */
export const counted = (n: number, what: string): string => `${n} ${what}${n === 1 ? '' : 's'}`;

function problem_of(id: string, findings: Problem['findings']): Problem {
    const [head] = findings;
    const settled = findings.flatMap(({ state, decided_at }) =>
        state === 'resolved' || state === 'dismissed' ? [decided_at ?? null] : []
    );
    const times = settled.filter((at) => at !== null);
    return {
        id,
        findings,
        headless: head.id !== id,
        knows_groups: head.same_as !== undefined,
        reports: findings.reduce((sum, { repeats }) => sum + 1 + repeats, 0),
        ...finding_problem(findings),
        first: Math.min(...findings.map(({ created_at }) => created_at)),
        last: Math.max(...findings.map(({ created_at, seen_at = created_at }) => seen_at)),
        settled: times.length ? Math.max(...times) : null,
        by_agent: findings.some(({ state, decided_by }) => state === 'resolved' && decided_by === 'agent'),
        places: [...new Map(findings.map(({ source }) => [source.lineage, source])).values()],
    };
}

/** The order of review: what came back, then what waits for a press, then the rest by its number of reports. */
function by_review(a: Problem, b: Problem): number {
    const rank = ({ standing }: Problem): number => FINDING_STANDINGS.indexOf(standing);
    return rank(a) - rank(b) || b.reports - a.reports || b.last - a.last || (a.id < b.id ? -1 : 1);
}

/** Every finding in its problem, in the order of review. `findings` is newest first, as the client holds them. */
export function problems_in(findings: readonly FindingRecord[]): Problem[] {
    const by_id = new Map(findings.map((finding) => [finding.id, finding]));
    // A press can move a head before the reread moves what is under it, so a link is followed to its end.
    function head_of(finding: FindingRecord): string {
        const passed = new Set<string>();
        let at: FindingRecord | undefined = finding;
        let id = finding.id;
        while (at?.same_as && !passed.has(at.id)) {
            passed.add(at.id);
            id = at.same_as;
            at = by_id.get(id);
        }
        return id;
    }
    const groups = new Map<string, FindingRecord[]>();
    for (const finding of findings) {
        const id = head_of(finding);
        const group = groups.get(id) ?? [];
        if (finding.id === id) group.unshift(finding);
        else group.push(finding);
        groups.set(id, group);
    }
    return [...groups].map(([id, group]) => problem_of(id, group as [FindingRecord, ...FindingRecord[]])).sort(by_review);
}

/** The problem that a finding is in, as its head or under it. */
export function problem_with(problems: readonly Problem[], finding: string | null | undefined): Problem | null {
    return problems.find(({ id, findings }) => id === finding || findings.some((one) => one.id === finding)) ?? null;
}

// ── where it was found ───────────────────────────────────────────────────────

/** Who reported it first: a session, the worker of a LEAD step, or a review that a second model made. */
export type FoundBy = 'session' | 'worker' | 'review';
export const found_by = ({ findings: [{ author, run }] }: Problem): FoundBy =>
    author.kind === 'reviewer' ? 'review' : run?.step ? 'worker' : 'session';

/** The pull requests that a review read it in, each once. None of them is its fix. */
export const seen_in_pulls = ({ findings }: Problem): string[] => [...new Set(findings.flatMap(({ pull }) => pull ?? []))];

/**
 * The pull requests that it was seen in, when it was seen nowhere else; else none. A report that its own finding was resolved after
 * does not count while another does: owned by `bridge/tldrack/findings.py` `FindingProblems.pulls` — see the note there. This is as
 * far as the page has read. Who sent a repeat is in the history only, so one that counts and has a repeat is not said to be. So is
 * what was done before REOPEN, so each report of a reopened finding counts. What its fix waits for is the bridge's to say: owned by
 * `schemas/src/fixes.ts` (`FIX_HELD`).
 */
export function only_in_pulls(problem: Problem): string[] {
    const stand = problem.findings.filter(
        ({ state, decided_at, created_at, seen_at = created_at }) => state !== 'resolved' || seen_at > (decided_at ?? -Infinity)
    );
    const counts = stand.length ? stand : problem.findings;
    const is_only = counts.every(({ author, pull, repeats }) => author.kind === 'reviewer' && Boolean(pull) && repeats === 0);
    return is_only ? [...new Set(counts.flatMap(({ pull }) => pull ?? []))] : [];
}
export const is_only_in_pulls = (problem: Problem): boolean => only_in_pulls(problem).length > 0;

/** A review's report, and the concern in it that became a finding; null when that is not said. */
export interface ReviewOf {
    id: string;
    concern: string | null;
}

/**
 * The review that found it: of the report being read, else of any other, else of a repeat in the history that was read. Any
 * session names its reports as it likes, so what is no review's id (`page-tabs.ts` `review_in_hash`) leads nowhere.
 */
export function review_of({ findings }: Problem, reading: string, history: readonly FindingEntry[]): ReviewOf | null {
    const first = findings.filter(({ id }) => id === reading);
    const sightings = [
        ...[...first, ...findings].map(({ author, submission_id }) => ({ by: author, as: submission_id })),
        ...history.flatMap((entry) => (entry.kind === 'repeated' ? [{ by: entry.actor, as: entry.submission_id }] : [])),
    ];
    for (const { by, as } of sightings) {
        if (by.kind !== 'reviewer' || review_in_hash(`#review=${by.audit_id}`) === null) continue;
        return { id: by.audit_id, concern: as?.startsWith(`${by.audit_id}.`) ? as.slice(by.audit_id.length + 1) : null };
    }
    return null;
}

// ── which are listed ─────────────────────────────────────────────────────────

/** `more`: it is in the menu, and is drawn beside the others only while it is open. */
export const PROBLEM_VIEWS = [
    { id: 'waiting', label: 'WAITING', more: false, standings: ['came_back', 'fix_waits', 'open'], empty: 'No problem waits for you.' },
    { id: 'fixing', label: 'FIXING', more: false, standings: [], empty: 'No agent is fixing a problem now.' },
    { id: 'solved', label: 'SOLVED', more: false, standings: ['resolved'], empty: 'No problem is solved yet.' },
    { id: 'deferred', label: 'LATER', more: true, standings: ['deferred'], empty: 'No problem is put off until later.' },
    { id: 'dismissed', label: 'NOT A BUG', more: true, standings: ['dismissed'], empty: 'You have called no report “not a bug”.' },
    { id: 'all', label: 'ALL', more: true, standings: FINDING_STANDINGS, empty: 'No agent has reported a bug yet.' },
] as const satisfies readonly { id: string; label: string; more: boolean; standings: readonly FindingStanding[]; empty: string }[];
export type ProblemView = (typeof PROBLEM_VIEWS)[number];
export type ProblemViewId = ProblemView['id'];

export type ProblemOrder = 'default' | 'recent';

/** The stage of each fix by its problem's id. Null: nobody knows, or the bridge has no fix jobs. */
export type ProblemStages = ReadonlyMap<string, { stage: FixStage | null }> | null;

/** By default the settled views show the newest decision first. Recency always means the latest report, including repeats. */
export function in_view(
    problems: readonly Problem[],
    view: ProblemView,
    order: ProblemOrder = 'default',
    stages: ProblemStages = null
): Problem[] {
    const standings: readonly FindingStanding[] = view.standings;
    const is_at = ({ id }: Problem, stage: FixStage): boolean => stages?.get(id)?.stage === stage;
    const listed = problems.filter((problem) =>
        view.id !== 'all' && is_at(problem, 'working') ? view.id === 'fixing' : standings.includes(problem.standing)
    );
    if (order === 'recent') return listed.sort((a, b) => b.last - a.last);
    if (view.id === 'waiting') return listed.sort((a, b) => Number(is_at(b, 'ready')) - Number(is_at(a, 'ready')));
    return view.id === 'solved' || view.id === 'dismissed' ? listed.sort((a, b) => (b.settled ?? 0) - (a.settled ?? 0)) : listed;
}

/** `12`, or `12+` when older findings were not read. */
export const at_least = (n: number, whole: boolean): string => `${n}${whole ? '' : '+'}`;

/** The text of one report that a search looks through: what was read, so not the text of its repeats. */
const texts = new WeakMap<FindingRecord, string>();
function text_of(finding: FindingRecord): string {
    const known = texts.get(finding);
    if (known !== undefined) return known;
    const { id, description, impact, next_check, evidence, source, author, run, note, fix, revision } = finding;
    const parts = [
        id,
        description,
        impact,
        next_check,
        source.label,
        author.name,
        run?.id,
        run?.step,
        note?.key,
        note?.text,
        fix?.ref,
        revision,
    ];
    for (const item of evidence) parts.push(item.text, item.link);
    const text = parts.filter(Boolean).join('\n').toLowerCase();
    texts.set(finding, text);
    return text;
}

/** The problems with every word of `query` in their text, whatever report each is in. No word finds them all. */
export function search_problems(problems: readonly Problem[], query: string, label?: SessionLabel): Problem[] {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) return [...problems];
    return problems.filter(({ findings, places }) =>
        words.every(
            (word) =>
                findings.some((finding) => text_of(finding).includes(word)) ||
                places.some((place) => label?.(place.lineage, place.label).toLowerCase().includes(word))
        )
    );
}

// ── deciding ─────────────────────────────────────────────────────────────────

/** Every finding of a problem at the rev that was read. */
export type ReadRevs = Readonly<Record<string, number>>;
export const revs_of = ({ findings }: Problem): ReadRevs => Object.fromEntries(findings.map(({ id, rev }) => [id, rev]));

/** What the operator is writing about a problem, and what they read of it when they began. */
export interface ProblemDraft {
    text: string;
    revs: ReadRevs;
}

/** What is not as it was read, in one line; null when nothing moved. */
export function change_since(read: ReadRevs, problem: Problem): string | null {
    const now = revs_of(problem);
    const joined = Object.keys(now).filter((id) => read[id] === undefined).length;
    const left = Object.keys(read).filter((id) => now[id] === undefined).length;
    const moved = Object.entries(now).filter(([id, rev]) => read[id] !== undefined && read[id] !== rev).length;
    const said = [
        joined ? `${counted(joined, 'report')} joined` : '',
        left ? `${counted(left, 'report')} left` : '',
        moved ? `${counted(moved, 'report')} changed` : '',
    ].filter(Boolean);
    return said.length ? said.join(', ') : null;
}

/** In the order of the buttons. */
const PRESSES: readonly FindingDecision[] = ['resolve', 'defer', 'dismiss', 'reopen'];

/** How many findings of a problem a decision would enter. */
const enters = ({ findings }: Problem, decision: FindingDecision): number =>
    findings.filter(({ state }) => finding_next_state(state, decision) !== null).length;

/** The decisions that apply to a problem, each with how many of its findings it enters. */
export function presses_for(problem: Problem): { decision: FindingDecision; enters: number }[] {
    if (problem.headless) return [];
    return PRESSES.map((decision) => ({ decision, enters: enters(problem, decision) })).filter((press) => press.enters > 0);
}

/**
 * The fix that waits for RESOLVE. One that was there before the problem came back, or before it was reopened or deferred, did
 * not hold.
 */
export const waiting_fix = ({ standing, fix, last }: Problem): FindingFix | null =>
    fix !== null && (standing === 'fix_waits' || (standing === 'came_back' && fix.at > last)) ? fix : null;

/** What RESOLVE says when the operator wrote nothing: the fix that waits for this press. */
export function offered_reason(problem: Problem): string | null {
    const fix = waiting_fix(problem);
    if (fix === null) return null;
    const reason = `Fixed by ${fix.ref}`;
    return finding_reason_schema.safeParse(reason).success ? reason : null;
}

type Made = { ok: true; action: FindingAction } | { ok: false; error: string };

/** One decision about all of a problem, at the revs on screen. */
export function decide_problem(problem: Problem, decision: FindingDecision, written: string): Made {
    const [head, ...members] = problem.findings;
    if (problem.headless) return { ok: false, error: 'The main report of this problem was not read.' };
    const reason = written.trim() === '' && decision === 'resolve' ? (offered_reason(problem) ?? '') : written;
    const named = problem.knows_groups ? members.map(({ id, rev }) => ({ id, if_rev: rev })) : undefined;
    return make_decision(head.id, head.rev, decision, reason, named);
}

// ── grouping ─────────────────────────────────────────────────────────────────

/** The row that keeps its name when several are joined, until the operator picks another: the most reported, then the oldest. */
export function default_head(selected: readonly Problem[]): string | null {
    return [...selected].sort((a, b) => b.reports - a.reports || a.first - b.first)[0]?.id ?? null;
}

/** Join the selected problems under one of them, or say why they cannot be. */
export function group_problems(
    selected: readonly Problem[],
    under: string | null
): { ok: true; command: FindingsCommand } | { ok: false; error: string } {
    const head = selected.find(({ id }) => id === under);
    const others = selected.filter(({ id }) => id !== under);
    if (!head || others.length === 0) return { ok: false, error: 'Select two or more problems.' };
    if (selected.some(({ headless, knows_groups }) => headless || !knows_groups)) {
        return { ok: false, error: 'One of them was not read whole, or this bridge cannot group.' };
    }
    if (selected.reduce((sum, { findings }) => sum + findings.length, 0) > FINDING_GROUP_MAX) {
        return { ok: false, error: `One problem holds at most ${FINDING_GROUP_MAX} findings.` };
    }
    const findings = others.map(({ findings: [first] }) => ({ id: first.id, if_rev: first.rev }));
    return { ok: true, command: { do: 'group', under: head.id, findings } };
}

/** Take one report out of its problem, at the rev on screen. */
export const ungroup_action = ({ id, rev }: FindingRecord): FindingAction => ({ action: 'ungroup', id, if_rev: rev });

// ── what is said ─────────────────────────────────────────────────────────────

/** The start of a report on one line. */
export const one_line = (text: string, most = 300): string => text.replace(/\s+/g, ' ').slice(0, most);

/** What a problem is called: the first sentence of its main report, and what that goes on with. */
export const title_of = ({ findings: [{ description }] }: Problem): [title: string, rest: string] => head_and_rest(description);

const COMMIT_PATH = /^\/([\w.-]+\/[\w.-]+)\/commit\/([0-9a-f]{40})\/?$/;
const PULL_PATH = /^\/([\w.-]+\/[\w.-]+)\/pull\/(\d+)(?:\/(?:files|commits|checks))?\/?$/;

/**
 * Whether a browser opens a link as it is written. Any session can claim a fix, and one that a browser would rewrite (`/../`,
 * also percent-encoded) starts with one pull request and opens another. So nothing that is read from its text is true of it.
 */
export const opens_as_written = (ref: string): boolean => URL.canParse(ref) && new URL(ref).href === ref;

/**
 * `owner/name#12` for a pull request on GitHub, a commit's first characters, or the text as it is, which is also what a link
 * that does not open as written gets.
 */
export function fix_text(ref: string): string {
    const url = opens_as_written(ref) ? new URL(ref) : null;
    const path = url?.origin === 'https://github.com' ? url.pathname : '';
    const [pull, commit] = [PULL_PATH.exec(path), COMMIT_PATH.exec(path)];
    if (pull) return `${pull[1]}#${pull[2]}`;
    if (commit) return `${commit[1]}@${commit[2].slice(0, 7)}`;
    return /^[0-9a-f]{40}$/.test(ref) ? ref.slice(0, 12) : ref;
}

/** What is said beside a fix that landed, and beside one that was closed unmerged: owned by `resolve-fixed.ts` (`landed_word`). */
export const LANDED_WORD = 'landed';
export const CLOSED_WORD = 'pull request closed';

/** What came of a press that stored something. */
function done_text({ action, batch }: FindingsOutcome): string {
    if (batch) return `Grouped: ${batch.done} joined it.`;
    if (action === 'ungroup') return 'Taken out. It is a problem of its own now.';
    if (action === 'link') return 'Fix linked. It resolves nothing until you do.';
    return action === 'promote' ? 'Kept.' : `Recorded: ${STATE_WORDS[FINDING_TRANSITIONS[action].to]}.`;
}

/** The last press and what came of it, in one line. No answer is never told as a success. */
export function outcome_line(outcome: FindingsOutcome): string {
    const { batch } = outcome;
    if (outcome.status === 'sending') return batch ? `Grouping ${batch.done + 1} of ${batch.of}…` : 'Sending…';
    if (outcome.status === 'done') return done_text(outcome);
    const before = batch && batch.of > 1 ? `${batch.done} of ${batch.of} joined, then it stopped. ` : '';
    return `${before}${outcome.status === 'unknown' ? 'Not confirmed' : 'Not recorded'}: ${outcome.error}`;
}
