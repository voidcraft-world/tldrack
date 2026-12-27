/**
 * The findings page from the rack: its one window, which a press brings forward on the tab that was asked for
 * (`findings-page/page-tabs.ts` owns the addresses). The rack draws counts and rows; what they count is read there.
 */
import { FINDINGS_PAGE } from '../config/pages.ts';
// Types only: owned by `shared-memory-client.ts` — see OFF THE FIRST PAINT there.
import type { ReviewsCommand } from './review-client.ts';

export const FINDINGS_WINDOW = 'tldrack-findings';

/** The address of one report. A link that a rack before the findings page made has the same hash (`main.ts`). */
export const REPORT_HASH = '#review=';
export const report_hash = (id: string): string => REPORT_HASH + id;

export const findings_address = (hash = ''): string => new URL(FINDINGS_PAGE + hash, window.location.href).href;

/** With a hash the page moves to what it names. Without one it is brought forward as it is: the same address without its hash
 *  would load the page again, and what the operator is typing there would be gone. */
export function open_findings(hash = ''): void {
    const page = window.open(hash && findings_address(hash), FINDINGS_WINDOW);
    if (page && !hash && page.location.href === 'about:blank') page.location.href = findings_address();
    page?.focus();
}

/**
 * REVIEW, from every place that offers it: the row's strip, the focused session's band and Inspect. It shows what can be
 * reviewed and starts nothing; START is on the page, under the scope, the model and what it may use. `lineage` is what
 * `engine/terminal/rack-view.ts` `reviewable_lineage` says at the press, so nothing that takes the session's name or the
 * focus afterwards moves what was asked. Null does nothing.
 */
export function ask_for_review(lineage: string | null): void {
    if (lineage !== null) open_findings(`#review-of=${lineage}`);
}

/** A press on a review's line (`ReviewLine.vue`) or in Inspect: CANCEL is sent from here, and whatever is read opens there. */
export function press_review(command: ReviewsCommand, send: (action: 'reviews', session: undefined, value: string) => void): void {
    if (command.do === 'read') open_findings(report_hash(command.id));
    else if (command.do === 'open') open_findings('#reviews');
    else send('reviews', undefined, JSON.stringify(command));
}
