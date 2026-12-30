<script setup lang="ts">
/** The repeat glyph with what a loop says of itself: on its arrow, on a card and in the panels. Its words: `loop_readout`.
 *  A host's scoped rules reach this root element, so its classes are names that no host uses for a state of its own. */
import { mdiRepeat } from '@mdi/js';
import type { LoopReadout } from './board-model.ts';

defineProps<{ readout: LoopReadout }>();
</script>

<template>
    <span class="loop-mark" :class="`tone-${readout.tone}`">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiRepeat" /></svg>{{ readout.text }}
    </span>
</template>

<style scoped>
.loop-mark {
    --tone: var(--accent);
    display: inline-flex;
    align-items: center;
    justify-self: start;
    gap: 5px;
    padding: 2px 8px 2px 6px;
    color: var(--tone);
    background: color-mix(in srgb, var(--tone) 10%, var(--paper));
    border: 1px solid var(--tone);
    border-radius: 10px;
    font: 600 12px/16px var(--fui-mono);
    white-space: nowrap;
}
.tone-green {
    --tone: var(--good);
}
.tone-spent {
    --tone: var(--warn);
    background: var(--warn);
    color: var(--paper);
}
.tone-stopped {
    --tone: var(--muted);
}
svg {
    flex: none;
    width: 14px;
    height: 14px;
    fill: currentColor;
}
</style>
