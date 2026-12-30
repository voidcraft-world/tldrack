/**
 * Values that keep their identity while they say the same, so that whoever reads one is not drawn again for nothing.
 *
 * Each payload is built whole, and so is all that is computed from it: a new Map with the old contents reads as a change to
 * every row (`RackRowScope.vue`). What counts as the same: owned by `repeat-gate.ts` `same_data` — see the note there, the one
 * about a state that is changed in place too.
 */
import { computed, type ComputedRef } from 'vue';
import { rack_row_key, type RackRow } from '../engine/terminal/multi-terminal-layout.ts';
import { same_data } from './repeat-gate.ts';

/** `computed`, but a result that says what the last one said IS the last one. */
export function held<T>(read: () => T): ComputedRef<T> {
    return computed<T>((before) => {
        const now = read();
        return before !== undefined && says_the_same(before, now) ? before : now;
    });
}

/**
 * What `read` answers for one key, held on its own. A Map of every row's worktree is another one when a single worktree moved;
 * a row that asks here waits for its own answer alone. As fresh as `read`: nothing is copied, only compared.
 */
export function held_by_key<K, T>(read: (key: K) => T): (key: K) => T {
    const parts = new Map<K, ComputedRef<T>>();
    return (key) => {
        let part = parts.get(key);
        if (!part) {
            // Names come and go for as long as the page is open. Whoever still waits for one that is let go keeps it.
            if (parts.size >= KEYS_HELD) parts.clear();
            parts.set(key, (part = held(() => read(key))));
        }
        return part.value;
    };
}
const KEYS_HELD = 1000;

/** `same_data`, and for a `Map` or a `Set` the same entries in the same order. */
export function says_the_same(a: unknown, b: unknown): boolean {
    if ((a instanceof Map && b instanceof Map) || (a instanceof Set && b instanceof Set))
        return a.size === b.size && same_data([...a], [...b]);
    return same_data(a, b);
}

/** `rows`, each one the object it was in `before` while it says the same. The list itself is always a new one. */
export function hold_rows(before: readonly RackRow[] | undefined, rows: readonly RackRow[]): RackRow[] {
    const known = new Map(before?.map((row) => [rack_row_key(row), row]));
    return rows.map((row) => {
        const was = known.get(rack_row_key(row));
        return was && same_data(was, row) ? was : row;
    });
}
