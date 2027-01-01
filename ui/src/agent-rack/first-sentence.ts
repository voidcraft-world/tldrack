/** A text that some session wrote, in two: what a card or a row is read by, and the rest. Pure, and it imports nothing. */

/** A text's first sentence, and the rest of it: a card is read by its head. A short text is all head. */
export function head_and_rest(text: string): [head: string, rest: string] {
    const whole = text.trim();
    const end = /[.!?][)"’”`]?\s+(?=[\p{Lu}\d"“`(])/gu;
    end.lastIndex = 24; // `1. ` ends no sentence worth a head
    const found = whole.length > 140 ? end.exec(whole) : null;
    return found ? [whole.slice(0, found.index + found[0].trimEnd().length), whole.slice(found.index + found[0].length)] : [whole, ''];
}
