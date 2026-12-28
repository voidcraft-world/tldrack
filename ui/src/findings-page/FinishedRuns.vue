<script setup lang="ts">
/** Older runs are paged only when opened. The waiting runs are already in CardQueue.vue. */
import { computed } from 'vue';

import type { LessonsRuns } from '../agent-rack/lessons-client.ts';
import { run_reading } from '../agent-rack/lessons-view.ts';
import CodeText from './CodeText.vue';
import { run_card, run_meta } from './lesson-cards.ts';

const props = defineProps<{ current: string | null; runs: LessonsRuns | null }>();
const emit = defineEmits<{ open: [key: string]; read_runs: []; more_runs: [] }>();

const run_rows = computed(() => (props.runs?.runs ?? []).map((run) => ({ card: run_card(run), run, reading: run_reading(run) })));
function toggle_runs(event: Event): void {
    if ((event.target as HTMLDetailsElement).open && props.runs === null) emit('read_runs');
}
</script>

<template>
    <details class="lessons__fold" data-fold="runs" @toggle="toggle_runs">
        <summary>ALL FINISHED RUNS</summary>
        <p v-if="!runs || runs.status === 'loading'" class="lessons__note">reading…</p>
        <p v-else-if="runs.status === 'failed'" class="lessons__note lessons__note--bad" role="status">
            Could not read them: {{ runs.error }}. Trying again.
        </p>
        <p v-else-if="!run_rows.length" class="lessons__note">No LEAD run has ended since lessons were switched on.</p>
        <ul class="all__rows">
            <li v-for="{ card, run, reading } in run_rows" :key="card.key">
                <button
                    type="button"
                    class="all__row"
                    :data-run="card.key"
                    :aria-current="card.key === current ? 'true' : undefined"
                    @click="emit('open', card.key)"
                >
                    <span class="lesson-state" :data-hue="card.hue">{{ card.word }}</span>
                    <span class="all__line"><CodeText :text="card.line" /></span>
                    <span class="lessons__meta all__meta">{{ run_meta(run) }} · {{ reading.text }}</span>
                </button>
            </li>
        </ul>
        <button
            v-if="runs?.more"
            type="button"
            class="rack-panel-action"
            data-act="more-runs"
            :disabled="runs.more_loading"
            @click="emit('more_runs')"
        >
            {{ runs.more_loading ? 'READING…' : 'OLDER RUNS' }}
        </button>
    </details>
</template>

<style scoped>
.all__rows {
    margin: 0 0 8px;
    padding: 0;
    list-style: none;
}
.all__rows > li {
    border-bottom: 1px solid color-mix(in srgb, var(--rack-muted) 25%, transparent);
}
.all__row {
    display: grid;
    grid-template-columns: 150px minmax(0, 1fr);
    gap: 2px 12px;
    align-items: start;
    width: 100%;
    padding: 10px 4px;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.all__row:hover .all__line {
    text-decoration: underline;
}
.all__row[aria-current] {
    background: var(--rack-raised);
}
.all__line {
    display: -webkit-box;
    overflow: hidden;
    overflow-wrap: anywhere;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
}
.all__meta {
    grid-column: 2;
    overflow-wrap: anywhere;
    font-size: 13px;
}
@media (max-width: 599.98px) {
    .all__row {
        grid-template-columns: minmax(0, 1fr);
    }
    .all__meta {
        grid-column: auto;
    }
}
</style>
