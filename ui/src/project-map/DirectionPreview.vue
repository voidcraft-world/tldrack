<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import type { MapChange, MapChangesReply } from '@tldrack/schemas/map-catch-up.ts';
import { preview_areas } from './preview-areas.ts';

const props = defineProps<{ batch: MapChangesReply; selected: string | null }>();
defineEmits<{ select: [change: MapChange] }>();
const preview = computed(() => preview_areas(props.batch));
const selected_paths = computed(
    () =>
        new Set(
            preview.value.rows
                .filter((area) =>
                    [...area.trails.values()].some((trail) => trail.entries.some(({ change }) => change.id === props.selected))
                )
                .map((area) => area.path)
        )
);
const expanded = ref(new Set<string | null>());
watch(
    () => [props.batch.project.id, props.batch.since, props.batch.rev].join('/'),
    () => expanded.value.clear()
);

function count(n: number, noun: string) {
    return n + ' ' + noun + (n === 1 ? '' : 's');
}

function toggle(path: string | null) {
    if (!expanded.value.delete(path)) expanded.value.add(path);
}
</script>

<template>
    <section class="direction">
        <h3>Areas and checks</h3>
        <p v-if="batch.gap || preview.total < batch.total" role="status">
            Partial view · {{ preview.total }} of {{ batch.total }} changes loaded.
            <span v-if="batch.gap">Some history is missing.</span>
        </p>
        <p v-if="!preview.total">No changes to show.</p>
        <template v-else>
            <p class="counts">
                <b>{{ count(preview.touched, 'path group') }}</b> · {{ count(preview.total, 'distinct change') }} ·
                {{ count(preview.verified, 'check') }}
                <span v-if="preview.repeated"> · Checked more than once in this batch · {{ preview.repeated }}</span>
            </p>
            <p>
                Path groups are provisional. A change can appear in several. Checks are verified results for each question or step, in the
                order recorded here.
            </p>
            <table>
                <thead>
                    <tr>
                        <th scope="col">Path group</th>
                        <th scope="col">Changes</th>
                        <th scope="col">Checks</th>
                    </tr>
                </thead>
                <tbody v-for="area in preview.rows" :key="area.path ?? ''">
                    <tr>
                        <th scope="row">
                            <button type="button" :aria-expanded="expanded.has(area.path)" @click="toggle(area.path)">
                                <span aria-hidden="true">{{ expanded.has(area.path) ? '−' : '+' }}</span>
                                {{ area.path ?? 'Unassigned' }}
                                <small v-if="selected_paths.has(area.path)"> · Selected</small>
                            </button>
                        </th>
                        <td>{{ area.changes }}</td>
                        <td>
                            {{ area.checks }}
                            <b v-if="area.contrary"> · {{ area.contrary }} contrary</b>
                        </td>
                    </tr>
                    <tr v-if="expanded.has(area.path)">
                        <td colspan="3">
                            <details
                                v-for="[group, trail] in area.trails"
                                :key="group ?? ''"
                                class="trail"
                                :open="area.trails.size === 1 || trail.entries.some(({ change }) => change.id === selected)"
                            >
                                <summary>
                                    <b>{{ trail.title }}</b>
                                    <span v-if="trail.checks"> · {{ count(trail.checks, 'check') }}</span>
                                    <span v-if="trail.entries.some(({ check }) => check && check > 1)"> · Checked again</span>
                                    <span v-if="trail.contrary"> · {{ trail.contrary }} contrary</span>
                                    <span v-if="!trail.checks && !trail.contrary"> · {{ count(trail.entries.length, 'change') }}</span>
                                </summary>
                                <button
                                    v-for="{ change, label, check } in trail.entries"
                                    :key="change.id"
                                    :data-shown="change.item.id"
                                    type="button"
                                    :aria-current="selected === change.id ? 'true' : undefined"
                                    @click="$emit('select', change)"
                                >
                                    <b v-if="check">Check {{ check }} · </b>{{ label }} · r{{ change.rev }}
                                </button>
                            </details>
                        </td>
                    </tr>
                </tbody>
            </table>
        </template>
    </section>
</template>

<style scoped>
.direction {
    padding: 12px;
    font-size: 14px;
    overflow-wrap: anywhere;
}
h3 {
    margin: 0;
}
.counts b,
td b {
    color: var(--fui-accent);
}
table {
    width: 100%;
    color: inherit;
    font: inherit;
    table-layout: fixed;
    border-collapse: collapse;
    text-align: left;
}
th,
td {
    padding: 6px 4px;
    border-bottom: 1px solid var(--line);
}
th:first-child {
    width: 40%;
}
.direction table button {
    text-align: left;
    width: 100%;
    min-height: 44px;
    padding: 6px;
    margin: 0;
    overflow-wrap: anywhere;
}
.trail {
    border-inline-start: 2px solid var(--line);
    padding-inline-start: 8px;
}
summary {
    padding: 12px 0;
    cursor: pointer;
}
.direction .trail button {
    display: block;
    margin-block: 4px;
    font: inherit;
}
button[aria-current] {
    background: var(--lit);
    border-inline-start: 4px solid var(--fui-accent);
}
</style>
