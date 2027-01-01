/**
 * What became of an operator's press, as the bridge's answer tells it.
 *
 * NO ANSWER IS NOT A REFUSAL. The bridge writes first and answers after, and a restart cuts the answer off. So a press with no
 * answer, or with a server error that the route did not word itself, may have been applied. It is said so, and never as
 * "nothing changed", until the bridge was asked again.
 *
 * Every client of such a press asks here: `tests/unit/press-contract.test.ts` holds each one to it.
 */
type PressFate = 'landed' | 'refused' | 'unknown';

/** Status 0 is no answer. `in_words`: the body holds a refusal of the route's own. */
export function press_fate(status: number, in_words: boolean): PressFate {
    if (status >= 200 && status < 300) return 'landed';
    return status === 0 || (status >= 500 && !in_words) ? 'unknown' : 'refused';
}

/** What is drawn for one, before where to look. */
export const MAY_HAVE_LANDED = 'the bridge did not confirm your press, so it may have landed';
