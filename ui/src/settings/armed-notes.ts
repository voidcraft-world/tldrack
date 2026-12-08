/**
 * THE ARMED STEP SAYS WHAT THE SECOND PRESS DOES, ON SCREEN. A two-press button's consequence (what
 * it writes, what it costs, what it stops) used to live in its title alone, and a finger has no
 * hover to open a title with. So while a button is armed its card draws that sentence as one more
 * status line (`StatusNotes.vue`), amber, under the word the button now shows; it goes with the
 * second press or when the arm lapses. The first press is the question, and this is its text.
 *
 * The line is a polite status, never an alert: it answers a press the operator just made. Pure.
 *
 * AN ARM WITH A SENTENCE LASTS LONG ENOUGH TO READ IT (`ARMED_READ_MS`). A few seconds is right for
 * a button whose armed word is the whole question; a sentence takes longer, and an arm that lapsed
 * mid-read would take its own text away. It is still a timer: an arm nobody answers goes by itself.
 */
import type { StatusNote } from './status-notes.ts';

/** How long a first press stays armed on a card that draws the armed line. */
export const ARMED_READ_MS = 10_000;

/** The key of the armed line among a card's notes: one arm per card, so one line. */
export const ARMED_NOTE_KEY = 'armed';

/** `label` is the armed button's own word (`RESTART BRIDGE?`); `text` is what the second press does. */
export function armed_note(label: string, text: string): StatusNote {
    return { key: ARMED_NOTE_KEY, tone: 'warn', label, text };
}
