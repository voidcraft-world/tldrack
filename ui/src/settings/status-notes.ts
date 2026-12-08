/**
 * One line of result on a settings card: what the last press came to, or why a part is held.
 * `StatusNotes.vue` draws a list of them, one line each, in place of a stack of callouts.
 *
 * A NOTE IS A MARK, A SHORT WORD AND THE SENTENCE. The mark and the word are read at a glance; the
 * sentence is the bridge's own (or the card's), kept whole in the line's title.
 *
 * A FAILURE IS READ WHOLE AND SAID ALOUD (`said_aloud`). A `bad` note wraps and is an alert,
 * because a failure cut off at the edge of a card is a failure half read. `urgent` gives the same
 * to a note that is not red but leaves its card unable to work (a bridge that predates the card's
 * route, a switches file that cannot be read). Every other note is one line and a polite status.
 */
import { LEVEL_MARKS } from './doctor-client.ts';

export type NoteTone = 'ok' | 'warn' | 'bad';

export interface StatusNote {
    /** Stable among the notes of one card. */
    key: string;
    tone: NoteTone;
    /** The short word: `FAILED`, `HELD`, `NOT SAVED`. */
    label: string;
    /** The sentence. May carry the bridge's backtick marks (`BridgeSentence.vue` draws them). */
    text: string;
    /** Not a failure, yet the card cannot do its work until it is dealt with. */
    urgent?: boolean;
}

/** Whether a note interrupts a screen reader and is drawn whole. */
export function said_aloud(note: StatusNote): boolean {
    return note.tone === 'bad' || note.urgent === true;
}

/** The doctor's marks, so a failed note and a failed check wear one sign. */
export const NOTE_MARKS: Readonly<Record<NoteTone, string>> = { ok: LEVEL_MARKS.ok, warn: LEVEL_MARKS.warn, bad: LEVEL_MARKS.fail };
