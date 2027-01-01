/**
 * Which decisions a problem offers in its row (`ProblemRow.vue`) and where it is open (`ProblemPane.vue`), what one press sends, and
 * when UNDO is honest. What a decision applies to, and why a reason is required: owned by `problems-view.ts` (`presses_for`,
 * `decide_problem`) and `agent-rack/findings-view.ts` (`make_decision`).
 *
 * ONE PRESS IS ENOUGH, so a press brings words of its own where the operator wrote none. They are fixed and say nothing of why:
 * the history and a lesson made from it quote them. RESOLVE has no such words. Without a fix that waits it asks for a reason, as
 * "solved" alone is no proof of anything.
 *
 * A ROW OFFERS AT MOST WHAT ITS STATE NEEDS. While an agent works on it, only what can be done about that job. A fix that is ready
 * takes two presses for anything but what it waits for, because a fix that waited does not wait again after REOPEN. Everything
 * else that applies is where the problem is open.
 *
 * UNDO IS A REOPEN, so it is offered only when that brings back exactly what was there: every report was open, no fix waited, and no
 * job was there. LATER and NOT A BUG end a job that is still queued, and REOPEN does not queue it again. That is the bridge's to do,
 * once the decision is stored: owned by `bridge/tldrack/fixes/store.py`. Jobs that were not read may hold one that is queued.
 *
 * Pure: it runs under bare `node --test`.
 */
import type { FindingDecision } from '@tldrack/schemas/findings.ts';

import { has_job_press, is_out_of_reach, type SubjectFix } from './fix-rows.ts';
import {
    CLOSED_WORD,
    LANDED_WORD,
    counted,
    decide_problem,
    fix_text,
    offered_reason,
    only_in_pulls,
    presses_for,
    waiting_fix,
    type Problem,
} from './problems-view.ts';

/** How loud a press is drawn: the one to take, an ordinary one, or one that is there when it is looked for. */
type PressLook = 'go' | 'plain' | 'quiet';

export interface DecisionButton {
    decision: FindingDecision;
    text: string;
    title: string;
    look: PressLook;
    /** It takes a second press. */
    twice: boolean;
}

export const DECISION_WORDS: Readonly<Record<FindingDecision, { text: string; title: string; moved: string }>> = {
    resolve: { text: 'RESOLVE', title: 'It is fixed', moved: 'Moved to Solved.' },
    defer: { text: 'LATER', title: 'Put it aside', moved: 'Moved to Later.' },
    dismiss: { text: 'NOT A BUG', title: 'Close it', moved: 'Moved to Not a bug.' },
    reopen: { text: 'REOPEN', title: 'Put it back in WAITING', moved: 'Back in Waiting.' },
};

/** What is recorded when the operator wrote nothing. */
const DEFAULT_REASONS: Readonly<Record<Exclude<FindingDecision, 'resolve'>, string>> = {
    defer: 'Later',
    dismiss: 'Not a bug',
    reopen: 'Reopened from the list',
};
const UNDO_REASON = 'Undone from the list';

type Landed = ReadonlyMap<string, string>;

/** Its fix is there and nobody settled it. With a bridge that has no fix jobs (`fix` is null), a claim alone says so. */
export const is_ready = (problem: Problem, fix: SubjectFix | null): boolean =>
    fix ? fix.stage === 'ready' : waiting_fix(problem) !== null;

/** Every pull request it was found in was closed and not merged, so the bug may be nowhere. */
function is_gone_with_its_pull(problem: Problem, fix: SubjectFix | null, landed: Landed): boolean {
    if (fix?.jobs.some(is_out_of_reach)) return true;
    const pulls = only_in_pulls(problem);
    return pulls.length > 0 && pulls.every((ref) => landed.get(ref) === CLOSED_WORD);
}

function button(decision: FindingDecision, look: PressLook, twice = false): DecisionButton {
    const { text, title } = DECISION_WORDS[decision];
    return { decision, text, title, look, twice };
}

/** The decisions of a row, the one to take first. */
export function row_buttons(problem: Problem, fix: SubjectFix | null, landed: Landed): DecisionButton[] {
    const can = new Set(presses_for(problem).map(({ decision }) => decision));
    const is_gone = is_gone_with_its_pull(problem, fix, landed);
    const dismiss = (twice: boolean): DecisionButton[] =>
        can.has('dismiss') ? [button('dismiss', is_gone ? 'plain' : 'quiet', twice)] : [];
    if (fix?.stage === 'working') return is_gone ? dismiss(false) : [];
    const reopen = can.has('reopen') ? [button('reopen', 'plain')] : [];
    if (problem.standing === 'deferred' || problem.standing === 'resolved' || problem.standing === 'dismissed') return reopen;

    const ready = is_ready(problem, fix);
    const word = landed.get(waiting_fix(problem)?.ref ?? '');
    // One that is known to be still open, or that was closed, is no reason to call the problem solved.
    const resolves = ready && offered_reason(problem) !== null && can.has('resolve') && (word === undefined || word === LANDED_WORD);
    const resolve = resolves ? [button('resolve', word === LANDED_WORD ? 'go' : 'plain', word !== LANDED_WORD)] : [];
    if (ready && fix && has_job_press(fix, landed)) return resolve;
    return [...resolve, ...(can.has('defer') ? [button('defer', 'plain', ready)] : reopen), ...dismiss(ready)];
}

/**
 * Every decision that applies, where the problem is open. Written words make a press a deliberate one, so it takes no second. What
 * enters only some of its reports says of how many.
 */
export function pane_buttons(problem: Problem, fix: SubjectFix | null, written: string): DecisionButton[] {
    const ready = is_ready(problem, fix);
    const offered = offered_reason(problem) !== null;
    const all = problem.findings.length;
    const has_words = written.trim() !== '';
    const made_of = presses_for(problem).map(({ decision, enters }) => {
        const look: PressLook = decision === 'resolve' ? (offered && ready ? 'go' : 'quiet') : decision === 'dismiss' ? 'quiet' : 'plain';
        const made = button(decision, look, ready && !has_words && (decision === 'defer' || decision === 'dismiss'));
        const by = decision === 'resolve' && offered && !has_words && problem.fix ? ` · by ${fix_text(problem.fix.ref)}` : '';
        return { ...made, text: `${made.text}${enters < all ? ` · ${enters} of ${counted(all, 'report')}` : ''}${by}` };
    });
    // RESOLVE leads only when it is the press to take.
    return made_of.sort(
        (a, b) => Number(a.look === 'quiet' && a.decision === 'resolve') - Number(b.look === 'quiet' && b.decision === 'resolve')
    );
}

/** What one press sends, with what the operator wrote, if anything. */
export const decide = (problem: Problem, decision: FindingDecision, written = ''): ReturnType<typeof decide_problem> =>
    decide_problem(problem, decision, written.trim() === '' && decision !== 'resolve' ? DEFAULT_REASONS[decision] : written);

/**
 * Whether REOPEN would bring back exactly what was there before `decision`. `without_jobs`: the bridge has no fix jobs. Else no `fix`
 * means that they were not read, and the decision may have ended one.
 */
export const can_undo = (problem: Problem, decision: FindingDecision, fix: SubjectFix | null, without_jobs: boolean): boolean =>
    (decision === 'defer' || decision === 'dismiss') &&
    !is_ready(problem, fix) &&
    (fix ? !fix.jobs.length : without_jobs) &&
    problem.findings.every(({ state }) => state === 'open');

export const undo = (problem: Problem): ReturnType<typeof decide_problem> => decide_problem(problem, 'reopen', UNDO_REASON);
