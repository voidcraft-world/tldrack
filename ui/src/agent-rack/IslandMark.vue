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

const props = defineProps<{ island: SessionIsland }>();
const status = computed(() => island_status(props.island));
</script>

<template>
    <span class="island" :style="{ color: status.color }" role="img" :title="island.title" :aria-label="island.title">
        <IslandGlyph />
        <span class="island__status"><span v-if="status.merged" aria-hidden="true">✓ </span>{{ status.label }}</span>
        <span v-if="island.label" class="island__label">{{ island.label }}</span>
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
.island__label {
    color: var(--rack-muted, #b8c6d5);
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 0.68rem;
    letter-spacing: 0.04em;
}
</style>
