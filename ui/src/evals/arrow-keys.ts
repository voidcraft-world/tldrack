import type { Ref } from 'vue';

import { arrow_step } from './chart-geometry.ts';

/** A chart's `keydown`: moves its readout `at` along the stops up to `last()`, and leaves every other key alone. */
export function arrow_keys(at: Ref<number | null>, last: () => number): (event: KeyboardEvent) => void {
    return (event) => {
        const next = arrow_step(event.key, at.value, last());
        if (next === undefined) return;
        at.value = next;
        event.preventDefault();
    };
}
