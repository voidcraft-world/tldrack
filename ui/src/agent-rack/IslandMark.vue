<script setup lang="ts">
/**
 * The island beside a session working in a non-main git worktree — its edits
 * are THERE, not in the main checkout. Which sessions get one:
 * `rack-view.ts::island_for_session`; the drawing: `IslandGlyph.vue`.
 *
 * Island colour and merge status: owned by `island-status.ts` — see the note there.
 */
import { computed } from 'vue';
import { island_status } from '../engine/terminal/island-status.ts';
import type { SessionIsland } from '../engine/terminal/multi-terminal-layout.ts';
import IslandGlyph from './IslandGlyph.vue';

/** `fit`: beside a name on one line. The branch then asks for no width of its own and takes what is left. */
const props = defineProps<{ island: SessionIsland; fit?: boolean }>();
const status = computed(() => island_status(props.island));
</script>

<template>
    <span
        :class="['island', { 'island--fit': fit }]"
        :style="{ color: status.color }"
        role="img"
        :title="island.title"
        :aria-label="island.title"
    >
        <IslandGlyph />
        <span class="island__status"><span v-if="status.merged" aria-hidden="true">✓ </span>{{ status.label }}</span>
        <span v-if="island.label" class="island__slot"
            ><span class="island__label">{{ island.label }}</span></span
        >
    </span>
</template>

<style scoped>
.island {
    flex: 0 1 auto;
    min-width: 0;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--color-accent-green, #93ffd4);
}
.island__status {
    flex: none;
    white-space: nowrap;
    font:
        700 11px/1.35 system-ui,
        sans-serif;
    color: color-mix(in srgb, currentColor 68%, white);
}
.island__slot {
    min-width: 0;
    font-size: 0.68rem;
}
.island__label {
    display: block;
    color: var(--rack-muted, #b8c6d5);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    letter-spacing: 0.04em;
}
/* A size container adds nothing to the width the mark asks for, so the glyph and status alone decide
   whether it fits beside the name. The host can ask room for the branch too (`--island-label-min`): a
   width, not a floor, so a line of its own that is narrower still cuts the branch. A sliver too short to read draws nothing. */
.island--fit {
    flex: 1 1 auto;
}
.island--fit .island__slot {
    flex: 1 1 auto;
    width: var(--island-label-min, 0px);
    container-type: inline-size;
}
@container (max-width: 6ch) {
    .island--fit .island__label {
        display: none;
    }
}
</style>
