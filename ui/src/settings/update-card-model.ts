/**
 * What SETUP's update card draws from the bridge's update view: a row of short readouts, and one
 * line per thing that went wrong or is held. The view, its state and every word derived from one:
 * owned by `update/update-status.ts` — see the note there. This file only arranges them for a card
 * that shows marks and short words, with each sentence in a title. Pure.
 *
 * ONE STATE, ONE TELLING. The head already carries the state's tag and its button, so a readout
 * that would say the same word again is left out: no `checking the remote…` beside CHECKING and
 * CHECKING…, no `never checked` beside NOT CHECKED. A run keeps its readout: it names the step.
 *
 * THE CARD'S TWO SWITCHES ARE THE STORED ONES (`update_switches`). The view says whether auto-update
 * is on (`auto`) and whether ANYTHING asks the remote on a timer (`checks`: either switch,
 * `bridge/tldrack/update.py` `timed` owns why). Neither is the update check's own switch, so the
 * card reads both from the feature list and draws each as stored. While auto-update keeps the
 * check running over a stored off, the row says so (`check_held`) and the switch still shows off.
 */
import {
    checked_words,
    commits,
    finished_words,
    in_flight,
    only_checking,
    page_is_newer,
    phase_words,
    plan_steps,
    shown_phase,
    update_headline,
    verdict_labels,
    without_code_marks,
    type UpdateHeadline,
    type UpdateState,
} from '../update/update-status.ts';
import type { UpdateView } from '../update/update-client.ts';
import type { Feature } from './features-client.ts';
import { RESTART_KEEPS } from './restart-words.ts';
import type { NoteTone, StatusNote } from './status-notes.ts';

export type ReadoutTone = 'plain' | 'dim' | NoteTone;

export interface UpdateReadout {
    key: string;
    text: string;
    tone: ReadoutTone;
    /** The readout as a sentence, for its title. */
    tip: string;
}

/** The headline's hue on this card: a failed run is red, anything else held is amber. */
export function tag_tone(headline: UpdateHeadline): ReadoutTone {
    return headline.tag === 'FAILED' ? 'bad' : headline.tone;
}

/** Where the checkout stands, as readouts. During a run, its step alone; during a check, nothing (the header owns why). */
export function update_readouts(state: UpdateState, now_ms: number): UpdateReadout[] {
    const view = state.view;
    if (!view || !view.supported) return [];
    if (in_flight(state)) {
        if (only_checking(state)) return [];
        const step = phase_words(shown_phase(state), view);
        return [
            {
                key: 'phase',
                text: `${step}…`,
                tone: 'warn',
                tip: 'A run is going. The bridge may stop answering while it restarts: that is part of the run.',
            },
        ];
    }
    const upstream = view.upstream ?? 'its remote';
    const out: UpdateReadout[] = [
        {
            key: 'where',
            text: `${view.branch ?? 'no branch'} @ ${view.head ?? 'unknown'}`,
            tone: 'plain',
            tip: 'The branch and the commit this checkout is on',
        },
    ];
    if (view.behind > 0)
        out.push({ key: 'behind', text: `↓ ${view.behind}`, tone: 'warn', tip: `${commits(view.behind)} behind ${upstream}` });
    if (view.ahead > 0)
        out.push({ key: 'ahead', text: `↑ ${view.ahead}`, tone: 'plain', tip: `${commits(view.ahead)} ahead of ${upstream}` });
    if (view.dirty > 0) {
        out.push({
            key: 'dirty',
            text: `± ${view.dirty}`,
            tone: 'plain',
            tip: `${view.dirty} tracked file${view.dirty === 1 ? '' : 's'} with an uncommitted change`,
        });
    }
    if (view.page.source === 'stale')
        out.push({ key: 'page', text: 'PAGE STALE', tone: 'warn', tip: 'The served page is older than its source: UPDATE rebuilds it' });
    if (view.code === 'stale')
        out.push({
            key: 'code',
            text: 'BRIDGE STALE',
            tone: 'warn',
            tip: 'The running bridge is older than the code on disk: UPDATE restarts it',
        });
    if (page_is_newer(state)) {
        out.push({
            key: 'newer',
            text: 'NEW PAGE BUILD',
            tone: 'warn',
            tip: 'The bridge now serves a newer build of this page than the one on screen. RELOAD to use it.',
        });
    }
    if (update_headline(state, now_ms)?.tag !== 'NOT CHECKED') {
        const timer = view.checks ? '' : '. Nothing asks the remote on a timer.';
        out.push({
            key: 'checked',
            text: checked_words(view.checked_at, now_ms),
            tone: 'dim',
            tip: `When the remote was last asked${timer}`,
        });
    }
    return out;
}

/** What UPDATE will do, in order, on one line. */
export function plan_line(view: UpdateView): string {
    return plan_steps(view).join(' → ');
}

/** The UPDATE button's title: the steps, what survives them, and why it is held when it is. */
export function update_tip(view: UpdateView | null): string {
    if (!view) return '';
    if (view.available) {
        return `UPDATE will ${plan_steps(view).join(', then ') || 'run'}. ${RESTART_KEEPS} Press twice.`;
    }
    if (view.behind > 0 && view.blocked) return `Held: ${without_code_marks(view.blocked)}`;
    return 'Nothing to update';
}

/** One line per failure, hold or result, worst first. Empty when the card has nothing to add to its readouts. */
export function update_notes(state: UpdateState): StatusNote[] {
    const view = state.view;
    const notes: StatusNote[] = [];
    if (view?.supported) {
        // An update or a pressed restart: the kind of run that wrote `error` and `waiting` names them.
        const labels = verdict_labels(view);
        if (view.error) notes.push({ key: 'error', tone: 'bad', label: labels.failed, text: view.error });
        if (view.blocked)
            notes.push({ key: 'blocked', tone: 'warn', label: view.behind > 0 ? 'PULL HELD' : 'A PULL WOULD BE HELD', text: view.blocked });
        if (view.waiting) notes.push({ key: 'waiting', tone: 'warn', label: labels.waiting, text: view.waiting });
        if (view.check_error) notes.push({ key: 'check', tone: 'warn', label: 'REMOTE NOT REACHED', text: view.check_error });
    }
    if (state.read_error) notes.push({ key: 'read', tone: 'bad', label: 'READ FAILED', text: state.read_error });
    if (state.press_error) notes.push({ key: 'press', tone: 'bad', label: 'NOT STARTED', text: state.press_error });
    const finished = finished_words(state);
    if (finished) notes.push({ key: 'finished', tone: 'ok', label: 'DONE', text: finished });
    return notes;
}

// ── the two switches ─────────────────────────────────────────────────────────

/** The two switches' keys on the bridge (`bridge/tldrack/features.py` names them). Sent back as given. */
export const AUTO_UPDATE_KEY = 'auto_update';
export const UPDATE_CHECK_KEY = 'update_check';

/** The card's two switches as the bridge stores them; null for one the list did not carry, or before any list. */
export interface UpdateSwitches {
    auto: Feature | null;
    check: Feature | null;
}

export const NO_SWITCHES: UpdateSwitches = { auto: null, check: null };

/** The card's two switches out of a whole feature list: a read's answer, or a write's. */
export function update_switches(features: readonly Feature[]): UpdateSwitches {
    const stored = (key: string): Feature | null => features.find((feature) => feature.key === key) ?? null;
    return { auto: stored(AUTO_UPDATE_KEY), check: stored(UPDATE_CHECK_KEY) };
}

/** Auto-update alone keeps the timed check running: the update check is stored off, and the remote is asked all the same. */
export function check_held(switches: UpdateSwitches): boolean {
    return switches.auto?.on === true && switches.check?.on === false;
}

/**
 * Whether the stored switches are what the view's two facts say. False means something other than
 * this card moved one (FEATURES in another tab, the file by hand): the card reads the list again.
 * With a switch unread there is nothing to compare, and the answer is true.
 */
export function switches_match(switches: UpdateSwitches, view: UpdateView): boolean {
    if (!switches.auto || !switches.check) return true;
    return view.auto === switches.auto.on && view.checks === (switches.auto.on || switches.check.on);
}
