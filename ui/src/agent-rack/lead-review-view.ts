/**
 * A run's reviews in words: what a coordinator may have reviewed and what came of each one, for the PLAN card
 * (`PlanReviews.vue`) on the rack and on the PLANS page. What a run may review, and what each state means: owned by
 * `schemas/src/lead.ts` § A run's reviews — see the note there. The choice before a launch: `plans/plans-model.ts`.
 *
 * WHAT IS NOT KNOWN IS SAID, as in `review-view.ts`: a run whose bridge did not say is never called manual only, a cost
 * nobody reported is not zero, and a finished review with defects is not clean.
 *
 * Imported only by that component: `review-basics.ts` owns why. Free of the DOM: it runs under bare `node --test`.
 */
import type { LeadReviewSummary, LeadRun, LeadRunReviews } from '@tldrack/schemas/lead.ts';
import { plural, review_usd_max, usd } from './review-basics.ts';
import { CLEAN_WORDS, INCOMPLETE_WORDS, UNAVAILABLE_WORDS, short_revision } from './review-words.ts';

/** One review of one target, or a chosen target with none yet. */
export interface RunReviewLine {
    key: string;
    /** The plan step it is about; null for the final review of the whole run. */
    step: string | null;
    /** `commit c0c0c0c0c0`; null while there is nothing to review. */
    revision: string | null;
    text: string;
    /** `warn`: something to read or to know. */
    tone: 'quiet' | 'good' | 'warn';
    /** The review to open, when the bridge stored one, and whether it has a report. */
    review: string | null;
    has_report: boolean;
}

export interface RunReviews {
    run: string;
    /** `manual`: none was chosen. `not_told`: this page does not know. */
    state: 'manual' | 'not_told' | 'chosen';
    head: string;
    /** More reviews were used than the run was given. */
    over: boolean;
    /** In the order the steps were chosen, the final review last; of one target, the newest first. */
    lines: RunReviewLine[];
}

const cost = (list_usd: number | null): string => (list_usd === null ? 'cost not known' : `${usd(list_usd)} at list price`);

const SKIP_WORDS: Readonly<Record<Extract<LeadReviewSummary, { state: 'skipped' }>['reason'], string>> = {
    ...UNAVAILABLE_WORDS,
    calls_used: 'this run has used all its reviews',
    plan_changed: 'the plan no longer has this step',
    ambiguous_step: 'the delivered work could not be tied to one chosen step',
};

function summary_words(summary: LeadReviewSummary): Pick<RunReviewLine, 'text' | 'tone'> {
    switch (summary.state) {
        case 'pending':
            return { text: summary.review === null ? 'Starting' : 'Running', tone: 'quiet' };
        case 'skipped':
            return { text: `Not run: ${SKIP_WORDS[summary.reason]} · nothing used`, tone: 'warn' };
        case 'finished': {
            const { defects, improvements } = summary.counts;
            const found = [
                defects ? plural(defects, 'confirmed defect') : CLEAN_WORDS,
                improvements ? plural(improvements, 'optional improvement') : '',
            ];
            return { text: [...found, cost(summary.list_usd)].filter(Boolean).join(' · '), tone: defects ? 'warn' : 'good' };
        }
        default: {
            const why = summary.reason === 'wait_over' ? 'the coordinator went on before it ended' : INCOMPLETE_WORDS[summary.reason];
            const defects = summary.counts?.defects ? plural(summary.counts.defects, 'confirmed defect') : '';
            return {
                text: [`Incomplete: ${why}`, defects, summary.sent ? cost(summary.list_usd) : 'nothing used'].filter(Boolean).join(' · '),
                tone: 'warn',
            };
        }
    }
}

const target_step = ({ target }: LeadReviewSummary): string | null => (target.kind === 'step' ? target.step : null);

function review_lines({ choice, summaries }: LeadRunReviews): RunReviewLine[] {
    const targets: (string | null)[] = [...choice.steps, ...(choice.final ? [null] : [])];
    return targets.flatMap((step): RunReviewLine[] => {
        const mine = summaries.filter((summary) => target_step(summary) === step);
        if (mine.length === 0) {
            const text = step === null ? 'Waiting for the run’s last step' : 'Waiting for its work';
            return [{ key: `${step ?? 'final'} none`, step, revision: null, text, tone: 'quiet', review: null, has_report: false }];
        }
        return mine.map((summary) => ({
            key: `${step ?? 'final'} ${summary.revision}`,
            step,
            revision: short_revision(summary.revision),
            ...summary_words(summary),
            review: summary.state === 'skipped' ? null : summary.review,
            has_report: (summary.state === 'finished' || summary.state === 'incomplete') && summary.counts !== null,
        }));
    });
}

/** What a run may review and what came of it. Null reviews are the operator's "manual only"; undefined ones are not told. */
export function run_reviews(run: Pick<LeadRun, 'id' | 'reviews'>): RunReviews {
    const { id, reviews } = run;
    if (reviews === undefined) {
        const head = 'This bridge does not say which reviews this run may use';
        return { run: id, state: 'not_told', head, over: false, lines: [] };
    }
    if (reviews === null)
        return { run: id, state: 'manual', head: 'Manual only: the coordinator starts no review', over: false, lines: [] };
    const { choice, calls_used } = reviews;
    const over = calls_used > choice.calls_max;
    const head = `${calls_used} of ${choice.calls_max} used${over ? ', past the limit' : ''} · ${choice.model} · at most ${usd(review_usd_max(choice))} at list price`;
    return { run: id, state: 'chosen', head, over, lines: review_lines(reviews) };
}

/** What a line is about: `1.2`, or `final`. */
export function review_target_text({ step }: Pick<RunReviewLine, 'step'>): string {
    return step ?? 'final';
}
