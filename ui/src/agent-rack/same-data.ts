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
