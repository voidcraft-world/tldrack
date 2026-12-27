/**
 * The rack's one panel of what waits for the operator (`ReviewCounts.vue`): when the bridge is asked, and what the panel
 * says. The findings and lessons themselves are on the findings page.
 *
 * COUNTS ONLY. While its switch is on, each part asks its counts route every REVIEW_COUNTS_POLL_MS, and that is all: no
 * route that holds a finding's, a lesson's or a note's text is asked from the rack. One read of `GET /features` answers for
 * every switch of the page (`feature-switches.ts`). Resting while hidden, late answers and an older bridge: owned by
 * `section-reads.ts` — see the notes there.
 *
 * ZERO IS WHAT THE BRIDGE SAID, AND NOTHING ELSE. Off, not read yet, an older bridge and a failed read each have words of
 * their own, and "Nothing waits" is said only when every part that is on was counted.
 *
 * NO PANEL while every section of the page is off, or before the switches were read. With one on, whatever it is, there is
 * a panel, because its button is the rack's way to that section.
 *
 * `runner_on` is the page's one reading of the script runner's switch: the LAUNCH fork's RUNNER is drawn from it
 * (`RackPayload.script_runner`).
 *
 * Off the first paint: owned by `shared-memory-client.ts` — see the note there. Free of the DOM, like `devices-client.ts`:
 * it runs under bare `node --test`.
 */
import type { z } from 'zod';

import {
    FINDINGS_COUNTS_ROUTE,
    finding_counts_reply_schema,
    finding_error_reply_schema,
    type FindingCounts,
} from '@tldrack/schemas/findings.ts';
import {
    LESSONS_COUNTS_ROUTE,
    LESSONS_FEATURE,
    lesson_counts_reply_schema,
    lesson_error_reply_schema,
    type LessonCounts,
} from '@tldrack/schemas/lessons.ts';

import { SECTION_SWITCHES, type PageTabId } from '../findings-page/page-tabs.ts';
import { create_feature_switches } from './feature-switches.ts';
import { SCRIPT_RUNNER_FEATURE } from './launch-fork.ts';
import { watch_page_return } from './page-return.ts';
import { count_of, create_section_reads, type SectionCount, type SectionReadsDeps } from './section-reads.ts';
import type { SectionBrowserDeps, SectionOwnerDeps } from './switched-section.ts';

export const REVIEW_COUNTS_POLL_MS = 15_000;
const SHARED_MEMORY_FEATURE = SECTION_SWITCHES[0].key;

// ── asking ───────────────────────────────────────────────────────────────────

/** `off`: its switch is not on, so it was not asked. */
export type WaitingCount<Counts> = { status: 'off' } | SectionCount<Counts>;

/** The payload's `review_counts`: numbers, and why there is none. Plain data: it crosses to a framed rack. */
export interface ReviewCountsView {
    findings: WaitingCount<FindingCounts>;
    lessons: WaitingCount<LessonCounts>;
}

export interface ReviewCountsOwner {
    /** Undefined while there is no panel (file header). */
    view: () => ReviewCountsView | undefined;
    /** The script runner is on for this rack. Off, and not read yet, are false. */
    runner_on: () => boolean;
    dispose: () => void;
}

/** One counts route, asked while `enabled`. */
function create_count<Counts, Code extends string>(
    deps: SectionBrowserDeps,
    route: string,
    schema: z.ZodType<Counts>,
    refusals: SectionReadsDeps<Code>['refusals']
) {
    let count: SectionCount<Counts> = { status: 'loading' };
    const reads = create_section_reads({
        ...deps,
        refusals,
        pace: () => REVIEW_COUNTS_POLL_MS,
        poll: () =>
            void reads.ask_quiet(
                'poll',
                () => reads.read(route, '', schema),
                (result) => (count = reads.closed([result]) ?? count_of(result))
            ),
        signature: () => JSON.stringify(count),
        forget: () => {},
        forget_count: () => (count = { status: 'loading' }),
    });
    return {
        view: (): WaitingCount<Counts> => (deps.enabled() ? count : { status: 'off' }),
        ...reads.controls,
    };
}

export function create_review_counts_owner(deps: SectionOwnerDeps): ReviewCountsOwner {
    const visible = deps.visible ?? (() => !document.hidden);
    const is_on = (key: string): boolean => switches.state()?.includes(key) === true;
    const part = (key: string): SectionBrowserDeps => ({
        ...deps,
        visible,
        enabled: () => is_on(key),
        on_failure: () => void switches.tick(),
    });
    const findings = create_count(
        part(SHARED_MEMORY_FEATURE),
        FINDINGS_COUNTS_ROUTE,
        finding_counts_reply_schema,
        finding_error_reply_schema
    );
    const lessons = create_count(part(LESSONS_FEATURE), LESSONS_COUNTS_ROUTE, lesson_counts_reply_schema, lesson_error_reply_schema);
    const counts = [
        { key: SHARED_MEMORY_FEATURE, count: findings, was_on: false },
        { key: LESSONS_FEATURE, count: lessons, was_on: false },
    ];
    const switches = create_feature_switches({
        ...deps,
        keys: SECTION_SWITCHES.map(({ key }) => key),
        wanted: visible,
        on_change: () => {
            for (const one of counts) {
                const on = is_on(one.key);
                if (on === one.was_on) continue; // another switch moved
                one.was_on = on;
                if (on) one.count.refresh();
                else one.count.reset();
            }
            deps.on_change();
        },
    });
    // Coming back reads at once: the other half of resting while hidden (`page-return.ts` owns why).
    const stop_return = watch_page_return((how) => {
        if (how !== 'visible') return;
        void switches.tick();
        for (const { count } of counts) count.refresh();
    });
    switches.start();
    return {
        view: () => (switches.state()?.length ? { findings: findings.view(), lessons: lessons.view() } : undefined),
        runner_on: () => is_on(SCRIPT_RUNNER_FEATURE),
        dispose: () => {
            stop_return();
            switches.stop();
            for (const { count } of counts) count.dispose();
        },
    };
}

// ── saying ───────────────────────────────────────────────────────────────────

/** One number that is not zero, and the tab it opens. */
interface WaitingLine {
    id: 'came_back' | 'fix_waits' | 'open' | 'runs' | 'drafts';
    tab: PageTabId;
    text: string;
    title: string;
}

export interface ReviewCountsText {
    lines: WaitingLine[];
    /** The quiet line: that nothing waits, what is off, and what could not be counted. Empty when `lines` says it all. */
    note: string;
    /** Something that is on has no number, and not because it is still being counted. */
    warn: boolean;
}

const some = (count: number, one: string, more: string): string => `${count} ${count === 1 ? one : more}`;

function finding_lines({ problems }: FindingCounts): WaitingLine[] | null {
    if (problems === undefined) return null; // a bridge from before problems
    const { came_back, fix_waits, open } = problems;
    const line = (id: WaitingLine['id'], count: number, text: string, title: string) =>
        count > 0 ? [{ id, tab: 'findings' as const, text, title }] : [];
    return [
        ...line('came_back', came_back, some(came_back, 'problem came back', 'problems came back'), 'Reported again after you settled it'),
        ...line(
            'fix_waits',
            fix_waits,
            some(fix_waits, 'fix to confirm', 'fixes to confirm'),
            'A pull request says that it fixes the problem'
        ),
        ...line('open', open, some(open, 'problem to review', 'problems to review'), 'Reported by agents, and nothing decided yet'),
    ];
}

function lesson_lines({ waiting, drafts, stopped = 0 }: LessonCounts): WaitingLine[] {
    const lines: WaitingLine[] = [];
    if (waiting > 0) {
        const cap = stopped > 0 ? ` · ${stopped} stopped at ${stopped === 1 ? 'its' : 'their'} cap` : '';
        const text = `${some(waiting, 'run waits', 'runs wait')} for a reflection${cap}`;
        lines.push({ id: 'runs', tab: 'lessons', text, title: 'Finished LEAD runs that nothing was learned from yet' });
    }
    if (drafts > 0) {
        const text = some(drafts, 'lesson draft to keep or drop', 'lesson drafts to keep or drop');
        lines.push({ id: 'drafts', tab: 'lessons', text, title: 'No worker is given a draft until you keep it' });
    }
    return lines;
}

/** Why a part has no number, as a sentence. `lines` null: it was counted, and not by problem. */
function why_none(name: string, count: WaitingCount<unknown>, lines: WaitingLine[] | null): string {
    switch (count.status) {
        case 'off':
            return `${name} are off.`;
        case 'loading':
            return `${name}: counting…`;
        case 'missing':
            return `${name}: not on this bridge.`;
        case 'failed':
            return `${name} could not be counted.`;
        case 'ready':
            return lines === null ? `${name}: this bridge is too old to say how many wait.` : '';
    }
}

export function review_counts_text({ findings, lessons }: ReviewCountsView): ReviewCountsText {
    const of_findings = findings.status === 'ready' ? finding_lines(findings.counts) : null;
    const of_lessons = lessons.status === 'ready' ? lesson_lines(lessons.counts) : null;
    const lines = [...(of_findings ?? []), ...(of_lessons ?? [])];
    const unknown = [[findings.status, of_findings] as const, [lessons.status, of_lessons] as const].filter(
        ([status, counted]) => counted === null && status !== 'off'
    );
    const both_off = findings.status === 'off' && lessons.status === 'off';
    const why = both_off
        ? ['Findings and lessons are off.']
        : [why_none('Findings', findings, of_findings), why_none('Lessons', lessons, of_lessons)];
    const nothing = lines.length === 0 && unknown.length === 0 && !both_off;
    return {
        lines,
        note: [nothing ? 'Nothing waits for you.' : '', ...why].filter(Boolean).join(' '),
        warn: unknown.some(([status]) => status !== 'loading'),
    };
}
