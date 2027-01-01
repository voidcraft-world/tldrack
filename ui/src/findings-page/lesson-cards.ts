/**
 * The LESSONS list and detail (`LessonsTab.vue`): what each lesson and each finished run is a card of, which of them wait and in
 * what order, what can be pressed on one and by which key, and which card comes next. The words of a lesson and what a press sends:
 * owned by `agent-rack/lessons-view.ts`. Where the fix of a lesson stands: owned by `fix-rows.ts` — see the note there.
 *
 * THE ORDER IS OF WHAT TO DECIDE: what came back after it was fixed, what only waits for MARK FIXED, what an agent could not do, what
 * a worker is not given any more, and then what is new. Within one state the lesson that was met in the most runs comes first.
 *
 * TWO LISTS WAIT, because they ask for two things: a lesson is decided or made code (To fix), and a finished run is read (To read).
 *
 * A KEPT LESSON WAITS TOO. Advice can be forgotten and code cannot, so a kept one is a card until it is fixed or retired.
 *
 * A BUTTON IS THERE ONLY WHEN IT CAN BE ANSWERED. A bridge from before fix jobs, or from before a lesson could be fixed, has no FIX and
 * no MARK FIXED here, because then `fix` is null and the subject settles nothing.
 *
 * A KEY IS ITS BUTTON: it does what a press on it does, second press included, and nothing when the button is not there. FIX only opens
 * the box that says what it would start.
 *
 * `now` is this browser's clock in whole seconds, and only words a lesson as expired. Pure: it runs under bare `node --test`.
 */
import type { FixJob } from '@tldrack/schemas/fixes.ts';
import { lesson_run_waits, lesson_standing, type LessonRecord, type LessonRun } from '@tldrack/schemas/lessons.ts';

import { closed_ago } from '../agent-rack/ago.ts';
import { came_back_text, decisions_for, in_order, lesson_line, run_reading, scope_text } from '../agent-rack/lessons-view.ts';
import { plural } from '../agent-rack/review-basics.ts';
import { is_unsettled, repository_name, type FixSubject, type SubjectFix } from './fix-rows.ts';
import { LANDED_WORD } from './problems-view.ts';

// ── what a card is ───────────────────────────────────────────────────────────

/** What waits for the operator, in the order of the cards. */
export const WAITING_STAGES = ['came_back', 'landed', 'ready', 'could_not', 'paused', 'expired', 'draft', 'kept', 'to_read'] as const;
/** What goes on without them, then what is over. */
const OTHER_STAGES = ['working', 'reading', 'fixed', 'retired', 'dropped', 'read'] as const;
export const CARD_STAGES = [...WAITING_STAGES, ...OTHER_STAGES] as const;
export type CardStage = (typeof CARD_STAGES)[number];

type CardHue = 'bad' | 'warn' | 'ok' | 'work' | 'idle';
const STAGE_LOOKS: Readonly<Record<CardStage, { word: string; hue: CardHue }>> = {
    came_back: { word: 'Came back', hue: 'bad' },
    landed: { word: 'Landed', hue: 'ok' },
    ready: { word: 'Ready for you', hue: 'ok' },
    could_not: { word: 'Could not', hue: 'warn' },
    paused: { word: 'Paused', hue: 'warn' },
    expired: { word: 'Expired', hue: 'warn' },
    draft: { word: 'Draft', hue: 'warn' },
    kept: { word: 'Kept', hue: 'work' },
    to_read: { word: 'Awaiting reflection', hue: 'idle' },
    working: { word: 'Working', hue: 'work' },
    reading: { word: 'Being read', hue: 'work' },
    fixed: { word: 'Fixed', hue: 'ok' },
    retired: { word: 'Retired', hue: 'idle' },
    dropped: { word: 'Dropped', hue: 'idle' },
    read: { word: 'Finished run', hue: 'idle' },
};
/** What a state is called over several cards. */
export const stage_word = (stage: CardStage): string => STAGE_LOOKS[stage].word;

interface CardLook {
    /** The id of the lesson or the run: no two share one. */
    key: string;
    stage: CardStage;
    word: string;
    hue: CardHue;
    /** It in one line. */
    line: string;
}
export interface LessonCard extends CardLook {
    kind: 'lesson';
    lesson: LessonRecord;
    subject: FixSubject;
    /** Null while the jobs are not read, and with a bridge that has none. */
    fix: SubjectFix | null;
    came_back: boolean;
}
export interface RunCard extends CardLook {
    kind: 'run';
    run: LessonRun;
}
export type Card = LessonCard | RunCard;

/** The job that is at work on it or waits for its turn, else the one whose pull request waits. */
export const job_of = ({ fix }: LessonCard): FixJob | null => fix?.jobs[0] ?? null;

/** The change that waits, or that took its place. A ready job knows it before its claim is read. */
export const change_of = ({ subject, fix }: Pick<LessonCard, 'subject' | 'fix'>): string | null =>
    fix?.jobs[0]?.pr ?? subject.fix?.ref ?? null;

function lesson_stage({ lesson, subject, fix, came_back }: Omit<LessonCard, keyof CardLook>, landed: boolean, now: number): CardStage {
    if (fix?.jobs.some(is_unsettled)) return 'working';
    if (fix ? fix.stage === 'ready' : subject.waits) return landed ? 'landed' : 'ready';
    if (came_back) return 'came_back';
    if (lesson.applied) return 'fixed';
    return fix?.short ? 'could_not' : lesson_standing(lesson, now);
}

export function lesson_card(
    lesson: LessonRecord,
    subject: FixSubject,
    fix: SubjectFix | null,
    landed: ReadonlyMap<string, string>,
    now: number
): LessonCard {
    const parts = { kind: 'lesson' as const, lesson, subject, fix, came_back: came_back_text(lesson, String) !== null };
    const stage = lesson_stage(parts, landed.get(change_of(parts) ?? '') === LANDED_WORD, now);
    const look = STAGE_LOOKS[stage];
    const word = stage === 'working' && fix?.jobs[0]?.state === 'queued' ? 'Queued' : look.word;
    return { ...parts, key: lesson.id, stage, word, hue: look.hue, line: lesson_line(lesson) };
}

export function run_card(run: LessonRun): RunCard {
    const { tone } = run_reading(run);
    const stage = lesson_run_waits(run) ? 'to_read' : tone === 'running' ? 'reading' : 'read';
    const queued = stage === 'reading' && run.reflection?.sent_at === null;
    const issue = tone === 'failed' ? 'Reflection failed' : tone === 'stopped' ? 'Reflection stopped' : null;
    const word = issue ?? (queued ? 'Queued' : STAGE_LOOKS[stage].word);
    return { kind: 'run', run, key: run.run, stage, word, hue: issue ? 'warn' : STAGE_LOOKS[stage].hue, line: run.title };
}

/** The lead that ran the work. The session reading it now is a different row. */
export function run_meta(run: LessonRun, detail = false): string {
    const { context } = run;
    const name = context?.lead_name ?? context?.lead_session;
    const lead = name && `LEAD ${name}${detail && context?.inferred ? ' (from title)' : ''}`;
    return [lead, (!name || detail) && repository_name(run.repository, []), `ended ${ago(run.ended_at)}`].filter(Boolean).join(' · ');
}

export function run_facts({ context, friction }: LessonRun): string {
    if (!context) return '';
    const { steps, merges, questions, failed_checks } = context;
    return [
        steps && plural(steps, 'step'),
        merges && plural(merges, 'merged PR'),
        questions && plural(questions, 'worker question'),
        failed_checks && plural(failed_checks, 'failed check'),
        friction && !questions && !failed_checks && 'Changes requested or made',
    ]
        .filter(Boolean)
        .join(' · ');
}

/** Every lesson as a card, in the order of what to decide. */
export function lesson_cards(
    lessons: readonly LessonRecord[],
    subject_of: (lesson: LessonRecord) => FixSubject,
    fixes: ReadonlyMap<string, SubjectFix> | null,
    landed: ReadonlyMap<string, string>,
    now: number
): LessonCard[] {
    const place = ({ stage }: Card): number => CARD_STAGES.indexOf(stage);
    return in_order(lessons)
        .map((lesson) => lesson_card(lesson, subject_of(lesson), fixes?.get(lesson.id) ?? null, landed, now))
        .sort((a, b) => place(a) - place(b));
}

export const waits = ({ stage }: Card): boolean => (WAITING_STAGES as readonly CardStage[]).includes(stage);

/** The cards that wait, by list, each in its order: the lessons, and the runs that can be read, the newest first. */
export const queues_of = (lessons: readonly LessonCard[], runs: readonly RunCard[]): { to_fix: LessonCard[]; to_read: RunCard[] } => ({
    to_fix: lessons.filter(waits),
    to_read: runs.filter(waits),
});
/** What goes on without the operator. */
export const at_work = (lessons: readonly LessonCard[], runs: readonly RunCard[]): Card[] => [
    ...lessons.filter(({ stage }) => stage === 'working'),
    ...runs.filter(({ stage }) => stage === 'reading'),
];

/** How many cards are in each state, in the order of the cards. A state with none is not there. */
export function stage_counts(cards: readonly Card[]): { stage: CardStage; count: number }[] {
    return CARD_STAGES.map((stage) => ({ stage, count: cards.filter((card) => card.stage === stage).length })).filter(
        ({ count }) => count > 0
    );
}

// ── the next one ─────────────────────────────────────────────────────────────

/**
 * The card after `from`: the first that still waits among those that came after it when it was pressed, and round again from the top.
 * So `from` itself comes last, when it waits for something else now. Null: nothing waits.
 */
export function next_key(before: readonly string[], now: readonly string[], from: string | null): string | null {
    const at = before.indexOf(from ?? '');
    const round = at < 0 ? before : [...before.slice(at + 1), ...before.slice(0, at + 1)];
    return round.find((key) => now.includes(key)) ?? now[0] ?? null;
}

// ── what can be pressed ──────────────────────────────────────────────────────

export type CardAct =
    | 'fix'
    | 'mark'
    | 'applied'
    | 'aside'
    | 'stop'
    | 'keep'
    | 'edit'
    | 'drop'
    | 'renew'
    | 'retire'
    | 'session'
    | 'lesson'
    | 'reflect'
    | 'reflect_all'
    | 'skip';

export interface CardPress {
    act: CardAct;
    text: string;
    /** What it does, for a pointer that rests on it. */
    about: string;
    key?: string;
    /** The one to press when the card reads right. */
    main?: boolean;
    /** The first press only arms it. */
    twice?: boolean;
}

const PRESSES: Readonly<Record<CardAct, CardPress>> = {
    fix: { act: 'fix', text: 'FIX', key: 'f', about: 'Shows what it would start. It starts nothing yet.' },
    mark: { act: 'mark', text: 'MARK FIXED', key: 'm', twice: true, about: 'It is not known to have landed.' },
    applied: {
        act: 'applied',
        text: 'ALREADY FIXED',
        key: 'a',
        about: 'Asks for the pull request that made it code. No later step is given the lesson.',
    },
    aside: {
        act: 'aside',
        text: 'SET ASIDE',
        twice: true,
        about: 'Its pull request stays as it is on GitHub, and FIX can be pressed again.',
    },
    stop: { act: 'stop', text: 'STOP', twice: true, about: 'The job is over. Its session stays open.' },
    keep: { act: 'keep', text: 'KEEP', key: 'k', about: 'Keep it as it stands' },
    edit: { act: 'edit', text: 'EDIT', key: 'e', about: 'Edit the cue, the lesson and where it fits, then keep it' },
    drop: { act: 'drop', text: 'DROP', key: 'd', about: 'Asks why first. It cannot be undone.' },
    renew: { act: 'renew', text: 'RENEW', key: 'n', about: 'Keep it for 60 more days from now' },
    retire: { act: 'retire', text: 'RETIRE', key: 't', about: 'Asks why first. It cannot be undone.' },
    session: { act: 'session', text: 'SHOW SESSION', about: 'Show this session on the rack' },
    lesson: { act: 'lesson', text: 'OPEN LESSON', about: 'Open the lesson that this run gave' },
    reflect: { act: 'reflect', text: 'REFLECT', key: 'r', main: true, about: 'A session reads this run and drafts at most one lesson' },
    reflect_all: { act: 'reflect_all', text: 'REFLECT ALL', twice: true, about: 'Reads every run that waits, one after another' },
    skip: { act: 'skip', text: 'SKIP', key: 's', about: 'Leave it as it is and show the next one' },
};

/** What the page knows beside the card. */
export interface CardPlace {
    /** The session that has it is a live row of the rack. */
    has_session: boolean;
    /** Runs that one press on REFLECT ALL takes. */
    runs: number;
    /** It is among those that wait, and how many others do. */
    is_waiting: boolean;
    others: number;
}

function lesson_presses(card: LessonCard, { has_session }: CardPlace): CardPress[] {
    const { lesson, subject, fix, stage, came_back } = card;
    const job = job_of(card);
    const made: CardPress[] = [];
    if (job && has_session) made.push(PRESSES.session);
    if (job && is_unsettled(job)) made.push(PRESSES.stop);
    if (subject.settles) {
        const landed = stage === 'landed';
        made.unshift({
            ...PRESSES.mark,
            main: landed,
            about: landed ? 'It has landed. No later step is given the lesson.' : PRESSES.mark.about,
        });
    }
    if (job && !is_unsettled(job)) made.push(PRESSES.aside);
    const decisions = decisions_for(lesson.state).flatMap((decision): CardPress[] =>
        decision === 'keep' ? [{ ...PRESSES.keep, main: true }, PRESSES.edit] : [PRESSES[decision]]
    );
    if (fix?.can_fix)
        made.push({ ...PRESSES.fix, main: !decisions.some(({ main }) => main), text: fix.short || came_back ? 'FIX AGAIN' : 'FIX' });
    // A change that no fix job made: nothing claims it, so the operator names it.
    if (subject.rest === 'todo' && !subject.waits && !job) made.push(PRESSES.applied);
    return [...made, ...decisions];
}

function run_presses({ run, stage }: RunCard, { has_session, runs }: CardPlace): CardPress[] {
    if (stage === 'to_read') return [PRESSES.reflect, ...(runs > 1 ? [{ ...PRESSES.reflect_all, text: `REFLECT ALL · ${runs}` }] : [])];
    if (stage === 'reading') return has_session ? [PRESSES.session] : [];
    return run.reflection?.lesson ? [{ ...PRESSES.lesson, main: true }] : [];
}

/** The buttons under a card, in order. SKIP is last, and leads back to what waits from a card that does not. */
export function presses_of(card: Card, place: CardPlace): CardPress[] {
    const made = card.kind === 'lesson' ? lesson_presses(card, place) : run_presses(card, place);
    if (!place.is_waiting) return [...made, { ...PRESSES.skip, text: 'CLOSE', about: 'Back to what waits for you' }];
    return place.others > 0 ? [...made, PRESSES.skip] : made;
}

/** The press that a key stands for. None with a modifier, and none while the key is held down. */
export function press_for_key(
    {
        key,
        repeat,
        ctrlKey,
        metaKey,
        altKey,
        shiftKey,
    }: Pick<KeyboardEvent, 'key' | 'repeat' | 'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey'>,
    presses: readonly CardPress[]
): CardPress | null {
    if (repeat || ctrlKey || metaKey || altKey || shiftKey) return null;
    return presses.find((press) => press.key === key.toLowerCase()) ?? null;
}

// ── finding an old one ───────────────────────────────────────────────────────

/** What a search looks through, by the record that was read. */
const texts = new WeakMap<LessonRecord, string>();
function text_of(lesson: LessonRecord): string {
    const known = texts.get(lesson);
    if (known !== undefined) return known;
    const { id, why, scope, repository, run, problem, claim, applied, wrong } = lesson;
    const parts = [id, lesson_line(lesson), why, scope_text(scope), repository, run, problem, claim?.link, applied?.link, wrong?.reason];
    const text = parts.filter(Boolean).join('\n').toLowerCase();
    texts.set(lesson, text);
    return text;
}

function run_text({ run, title, repository, context, session }: LessonRun): string {
    return [run, title, repository, context?.lead_name, context?.lead_session, context?.report, context?.first_step, session]
        .join(' ')
        .toLowerCase();
}

/** The rows with every word of `query` in their text or their state. No word finds them all. */
export function search_cards<T extends Card>(cards: readonly T[], query: string): T[] {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) return [...cards];
    return cards.filter((card) => {
        const text = card.kind === 'lesson' ? text_of(card.lesson) : run_text(card.run);
        return words.every((one) => text.includes(one) || card.word.toLowerCase().includes(one));
    });
}

// ── how one comes to be ──────────────────────────────────────────────────────

/** The four steps from a finished run to code, with how many wait at each. */
export function path_steps(cards: readonly Card[]): { press: string; about: string; count: number }[] {
    const count = (...stages: CardStage[]): number => cards.filter(({ stage }) => stages.includes(stage)).length;
    return [
        { press: 'REFLECT', about: 'reads a finished run', count: count('to_read') },
        { press: 'KEEP', about: 'or drop its draft', count: count('draft') },
        { press: 'FIX', about: 'makes it code', count: count('kept') },
        { press: 'HISTORY', about: 'after a verified merge', count: count('ready', 'landed') },
    ];
}

// ── text ─────────────────────────────────────────────────────────────────────

/** Text with what stands in backticks apart, without them. One that is not closed stays as it is written. */
export function code_parts(text: string): { code: boolean; text: string }[] {
    return text
        .split(/`([^`\n]+)`/)
        .map((part, i) => ({ code: i % 2 === 1, text: part }))
        .filter((part) => part.text !== '');
}

/** `9h ago`, for a time of the bridge in seconds. */
export function ago(at: number): string {
    const short = closed_ago(at, Date.now());
    return short === 'now' ? 'just now' : `${short} ago`;
}
/** The time itself, for who points at it. */
export const when = (at: number): string => new Date(at * 1000).toLocaleString();
