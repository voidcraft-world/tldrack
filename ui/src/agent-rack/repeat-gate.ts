/**
 * May a payload be left out, because it repeats the one every listener was last given?
 *
 * The bridge pushes a snapshot for every hook. On a busy rack a third of them change nothing that the payload carries, yet each
 * made the page compute and patch every row again.
 *
 * IT LOOKS AT THE WHOLE PAYLOAD, after it was built, and never at a list of what may matter: whatever a draw is given counts, so
 * does a field that is added later, and nobody has to remember this file. A look costs about a tenth of a millisecond, the build
 * about one, the redraw it saves about twelve (50 rows). A look before the build would need such a list, because the rows that it
 * is built from differ each time by their `age_seconds`, which no draw reads.
 *
 * Whether a payload may be left out at all is its owner's to say (`rack-http-transport.ts` `emit`). `max_age_ms` after a delivery
 * the next one goes out whatever it holds: an arrival itself moves the ages on the page.
 */
import type { RackPayload } from './rack-transport.ts';

export interface RepeatGate {
    /** `payload` is what everybody was given less than `max_age_ms` ago. */
    is_repeat: (payload: RackPayload) => boolean;
    delivered: (payload: RackPayload) => void;
    /** Somebody may hold another one: the next payload is no repeat. */
    forget: () => void;
}

export function create_repeat_gate(max_age_ms: () => number): RepeatGate {
    let last: { payload: RackPayload; at: number } | null = null;
    return {
        is_repeat: (payload) => {
            if (last === null) return false;
            const age = Date.now() - last.at; // negative once the clock was set back: then it goes out
            return age >= 0 && age < max_age_ms() && same_data(last.payload, payload);
        },
        delivered: (payload) => void (last = { payload, at: Date.now() }),
        forget: () => void (last = null),
    };
}

/**
 * Do `a` and `b` hold the same JSON-shaped data?
 *
 * For a payload that is built again from states which mostly did not move: whatever is still the same object is not
 * looked into, so a held plan or LEAD run costs one comparison. Therefore a state that is changed IN PLACE reads as
 * unchanged here, and its owner must announce the change itself.
 *
 * Strict about shape: a key that is absent is not one that holds `undefined`. Anything but plain objects and arrays (a
 * `Date`, a `Map`) is the same only as itself, which errs toward "it changed".
 */
export function same_data(a: unknown, b: unknown): boolean {
    if (Object.is(a, b)) return true;
    if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) return false;
    if (Array.isArray(a)) {
        return Array.isArray(b) && a.length === b.length && a.every((item, index) => same_data(item, b[index]));
    }
    if (!is_plain(a) || !is_plain(b)) return false;
    const keys = Object.keys(a);
    return keys.length === Object.keys(b).length && keys.every((key) => Object.hasOwn(b, key) && same_data(a[key], b[key]));
}

function is_plain(value: object): value is Record<string, unknown> {
    const prototype: unknown = Object.getPrototypeOf(value);
    return prototype === Object.prototype || prototype === null;
}
