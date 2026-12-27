/**
 * RESOLVE ALL FIXED (`ResolveFixed.vue`): which fixes have landed, which problems one press may resolve, and what came of it.
 * What landed means, and the reasons that it is not known: owned by `schemas/src/fixes.ts` — see the note there. Which fix is
 * a problem's reason to be resolved: owned by `problems-view.ts` (`offered_reason`).
 *
 * ONLY WHAT IS KNOWN TO HAVE LANDED IS TICKED BY ITSELF. The operator may tick any other, which says why it is not.
 *
 * WHAT LANDED IS WHAT THE LINK OPENS. The bridge reads a pull request from the text of a link. When a browser would open
 * something else (`problems-view.ts` `opens_as_written`), the answer is about another change, and is not used.
 *
 * A TICK IS ABOUT WHAT WAS READ. A problem that changes while the list is open loses its tick and says so, until it is ticked
 * again. One that changed and was not seen here yet is refused by the bridge. It is passed over, and the rest goes on.
 *
 * WHEN GITHUB IS ASKED. A read asks about part of a page only (`bridge/tldrack/fixes/landed.py`), so what it left for `later`
 * is asked again at once, until a read brings nothing new. A fix is asked about when it is first drawn. What had not landed is
 * asked about again when the operator opens the list or comes back to the page, and there is no timer.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import {
    FIX_LINKS_MAX,
    fix_change,
    type FixLanded,
    type FixLandedReply,
    type FixLandedRequest,
    type FixUnknownReason,
} from '@tldrack/schemas/fixes.ts';

import type { FindingsOutcome } from '../agent-rack/findings-client.ts';
import type { Answer } from '../agent-rack/paged-reads.ts';
import {
    CLOSED_WORD,
    LANDED_WORD,
    change_since,
    counted,
    decide_problem,
    offered_reason,
    one_line,
    opens_as_written,
    presses_for,
    revs_of,
    type Problem,
    type ReadRevs,
} from './problems-view.ts';
import { send_in_turn, type SendJob, type SendSettled, type SentInTurn } from './send-in-turn.ts';

// ── what has landed ──────────────────────────────────────────────────────────

/** The bridge gives one read 30 seconds, and may first wait for another page's. */
export const LANDED_TIMEOUT_MS = 45_000;

/** What was answered about each fix, by its `ref`. */
export type LandedFixes = ReadonlyMap<string, FixLanded>;

export interface LandedView {
    fixes: LandedFixes;
    asking: boolean;
    /** The last read brought no answer. `missing`: a bridge from before the route. */
    failed: { missing: boolean; error: string } | null;
}

export interface LandedReader {
    view: () => LandedView;
    /** These are drawn now: ask about those that were never asked about. */
    want: (refs: readonly string[]) => void;
    /** Ask again about every one that is drawn and had not landed. */
    refresh: () => void;
}

export function create_landed_reader(deps: {
    ask: (request: FixLandedRequest) => Promise<Answer<FixLandedReply>>;
    may_ask: () => boolean;
    on_change: () => void;
}): LandedReader {
    const fixes = new Map<string, FixLanded>();
    let drawn: readonly string[] = [];
    let queue: string[] = [];
    let out: readonly string[] = [];
    let asking = false;
    let failed: LandedView['failed'] = null;

    /** Take in the answers to `out`. What is left for later, or null when they answer something else. */
    function take(reply: FixLandedReply): string[] | null {
        if (reply.fixes.length !== out.length || reply.fixes.some(({ ref }, i) => ref !== out[i])) return null;
        const later: string[] = [];
        for (const fix of reply.fixes) {
            if (fix.reason === 'later') later.push(fix.ref);
            // `later` says nothing about the fix, so what was known of it stands.
            if (fix.reason !== 'later' || !fixes.has(fix.ref)) fixes.set(fix.ref, fix);
        }
        return later;
    }

    function fail(missing: boolean, error: string): void {
        failed = { missing, error };
        queue = [];
    }

    async function run(): Promise<void> {
        if (asking || !queue.length || !deps.may_ask()) return;
        asking = true;
        failed = null;
        while (queue.length && deps.may_ask()) {
            out = queue.splice(0, FIX_LINKS_MAX);
            deps.on_change();
            const answer = await deps.ask({ fixes: out.map((ref) => ({ ref })) });
            if (answer.kind === 'ok') {
                const later = take(answer.reply);
                if (later === null) fail(false, 'the bridge answered about other fixes');
                else if (later.length === out.length) queue = [];
                else queue.push(...later);
            } else if (answer.kind === 'missing') fail(true, 'this bridge cannot tell');
            else fail(false, answer.kind === 'failed' ? answer.error : `the bridge answered ${answer.status}`);
            out = [];
        }
        asking = false;
        deps.on_change();
    }

    return {
        view: () => ({ fixes: new Map(fixes), asking, failed }),
        want: (refs) => {
            drawn = refs;
            if (failed?.missing) return;
            queue.push(...refs.filter((ref) => !fixes.has(ref) && !queue.includes(ref) && !out.includes(ref)));
            void run();
        },
        refresh: () => {
            queue = drawn.filter((ref) => fixes.get(ref)?.state !== 'landed' && !out.includes(ref));
            void run();
        },
    };
}

/** The fixes to ask about: those of every problem that is not settled, each once, in the order of review. */
export function fixes_drawn(problems: readonly Problem[]): string[] {
    const waiting = problems.filter(({ standing }) => standing !== 'resolved' && standing !== 'dismissed');
    return [...new Set(waiting.flatMap(({ fix }) => (fix ? [fix.ref] : [])))];
}

/** It is a link, and what was answered may be about something else than it opens. A bare commit is no link. */
const misleads = (ref: string): boolean => ref.startsWith('https:') && !opens_as_written(ref);

/** Beside a fix in the list. Null when it is not known: nothing is said there that may be false. */
export function landed_word({ ref, state }: FixLanded): string | null {
    if (state === 'unknown' || misleads(ref)) return null;
    if (state === 'landed') return LANDED_WORD;
    if (state === 'closed') return CLOSED_WORD;
    const change = fix_change(ref);
    return typeof change === 'object' && change.kind === 'pull' ? 'pull request open' : 'not on the default branch';
}

const UNKNOWN: Readonly<Record<FixUnknownReason, string>> = {
    not_github: 'It is not on GitHub, so nothing here can tell.',
    not_a_change: 'It is neither a pull request nor a commit.',
    no_repository: 'It is a commit alone, and does not say in which repository.',
    no_gh: 'The GitHub CLI (gh) is not installed where the bridge runs.',
    signed_out: 'The GitHub CLI (gh) is not logged in where the bridge runs.',
    not_readable: 'It is not on GitHub, or your login cannot see it.',
    too_slow: 'GitHub did not answer in time.',
    later: 'GitHub was not asked about it yet.',
    failed: 'GitHub could not be asked about it.',
};

/** Why a fix is not ticked by itself; null when it has landed. */
function why_waits(ref: string, fix: FixLanded | undefined): string | null {
    if (misleads(ref)) return 'Cannot tell whether it landed. Its link opens another address than it shows.';
    if (fix?.state === 'landed') return null;
    const word = fix && landed_word(fix);
    return word ? `Has not landed: ${word}.` : `Cannot tell whether it landed. ${UNKNOWN[fix?.reason ?? 'later']}`;
}

// ── the list ─────────────────────────────────────────────────────────────────

/** What the operator read of a problem, and what they did with its tick: null when nothing. */
export interface FixedPick {
    on: boolean | null;
    revs: ReadRevs;
}
export type FixedPicks = ReadonlyMap<string, FixedPick>;

export interface FixedRow {
    id: string;
    problem: Problem;
    line: string;
    ref: string;
    landed: boolean;
    ticked: boolean;
    /** Why it is not ticked by itself. */
    waits: string | null;
    /** What moved since it was read, which took its tick. */
    changed: string | null;
}

/** Every problem that RESOLVE would settle by its fix, what has landed first. */
export function fixed_rows(problems: readonly Problem[], fixes: LandedFixes, picks: FixedPicks): FixedRow[] {
    const rows = problems.flatMap((problem): FixedRow[] => {
        const { id, fix, findings } = problem;
        const resolves = presses_for(problem).some(({ decision }) => decision === 'resolve');
        if (fix === null || !resolves || offered_reason(problem) === null) return [];
        const waits = why_waits(fix.ref, fixes.get(fix.ref));
        const pick = picks.get(id);
        const changed = pick ? change_since(pick.revs, problem) : null;
        const ticked = changed === null && (pick?.on ?? waits === null);
        return [{ id, problem, line: one_line(findings[0].description), ref: fix.ref, landed: waits === null, ticked, waits, changed }];
    });
    return [...rows.filter(({ landed }) => landed), ...rows.filter(({ landed }) => !landed)];
}

/** `picks` with each row that was not read before, as it stands now. */
export const read_rows = (rows: readonly FixedRow[], picks: FixedPicks): FixedPicks =>
    new Map([...rows.map(({ id, problem }) => [id, { on: null, revs: revs_of(problem) }] as const), ...picks]);

/** `picks` after the operator ticked a row, or took its tick. */
export const pick_row = ({ id, problem }: FixedRow, on: boolean, picks: FixedPicks): FixedPicks =>
    new Map([...picks, [id, { on, revs: revs_of(problem) }]]);

// ── resolving ────────────────────────────────────────────────────────────────

/** About this problem and no other, so the next one can still be resolved: it moved, it is gone, or it is settled. */
const is_changed = (outcome: FindingsOutcome): boolean =>
    outcome.status === 'finding_conflict' ||
    outcome.status === 'group_conflict' ||
    (outcome.status === 'refused' && (outcome.code === 'unknown_finding' || outcome.code === 'bad_transition'));

/** Resolve the rows that are ticked, one decision each, with the fix as its reason. When it stops: owned by `send-in-turn.ts`. */
export function resolve_ticked(
    rows: readonly FixedRow[],
    send: SendSettled,
    on_row: (row: FixedRow) => void = () => {}
): Promise<SentInTurn<FixedRow>> {
    const jobs = rows.flatMap((row): SendJob<FixedRow>[] => {
        const made = row.ticked ? decide_problem(row.problem, 'resolve', '') : null;
        return made?.ok ? [{ key: row, commands: [{ do: 'send', action: made.action }] }] : [];
    });
    return send_in_turn(jobs, send, { on_job: on_row, passes_over: is_changed });
}

const quoted = ({ line }: FixedRow): string => `“${one_line(line, 80)}”`;

/** What came of RESOLVE, in one line. */
export function resolved_line({ of, done, passed, stopped }: SentInTurn<FixedRow>): string {
    const said = [`Resolved ${done.length} of ${counted(of, 'problem')}.`];
    if (passed.length) said.push(`Left ${passed.length} that changed meanwhile: ${passed.map(quoted).join(', ')}.`);
    if (stopped) said.push(`Stopped at ${quoted(stopped.key)}. ${stopped.why.replace(/\.$/, '')}. RESOLVE goes on from there.`);
    return said.join(' ');
}
