<script setup lang="ts">
/**
 * The round icon of a problem, in its row and where it is open: who found it, or how far its fix is (`ProblemRow.vue`). The slot is
 * what a row puts over it.
 */
import { computed } from 'vue';

import type { SessionLabel } from '../agent-rack/findings-view.ts';
import { mdiAlertCircleOutline, mdiCheck, mdiConsole, mdiMagnifyScan, mdiSourceBranch } from '../config/icons.ts';
import type { SubjectFix } from './fix-rows.ts';
import PathIcon from './PathIcon.vue';
import { found_by, type FoundBy, type Problem } from './problems-view.ts';

const props = defineProps<{ problem: Problem; fix: SubjectFix | null; session_label: SessionLabel }>();

const FINDERS: Readonly<Record<FoundBy, { path: string; text: string }>> = {
    session: { path: mdiConsole, text: 'Found by a session' },
    worker: { path: mdiSourceBranch, text: 'Found by a LEAD worker' },
    review: { path: mdiMagnifyScan, text: 'Found by a review' },
};
const finder = computed(() => found_by(props.problem));
const where = computed(() => {
    const { places } = props.problem;
    const names = places.slice(0, 2).map(({ lineage, label }) => props.session_label(lineage, label));
    return `${FINDERS[finder.value].text}: ${names.join(', ')}${places.length > 2 ? ` and ${places.length - 2} more` : ''}`;
});
const drawn = computed((): { kind: string; path: string | null; text: string } => {
    const { fix } = props;
    if (fix?.stage === 'working') return { kind: 'working', path: null, text: `An agent has it. ${where.value}` };
    if (fix?.stage === 'ready') return { kind: 'ready', path: mdiCheck, text: `Its fix is ready. ${where.value}` };
    if (fix?.short) return { kind: 'short', path: mdiAlertCircleOutline, text: `Its agent did not fix it. ${where.value}` };
    return { kind: finder.value, path: FINDERS[finder.value].path, text: where.value };
});
</script>

<template>
    <div class="found" :title="drawn.text">
        <span class="found__icon" role="img" :data-kind="drawn.kind" :aria-label="drawn.text">
            <PathIcon v-if="drawn.path" :path="drawn.path" />
            <span v-else class="found__spin"></span>
        </span>
        <slot></slot>
    </div>
</template>

<style scoped>
.found {
    flex: none;
}
.found__icon {
    display: grid;
    width: 32px;
    height: 32px;
    border-radius: 50%;
    background: var(--rack-raised);
    color: var(--rack-muted);
    place-items: center;
}
.problems__row--open .found__icon {
    background: var(--rack-surface);
}
.found__icon[data-kind='review'] {
    background: color-mix(in srgb, var(--fui-accent) 16%, transparent);
    color: var(--fui-accent);
}
.found__icon[data-kind='ready'] {
    background: color-mix(in srgb, var(--color-accent-green, #93ffd4) 14%, transparent);
    color: var(--color-accent-green, #93ffd4);
}
.found__icon[data-kind='short'] {
    background: color-mix(in srgb, var(--fui-bad, #ff7b72) 12%, transparent);
    color: var(--fui-bad, #ff7b72);
}
.found__spin {
    width: 14px;
    height: 14px;
    border: 2px solid color-mix(in srgb, var(--rack-muted) 28%, transparent);
    border-top-color: var(--fui-accent);
    border-radius: 50%;
}
@media (prefers-reduced-motion: no-preference) {
    .found__spin {
        animation: found-spin 1s linear infinite;
    }
}
@keyframes found-spin {
    to {
        transform: rotate(360deg);
    }
}
</style>
