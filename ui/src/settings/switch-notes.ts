/**
 * What is wrong with a tab's read of the bridge's feature switches, one line each: no list, a
 * switches file the bridge could not read, rows this page could not, a write that was refused.
 * FEATURES and PLUGINS both draw the same list (`use-feature-switches.ts` reads it for each), so
 * both say the same thing about it. Pure. The list itself: owned by `features-client.ts` — see the
 * note there.
 */
import type { BridgeResult } from './bridge-call.ts';
import type { FeaturesView } from './features-client.ts';
import type { StatusNote } from './status-notes.ts';

/** Why a tab has no fresh list, when the reason is not "the bridge is down" (the page's banner says that). */
export interface SwitchProblem {
    text: string;
    /** The fix is a restart of the bridge by hand: the tab shows the command. */
    restart: boolean;
}

export const PREDATES_SWITCHES = 'The running bridge predates these switches. Restart it once by hand.';

/** A failed read → what the tab says about it, or null when the page's banner already does. */
export function read_problem(result: BridgeResult<FeaturesView>): SwitchProblem | null {
    if (result.ok || result.kind === 'unreachable') return null;
    if (result.kind === 'missing') return { text: PREDATES_SWITCHES, restart: true };
    return { text: result.error, restart: false };
}

/** The notes above a tab's switches, worst first. `view` is the last list read, which stays on screen when a later read fails. */
export function switch_notes(view: FeaturesView | null, problem: SwitchProblem | null, write_error: string | null): StatusNote[] {
    const out: StatusNote[] = [];
    if (write_error) out.push({ key: 'write', tone: 'bad', label: 'NOT SAVED', text: write_error });
    if (problem) {
        // With a list on screen the list is the last good answer, and the note says it was not read again.
        out.push({
            key: 'problem',
            tone: problem.restart ? 'warn' : 'bad',
            urgent: true,
            label: view ? 'NOT RE-READ' : 'NO SWITCHES',
            text: problem.text,
        });
    }
    if (view?.error) out.push({ key: 'file', tone: 'warn', urgent: true, label: 'SWITCHES FILE', text: view.error });
    if (view?.unreadable) {
        const one = view.unreadable === 1;
        out.push({
            key: 'unreadable',
            tone: 'warn',
            label: `${view.unreadable} NOT SHOWN`,
            text: `${view.unreadable} ${one ? 'switch' : 'switches'} from this bridge could not be read by this page, and ${one ? 'is' : 'are'} not shown.`,
        });
    }
    return out;
}
