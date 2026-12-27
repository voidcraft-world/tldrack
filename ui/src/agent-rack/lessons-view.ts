/**
 * What the LESSONS section says and sends: its head, the nudge, the words of each state and each failure, and the
 * actions a press makes. When the bridge is asked and what an outcome means: owned by `lessons-client.ts` — see the note
 * there. What a decision applies to, and the bounds: owned by `schemas/src/lessons.ts`.
 *
 * A COUNT THAT IS NOT KNOWN IS NEVER DRAWN AS A NUMBER, and never nudges.
 *
 * EVERY FAILURE SAYS WHAT TO DO ABOUT IT. A reflection that reached its cap is not one of them: it says nothing about the
 * run, so it reads as stopped, with what it used. Only the capped call from before rack sessions could end so.
 *
 * `now` is this browser's clock in whole seconds. It only words a time; which lessons are expired is the bridge's answer.
 *
 * Pure, and imported only by the section's own component: `findings-view.ts` owns why. It runs under bare `node --test`.
 */
import {
    LESSONS_PAGE_MAX,
    LESSON_DECISIONS,
    LESSON_DRAFT_MAX,
    lesson_can_reflect,
    lesson_decide_schema,
    lesson_edited,
    lesson_is_recurring,
    lesson_keep_schema,
    lesson_next_state,
    lesson_run_stopped,
    lesson_scope_is_broad,
    lesson_scope_schema,
    lesson_standing,
    type LessonAction,
    type LessonArm,
    type LessonAssignment,
    type LessonComparedArm,
    type LessonComparison,
    type LessonConfidence,
    type LessonDecision,
    type LessonEntry,
    type LessonFailedReason,
    type LessonMatch,
    type LessonNoneReason,
    type LessonPreviewReply,
    type LessonRecord,
    type LessonReflection,
    type LessonRun,
    type LessonScope,
    type LessonStanding,
    type LessonState,
    type LessonVerdict,
    type LessonWords,
} from '@tldrack/schemas/lessons.ts';

import type { LessonsCommand, LessonsCount, LessonsDetail, LessonsOutcome, LessonsPress, LessonsTab } from './lessons-client.ts';
import { plural } from './review-basics.ts';
import { usage_text } from './review-view.ts';
import { INCOMPLETE_WORDS, UNAVAILABLE_WORDS } from './review-words.ts';

const DAY_SECONDS = 24 * 60 * 60;
/** Finished runs that wait before the section asks for a press. */
const NUDGE_RUNS = 3;
/** Or how long the oldest one has waited: 7 days. */
export const NUDGE_SECONDS = 7 * DAY_SECONDS;

// ── the head ─────────────────────────────────────────────────────────────────

const days = (seconds: number): number => Math.max(0, Math.floor(seconds / DAY_SECONDS));
/** Not "waiting": nothing happens to these until the operator presses, and what was pressed is said on its own. */
const waiting_text = (waiting: number): string => `${plural(waiting, 'run')} to reflect on`;

/** Why to press REFLECT now, as `4 runs to reflect on · oldest 9 days`, or null while there is no need, or no count. */
export function nudge(count: LessonsCount, now: number): string | null {
    if (count.status !== 'ready') return null;
    const { waiting, oldest_waiting_at } = count.counts;
    if (oldest_waiting_at === null) return null;
    const waited = now - oldest_waiting_at;
    if (waiting < NUDGE_RUNS && waited < NUDGE_SECONDS) return null;
    return `${waiting_text(waiting)} · oldest ${days(waited) === 0 ? 'under a day' : plural(days(waited), 'day')}`;
}

/**
 * The head's readout, folded or open: what was pressed and is not over, then what waits for the operator. With the nudge on it is in here, in its words. Runs that
 * stopped at their cap are among those that wait, and are named until each is pressed again.
 */
export function count_text(count: LessonsCount, now: number): string {
    switch (count.status) {
        case 'loading':
            return 'counting…';
        case 'missing':
            return 'not on this bridge';
        case 'failed':
            return 'count unavailable';
        case 'ready': {
            const { waiting, drafts, paused, expired, stopped = 0, queued = 0, reading = 0 } = count.counts;
            const parts = [
                reading > 0 ? `${reading} being read` : '',
                queued > 0 ? `${queued} queued` : '',
                drafts > 0 ? `${plural(drafts, 'draft')} to decide` : '',
                paused > 0 ? `${paused} paused` : '',
                expired > 0 ? `${expired} expired` : '',
                waiting > 0 ? (nudge(count, now) ?? waiting_text(waiting)) : '',
                stopped > 0 ? `${stopped} stopped at ${stopped === 1 ? 'its' : 'their'} cap` : '',
            ].filter(Boolean);
            return parts.length > 0 ? parts.join(' · ') : 'nothing to decide';
        }
    }
}

export const STANDING_WORDS: Readonly<Record<LessonStanding, string>> = {
    draft: 'Draft',
    kept: 'Kept',
    paused: 'Paused',
    dropped: 'Dropped',
    retired: 'Retired',
    expired: 'Expired',
};

export const TAB_WORDS: Readonly<Record<LessonsTab, string>> = {
    ...STANDING_WORDS,
    waiting: 'To reflect on',
    runs: 'All runs',
    lessons: 'All lessons',
    draft: 'Drafts',
    applied: 'Applied',
};

/** A tab's number, or nothing while it is not known or the bridge does not count it. */
export function tab_count(count: LessonsCount, tab: LessonsTab): string {
    if (count.status !== 'ready') return '';
    const { waiting, drafts, paused, expired } = count.counts;
    const numbers: Partial<Record<LessonsTab, number>> = { waiting, draft: drafts, paused, expired };
    const number = numbers[tab];
    return number === undefined ? '' : ` · ${number}`;
}

/** The tabs drawn, in order. A dropped lesson, or one retired for no code, waits for nobody, so it is read among all of them. */
export const SHOWN_TABS = [
    'waiting',
    'draft',
    'kept',
    'paused',
    'expired',
    'applied',
    'runs',
    'lessons',
] as const satisfies readonly LessonsTab[];

/** Where the section opens: the first that holds something for the operator, in the order the head says them. */
export function opening_tab(count: LessonsCount): LessonsTab {
    if (count.status !== 'ready') return 'waiting';
    const { drafts, paused, expired } = count.counts;
    return drafts > 0 ? 'draft' : paused > 0 ? 'paused' : expired > 0 ? 'expired' : 'waiting';
}

/** What a lesson is called: its standing, or that it became code. */
export const standing_word = (lesson: Pick<LessonRecord, 'state' | 'expires_at' | 'applied'>, now: number): string =>
    lesson.applied ? 'Applied' : STANDING_WORDS[lesson_standing(lesson, now)];

const EMPTY_WORDS: Readonly<Partial<Record<LessonsTab, string>>> = {
    waiting: 'No finished run to reflect on.',
    runs: 'No LEAD run has ended since lessons were switched on.',
    lessons: 'No lessons yet. REFLECT on a finished run drafts one, when it has something to teach.',
    draft: 'No draft waits for a decision.',
    applied: 'No lesson has become code yet. APPLY on a kept one starts an agent that turns it into a script, a test, a hook or a skill.',
};
export const empty_text = (tab: LessonsTab): string =>
    EMPTY_WORDS[tab] ?? `No ${STANDING_WORDS[tab as LessonStanding].toLowerCase()} lessons.`;

// ── a run ────────────────────────────────────────────────────────────────────

const REFLECT = 'REFLECT';
const TRY_AGAIN = `Press ${REFLECT} to try again.`;
const THEN_AGAIN = `Then press ${REFLECT} again.`;
const SAME_AGAIN = 'Nothing to do: another try would give the same.';
const FAULT = `Press ${REFLECT} again. If it stays so, this is a fault in the bridge: update tldrack and restart it.`;

/** Why an attempt failed, and what to do about it. Those of the call that read runs before rack sessions did share a review's words. */
export const FAILED_WORDS: Readonly<Record<LessonFailedReason, { why: string; fix: string }>> = {
    off: { why: 'lessons were switched off', fix: `Switch them on in Settings → FEATURES. ${THEN_AGAIN}` },
    platform: { why: 'this machine has no sandbox the bridge trusts to hold the call in', fix: SAME_AGAIN },
    client_version: { why: UNAVAILABLE_WORDS.client_version, fix: THEN_AGAIN },
    no_login: { why: UNAVAILABLE_WORDS.no_login, fix: THEN_AGAIN },
    login_refused: { why: UNAVAILABLE_WORDS.login_refused, fix: THEN_AGAIN },
    not_subscription: {
        why: UNAVAILABLE_WORDS.not_subscription,
        fix: `Add a subscription’s login with \`tldrack review login\`. ${THEN_AGAIN}`,
    },
    canary_failed: { why: UNAVAILABLE_WORDS.canary_failed, fix: `Run \`tldrack review prove\` to see where. ${THEN_AGAIN}` },
    plan_unknown: { why: UNAVAILABLE_WORDS.plan_unknown, fix: THEN_AGAIN },
    plan_window: { why: UNAVAILABLE_WORDS.plan_window, fix: `Wait until the plan’s window resets. ${THEN_AGAIN}` },
    no_steps: { why: 'it has no steps to read', fix: SAME_AGAIN },
    too_large: { why: 'it is too large to send, even with its longest texts left out', fix: SAME_AGAIN },
    invalid_packet: { why: 'the bridge made a summary of it that it may not send', fix: FAULT },
    no_session: { why: 'no rack session could be started', fix: `Check that an account can start one with + NEW. ${THEN_AGAIN}` },
    session_closed: { why: 'its session closed before it answered', fix: TRY_AGAIN },
    cancelled: { why: 'it was cancelled, as when lessons are switched off', fix: TRY_AGAIN },
    interrupted: { why: INCOMPLETE_WORDS.interrupted, fix: TRY_AGAIN },
    timeout: { why: 'it ran out of time', fix: TRY_AGAIN },
    limit_reached: { why: 'it reached its cap, which says nothing about what it read', fix: TRY_AGAIN },
    output_too_large: { why: 'the model wrote more than is accepted', fix: TRY_AGAIN },
    client_error: { why: INCOMPLETE_WORDS.client_error, fix: TRY_AGAIN },
    no_answer: { why: 'the model returned no answer that can be read', fix: TRY_AGAIN },
    invalid_answer: { why: INCOMPLETE_WORDS.invalid_answer, fix: TRY_AGAIN },
    bridge_error: { why: 'something broke in the bridge', fix: FAULT },
};

const NONE_WORDS: Readonly<Record<LessonNoneReason, string>> = {
    no_friction: 'No lesson: no question, no correction and no failing check, so no session was started',
    nothing_new: 'No lesson: nothing new',
};

/** How the newest attempt to read a run or a problem stands. `stopped` reached its cap; `fix` is what to do about it, if anything. */
export interface RunReading {
    tone: 'waiting' | 'running' | 'read' | 'stopped' | 'failed';
    text: string;
    fix: string | null;
}

/** `press`: what the button that reads it again is called. */
export function run_reading({ reflection, session }: Pick<LessonRun, 'reflection' | 'session'>, press = REFLECT): RunReading {
    if (reflection === null) return { tone: 'waiting', text: 'Not read yet', fix: null };
    const { state, reason, lesson } = reflection;
    switch (state) {
        case 'running':
            if (reflection.sent_at === null) return { tone: 'running', text: 'Queued: one is read at a time', fix: null };
            return { tone: 'running', text: session ? `Being read in ${session}` : 'Being read…', fix: null };
        case 'lesson':
            return { tone: 'read', text: `Gave the lesson ${lesson}`, fix: null };
        case 'same_as':
            return { tone: 'read', text: `Showed the lesson ${lesson} again`, fix: null };
        case 'none':
            return { tone: 'read', text: NONE_WORDS[reason as LessonNoneReason], fix: null };
        case 'failed': {
            const { why, fix: words } = FAILED_WORDS[reason as LessonFailedReason];
            const fix = words.replace(REFLECT, press);
            return lesson_run_stopped({ reflection })
                ? { tone: 'stopped', text: `Stopped: ${why}. Used ${attempt_usage(reflection)}`, fix }
                : { tone: 'failed', text: `Not read: ${why}`, fix };
        }
    }
}

/** What an attempt used, in a review's words. */
export function attempt_usage({ sent_at, ended_at, usage }: Pick<LessonReflection, 'sent_at' | 'ended_at' | 'usage'>): string {
    return usage_text({ sent_at, ended_at, usage });
}

/** REFLECT on one run, at the rev the operator read. */
export function make_reflect({ run, rev }: Pick<LessonRun, 'run' | 'rev'>): LessonAction {
    return { action: 'reflect', run, if_rev: rev };
}

/** What REFLECT on one run starts. */
export function reflect_cost({ friction }: Pick<LessonRun, 'friction'>): string {
    return friction ? 'Starts one session, on your plan' : 'No question, correction or failing check on record: starts no session';
}

/** What the second press of REFLECT ALL does. `older`: runs that are not on this page yet. */
export function reflect_all_text({ runs, sessions }: ReturnType<typeof make_reflect_all>, older: boolean): string {
    const cost =
        sessions === 0 ? 'no session' : sessions === 1 ? '1 session, on your plan' : `${sessions} sessions on your plan, one after another`;
    return `Press again to read ${plural(runs.length, 'run')}: ${cost}.${older ? ' Older runs are not among them.' : ''}`;
}

/** REFLECT ALL on these: the runs a press can start, as many as one press takes, and how many of them start a session. */
export function make_reflect_all(runs: readonly LessonRun[]): { runs: { run: string; if_rev: number }[]; sessions: number } {
    const ready = runs.filter(lesson_can_reflect).slice(0, LESSONS_PAGE_MAX);
    return { runs: ready.map(({ run, rev }) => ({ run, if_rev: rev })), sessions: ready.filter(({ friction }) => friction).length };
}

// ── a lesson ─────────────────────────────────────────────────────────────────

/** What a lesson says, in one line. */
export const lesson_line = ({ cue, lesson }: Pick<LessonRecord, 'cue' | 'lesson'>): string => `When ${cue}: ${lesson}`;

/** One that is given to steps, or may be: what keeps recurring among these is worth a decision. */
const is_live = ({ state }: LessonRecord): boolean => state === 'draft' || state === 'kept' || state === 'paused';

/** How many times a run or a problem taught it again, and when it last came back after it became code (0: it did not). */
const times_again = ({ again, again_problems }: LessonRecord): number => again + (again_problems?.problems ?? 0);
const came_back_at = ({ came_back, came_back_problems }: LessonRecord): number => Math.max(came_back?.at ?? 0, came_back_problems?.at ?? 0);

/**
 * The order they are drawn in: one that came back after it became code, then what keeps recurring, in the most runs first, then the
 * rest as the bridge sent them, newest first. Those that became code go by when they did.
 */
export function in_order(tab: LessonsTab, lessons: readonly LessonRecord[]): LessonRecord[] {
    const place = (lesson: LessonRecord): number[] => {
        const { runs = 0, applied } = lesson;
        const recurs = is_live(lesson) && lesson_is_recurring(lesson);
        return [
            came_back_at(lesson),
            recurs ? 1 : 0,
            recurs ? runs : 0,
            recurs ? times_again(lesson) : 0,
            tab === 'applied' ? (applied?.at ?? 0) : 0,
        ];
    };
    return lessons
        .map((lesson) => ({ lesson, at: place(lesson) }))
        .sort((a, b) => b.at.map((there, i) => there - (a.at[i] ?? 0)).find((by) => by !== 0) ?? 0)
        .map(({ lesson }) => lesson);
}

/** `Keeps recurring: in 5 runs, taught again by 2 later runs`, or null while it does not. */
export function recurring_text(lesson: LessonRecord): string | null {
    if (!is_live(lesson) || !lesson_is_recurring(lesson)) return null;
    const { runs = 0, again, again_problems } = lesson;
    const taught = [again ? plural(again, 'later run') : '', again_problems ? plural(again_problems.problems, 'reported problem') : ''];
    const by = taught.filter(Boolean).join(' and ');
    return `Keeps recurring: ${[runs ? `in ${plural(runs, 'run')}` : '', by && `taught again by ${by}`].filter(Boolean).join(', ')}`;
}

/**
 * That later runs taught it again after it became code, or that a problem which taught it was reported again: the code did not hold.
 * Null while neither did.
 */
export function came_back_text(
    { came_back, came_back_problems }: Pick<LessonRecord, 'came_back' | 'came_back_problems'>,
    ago: (at: number) => string
): string | null {
    const said: string[] = [];
    if (came_back) {
        const { runs, run, at } = came_back;
        said.push(`${runs === 1 ? `${run} taught it again` : `${runs} later runs taught it again, the newest ${run}`}, ${ago(at)}`);
    }
    if (came_back_problems) {
        const { problems, at } = came_back_problems;
        said.push(`${problems === 1 ? 'its problem was' : `${problems} of its problems were`} reported again, ${ago(at)}`);
    }
    return said.length ? `Came back after it was applied: ${said.join('; ')}` : null;
}

/** `Kept · 12 days left`. Only a kept lesson says its date: the rest reach no brief. */
export function standing_text(lesson: Pick<LessonRecord, 'state' | 'expires_at' | 'applied'>, now: number): string {
    const standing = lesson_standing(lesson, now);
    if (standing !== 'kept' || lesson.expires_at === null) return standing_word(lesson, now);
    const left = days(lesson.expires_at - now);
    return `${STANDING_WORDS.kept} · ${left === 0 ? 'under a day' : plural(left, 'day')} left`;
}

export const VERDICT_WORDS: Readonly<Record<LessonVerdict, string>> = {
    helped: 'Helped',
    hurt: 'Hurt',
    no_effect: 'No effect',
    confounded: 'Cannot tell',
};

export const CONFIDENCE_WORDS: Readonly<Record<LessonConfidence, string>> = {
    high: 'High confidence',
    medium: 'Medium confidence',
    low: 'Low confidence',
};

/** What one history entry did. Its reason and words are drawn beside it. */
export function entry_text(entry: LessonEntry): string {
    if (entry.kind === 'drafted') return 'Drafted';
    if (entry.kind === 'reported') return `Reported wrong by ${entry.run} ${entry.step}`;
    if (entry.kind === 'claimed') return 'Pull request opened';
    if (entry.decision === 'renew') return 'Renewed';
    if (entry.decision === 'applied') return `${STANDING_WORDS[entry.from]} → Applied`;
    return `${STANDING_WORDS[entry.from]} → ${STANDING_WORDS[entry.to]}`;
}

/** Where a lesson applies, in a match's words: `store/** · says “column”`. */
export function scope_text({ paths, terms }: LessonScope): string {
    return [...paths, ...terms.map((term) => `says “${term}”`)].join(' · ');
}

/** Why a scope fits a step: `store/** fits store/schema.sql · says “column”`. */
export function match_text({ paths, terms }: LessonMatch): string {
    return [...paths.map(({ glob, path }) => `${glob} fits ${path}`), ...terms.map((term) => `says “${term}”`)].join(' · ');
}

type UsedArm = Exclude<LessonArm, 'no_match'>;
const ARM_HEADINGS: Readonly<Record<UsedArm, (steps: string) => string>> = {
    given: (steps) => `GIVEN TO ${steps}`,
    held_out: (steps) => `HELD BACK FROM ${steps}, TO COMPARE`,
};

/** One step that got the lesson or went without it. */
export interface LessonUse {
    step: LessonAssignment;
    /** The rev it was given, or would have been. */
    rev: number;
    /** What matched. */
    why: string;
    /** The revs of its wrong reports, newest first. Their reasons are in the history, under the same revs. */
    reports: number[];
}

/**
 * Where a lesson went: the steps that were given it, then those held back, newest first, each group there only when it has
 * any. How a step ended is not said here, on purpose: two or three steps prove nothing, and the comparison has rules of its
 * own, owned by `bridge/tldrack/lessons/compare.py`.
 *
 * A row says nothing of whether its run goes on, because an assignment does not know. So its words hold after the end too.
 */
export function lesson_uses(
    id: string,
    { assignments, given, held_out }: NonNullable<LessonsDetail['steps']>,
    history: readonly LessonEntry[]
): { arm: UsedArm; heading: string; uses: LessonUse[] }[] {
    const totals: Readonly<Record<UsedArm, number>> = { given, held_out };
    return (['given', 'held_out'] as const)
        .filter((arm) => totals[arm] > 0)
        .map((arm) => {
            const uses = assignments.flatMap((step) => {
                const named = step.arm === arm ? step.lessons.find((lesson) => lesson.id === id) : undefined;
                if (!named) return [];
                const reports = history.filter((entry) => entry.kind === 'reported' && entry.run === step.run && entry.step === step.step);
                return [{ step, rev: named.rev, why: match_text(named.match), reports: reports.map(({ rev }) => rev) }];
            });
            const newest = uses.length < totals[arm] ? ` · THE NEWEST ${uses.length}` : '';
            return { arm, heading: `${ARM_HEADINGS[arm](plural(totals[arm], 'STEP').toUpperCase())}${newest}`, uses };
        });
}

/** The wrong reports that the history read so far does not reach, or null when it holds them all. */
export function older_reports_text({ reports }: Pick<LessonRecord, 'reports'>, history: readonly LessonEntry[]): string | null {
    const older = reports - history.filter(({ kind }) => kind === 'reported').length;
    return older > 0 ? `${plural(older, 'older wrong report')} not read yet: press OLDER HISTORY.` : null;
}

/** Steps that no lesson can list, because choosing theirs failed. Null when there are none, or it is not known. */
export function unassigned_text(unassigned: number | undefined): string | null {
    if (!unassigned) return null;
    return `${plural(unassigned, 'step')} started with no choice of lessons, because making it failed. No lesson lists ${unassigned === 1 ? 'it' : 'them'}.`;
}

// ── do lessons help? ─────────────────────────────────────────────────────────

/** One arm's figure. The bridge has none: it is drawn as MISSING_FIGURE, and `note` says why. */
interface ComparisonCell {
    figure: number | typeof MISSING_FIGURE;
    note?: string;
}
export interface ComparisonRow {
    label: string;
    title: string;
    /** With lessons, then without. */
    cells: ComparisonCell[];
}

const MISSING_FIGURE = '—';
/** `none`: why the bridge may have no figure for it. */
type ArmRow = [key: Exclude<keyof LessonComparedArm, 'checked'>, label: string, title: string, none?: string];
const ENDS: ArmRow[] = [
    ['steps', 'Steps', 'Steps that a lesson fits: two of every three are given it, one goes without'],
    ['clean', 'Clean', 'Finished with no correction after the worker first called it ready'],
    ['corrected', 'Corrected', 'Finished after at least one correction'],
    ['unknown', 'Unknown', 'Finished, with no record of whether it was corrected. In no share'],
    ['abandoned', 'Abandoned', 'Given up. In no share'],
    ['open', 'Still open', 'Not finished yet'],
];
const BESIDE: ArmRow[] = [
    ['questions', 'Questions', 'Questions its finished steps asked'],
    ['hours_to_merge', 'Hours to merge', 'Median, from the first start of a step to its merge', 'none merged'],
    ['failing', 'Failing checks', 'Finished steps with a failing check, of those with checks seen', 'no checks seen'],
    ['wrong', 'Reported wrong', 'Times a worker reported that a lesson it was given is wrong', 'had none to report'],
];

/**
 * The two arms side by side: how their steps ended, which the bridge's words are about, and `beside` it what nothing is
 * claimed of. Every figure is the bridge's own. Null before a worker has read a lesson: no step counts yet, so a 0 would
 * say that none was assigned. A result has only steps that ended, so it has no row for the open ones.
 */
export function comparison_rows({ state, arms }: LessonComparison): { ends: ComparisonRow[]; beside: ComparisonRow[] } | null {
    if (state === 'not_started') return null;
    const draw = ([key, label, title, none]: ArmRow): ComparisonRow => ({
        label,
        title,
        cells: [arms.given, arms.held_out].map((arm) => {
            const of_checked = key === 'failing';
            const figure = of_checked && arm.checked === 0 ? null : arm[key];
            if (figure === null) return { figure: MISSING_FIGURE, note: none };
            return of_checked ? { figure, note: `of ${plural(arm.checked, 'step')}` } : { figure };
        }),
    });
    return { ends: ENDS.filter(([key]) => key !== 'open' || state !== 'reached').map(draw), beside: BESIDE.map(draw) };
}

/** Steps that finished once the result was fixed, or null with none. */
export function later_text({ later }: Pick<LessonComparison, 'later'>): string | null {
    return later ? `${plural(later, 'step')} finished later: not in this result.` : null;
}

/** What a scope preview found, and `broad` when it fits so many steps that it says little about any. */
export function preview_text(reply: Pick<LessonPreviewReply, 'steps' | 'matched'>): { text: string; broad: boolean } {
    if (reply.steps === 0) return { text: 'There are no past steps to try it on', broad: false };
    const broad = lesson_scope_is_broad(reply);
    return {
        text: `Fits ${reply.matched} of ${plural(reply.steps, 'past step')}${broad ? '. That is over a third: narrow it' : ''}`,
        broad,
    };
}

/** The decisions that apply to a lesson in `state`. */
export function decisions_for(state: LessonState): LessonDecision[] {
    return LESSON_DECISIONS.filter((decision) => lesson_next_state(state, decision) !== null);
}

// ── deciding ─────────────────────────────────────────────────────────────────

type Refused = { ok: false; error: string };
type Made = { ok: true; action: LessonAction } | Refused;

export const same_scope = (scope: LessonScope, other: LessonScope): boolean =>
    JSON.stringify([scope.paths, scope.terms]) === JSON.stringify([other.paths, other.terms]);
const said = (lines: readonly string[]): string[] => lines.map((line) => line.trim()).filter(Boolean);

const SCOPE_ERROR = 'The scope needs a path or a term, each once. A path is a glob from the repository’s root, such as src/**.';
const FIELD_ERRORS: Readonly<Record<string, string>> = {
    cue: 'The cue must be one line of plain text.',
    lesson: 'The lesson must be one line of plain text.',
    scope: SCOPE_ERROR,
};

/** A scope as the form's two fields hold it: one path or one term to a line. */
export function scope_of(paths: string, terms: string): LessonScope {
    return { paths: said(paths.split('\n')), terms: said(terms.split('\n')) };
}

/** Try a scope on past steps. It always names the scope, so its answer says what it is about after the lesson changes. */
export function make_preview(scope: LessonScope): { ok: true; command: LessonsCommand } | Refused {
    const parsed = lesson_scope_schema.safeParse(scope);
    return parsed.success ? { ok: true, command: { do: 'preview', scope: parsed.data } } : { ok: false, error: SCOPE_ERROR };
}

/**
 * KEEP as the form has it, at the rev of `lesson`. Only what differs from `lesson` is sent, so a draft that needs no edit
 * is one press, and a form carried over a conflict does not undo an edit it never touched.
 */
export function make_keep(lesson: LessonRecord, form: LessonWords): Made {
    const cue = form.cue.trim();
    const text = form.lesson.trim();
    const scope = { paths: said(form.scope.paths), terms: said(form.scope.terms) };
    if (cue === '' || text === '') return { ok: false, error: 'Write a cue and a lesson.' };
    const edit = {
        ...(cue !== lesson.cue ? { cue } : {}),
        ...(text !== lesson.lesson ? { lesson: text } : {}),
        ...(same_scope(scope, lesson.scope) ? {} : { scope }),
    };
    if (lesson_edited(lesson, edit) === null) {
        return { ok: false, error: `The cue and the lesson are at most ${LESSON_DRAFT_MAX} characters together.` };
    }
    const parsed = lesson_keep_schema.safeParse({ action: 'keep', id: lesson.id, if_rev: lesson.rev, ...edit });
    if (parsed.success) return { ok: true, action: parsed.data };
    return { ok: false, error: FIELD_ERRORS[String(parsed.error.issues[0]?.path[0])] ?? 'That cannot be kept as written.' };
}

/** DROP, RENEW or RETIRE at the rev the operator read. The reason is theirs and optional; nothing fills it in. */
export function make_decision(
    { id, rev }: Pick<LessonRecord, 'id' | 'rev'>,
    action: Exclude<LessonDecision, 'keep'>,
    reason: string
): Made {
    const words = reason.trim();
    const parsed = lesson_decide_schema.safeParse({ action, id, if_rev: rev, ...(words !== '' ? { reason: words } : {}) });
    return parsed.success ? { ok: true, action: parsed.data } : { ok: false, error: 'That reason is too long, or is not plain text.' };
}

// ── what came of it ──────────────────────────────────────────────────────────

/** The run, the problem or the lesson an action is about. */
function target_of(action: LessonAction): string {
    if (action.action === 'reflect') return action.run;
    return action.action === 'reflect_problem' ? action.problem : action.id;
}

/** The last press's outcome about one run or lesson; null when it was about something else. */
export function outcome_for(press: LessonsPress | null, id: string): LessonsOutcome | null {
    return press?.outcomes.find(({ sent }) => target_of(sent) === id) ?? null;
}

/** What the operator typed in an action that was not recorded, or may not have been. */
function typed(outcome: LessonsOutcome | null, id: string): LessonAction | null {
    return outcome === null || outcome.status === 'done' || target_of(outcome.sent) !== id ? null : outcome.sent;
}

/** What the KEEP form holds: the lesson as it stands, under whatever was typed and not recorded. */
export function form_words({ id, cue, lesson, scope }: LessonRecord, outcome: LessonsOutcome | null): LessonWords {
    const sent = typed(outcome, id);
    const edit = sent?.action === 'keep' ? sent : null;
    return { cue: edit?.cue ?? cue, lesson: edit?.lesson ?? lesson, scope: edit?.scope ?? scope };
}

/** The reason typed with a decision that was not recorded, or nothing. */
export function form_reason({ id }: Pick<LessonRecord, 'id'>, outcome: LessonsOutcome | null): string {
    const sent = typed(outcome, id);
    return sent !== null && 'reason' in sent ? (sent.reason ?? '') : '';
}

/** One outcome in one line. */
export function outcome_text(outcome: LessonsOutcome): string {
    switch (outcome.status) {
        case 'sending':
            return 'Sending…';
        case 'done': {
            const { current, replayed } = outcome;
            if (current.kind === 'run')
                return replayed ? 'It was pressed already.' : 'Pressed. It is read as soon as the runs before it are.';
            if (outcome.sent.action === 'renew') return 'Recorded: Renewed.';
            return `Recorded: ${current.lesson.applied ? 'Applied' : STANDING_WORDS[current.lesson.state]}.`;
        }
        case 'conflict':
            return outcome.current.kind === 'run'
                ? 'Not started: the run was read meanwhile. This is how it stands now.'
                : 'Not recorded: the lesson changed meanwhile. This is how it stands now, and what you typed is kept.';
        case 'refused':
            return `Not recorded: ${outcome.error}`;
        case 'unknown':
            return `Not confirmed: ${outcome.error}`;
    }
}

/** How a press on several runs went: `3 of 8 sent`. Null for a press on one thing. */
export function press_text(press: LessonsPress, busy: boolean): string | null {
    if (press.total === 1) return null;
    const { total, outcomes } = press;
    const over = !busy && outcomes.length < total;
    return `${outcomes.length} of ${total} sent${over ? '. It stopped there: the rest still wait' : ''}`;
}
