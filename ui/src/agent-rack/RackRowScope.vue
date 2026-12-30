<script setup lang="ts">
/**
 * One row's own render, so a row whose data did not move costs nothing when another one's did.
 *
 * It draws nothing itself: the row is the slot, and stays written in `AgentRackComponent.vue` with everything it calls. A slot
 * runs inside the component that draws it, so Vue notes what THIS row read, and draws it again when one of those changed or its
 * `row` is another object. Nobody keeps a list of what a row depends on: a new field or readout in it is tracked by being read.
 *
 * What that asks of the component around it:
 *
 * - `row` stays the same object while the row says the same (`held.ts` `hold_rows`), and whatever a row reads beside it is a ref,
 *   a `held` computed or, where every row has its own answer, `held_by_key`. A row that reads `payload` itself is drawn on every
 *   arrival: never stale, only dear.
 * - A clock a row reads is `now_s`, never `Date.now()`, which no render waits for.
 * - The `v-for` variable has another name than the slot's. The slot may not use it: Vue would then draw every row each time.
 */
import type { RackRow } from '../engine/terminal/multi-terminal-layout.ts';

defineProps<{ row: RackRow }>();
defineSlots<{ default(props: { row: RackRow }): unknown }>();
</script>

<template>
    <slot :row="row" />
</template>
