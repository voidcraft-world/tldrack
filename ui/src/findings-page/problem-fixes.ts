/**
 * A problem as the subject of a fix job (`fix-rows.ts`), and RESOLVE over many of them (`ResolveFixed.vue`). Where a problem stands,
 * and which fix is its reason to be resolved: owned by `problems-view.ts` (`waiting_fix`, `offered_reason`).
 *
 * Pure: it runs under bare `node --test`.
 */
import type { FindingsCommand, FindingsOutcome } from '../agent-rack/findings-client.ts';
import type { FixSubject } from './fix-rows.ts';
import {
    STANDING_WORDS,
    change_since,
    counted,
    decide_problem,
    is_only_in_pulls,
    offered_reason,
    one_line,
    presses_for,
    revs_of,
    seen_in_pulls,
    title_of,
    waiting_fix,
    type Problem,
} from './problems-view.ts';
import type { FixedRow } from './resolve-fixed.ts';
import { FINDINGS_TURN, send_in_turn, type SendJob, type SendSettled, type SentInTurn } from './send-in-turn.ts';

function problem_subject(problem: Problem): FixSubject {
    const { id, findings, standing, fix, headless, reports } = problem;
    return {
        id,
        names: findings.map((finding) => finding.id),
        line: one_line(title_of(problem)[0]),
        about: counted(reports, 'report'),
        rev: findings[0].rev,
        revs: revs_of(problem),
        changed: (read) => change_since(read, problem),
        standing,
        word: STANDING_WORDS[standing],
        beside: standing === 'came_back' ? ' · came back' : '',
        rest: standing === 'resolved' ? 'done' : standing === 'dismissed' || standing === 'deferred' ? null : 'todo',
        settled: standing === 'resolved' || standing === 'dismissed',
        settled_at: standing === 'resolved' ? problem.settled : null,
        startable: !headless,
        fix,
        waits: waiting_fix(problem) !== null,
        found_in: is_only_in_pulls(problem) ? seen_in_pulls(problem) : [],
        settles: offered_reason(problem) !== null && presses_for(problem).some(({ decision }) => decision === 'resolve'),
    };
}
export const problem_subjects = (problems: readonly Problem[]): FixSubject[] => problems.map(problem_subject);

/** About this problem and no other, so the next one can still be resolved: it moved, it is gone, or it is settled. */
const is_changed = (outcome: FindingsOutcome): boolean =>
    outcome.status === 'finding_conflict' ||
    outcome.status === 'group_conflict' ||
    (outcome.status === 'refused' && (outcome.code === 'unknown_finding' || outcome.code === 'bad_transition'));

/** Resolve the rows that are ticked, one decision each, with the fix as its reason. When it stops: owned by `send-in-turn.ts`. */
export function resolve_ticked(
    rows: readonly FixedRow[],
    problems: readonly Problem[],
    send: SendSettled,
    on_row?: (row: FixedRow) => boolean | void
): Promise<SentInTurn<FixedRow>> {
    const by_id = new Map(problems.map((problem) => [problem.id, problem]));
    const jobs = rows.flatMap((row): SendJob<FixedRow, FindingsCommand>[] => {
        const problem = row.ticked ? by_id.get(row.id) : undefined;
        const made = problem && decide_problem(problem, 'resolve', '');
        return made?.ok ? [{ key: row, commands: [{ do: 'send', action: made.action }] }] : [];
    });
    return send_in_turn(jobs, send, { ...FINDINGS_TURN, passes_over: is_changed }, on_row);
}
