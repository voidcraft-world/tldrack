<script setup lang="ts">
/** The cases of a goal by what shows each. Nothing is read until somebody opens it. What a case comes to: owned by
 * bridge/tldrack/project_map/coverage.py — see the note there. */
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue';
import { MAP_CASE_GROUPS, type MapCaseGroup, type MapCasesReply } from '@tldrack/schemas/map-cases.ts';
import CaseEvidence from './CaseEvidence.vue';
import { cell_label, coverage_words, grid_move, GROUP_WORDS, is_map_lost, read_cases, STATE_WORDS, tally_words } from './case-client.ts';

const props = defineProps<{ project: string; known_at: number | null; fixed?: { id: string; rev: number } }>();
const emit = defineEmits<{
    stale: [];
    loaded: [rev: number | undefined];
    changed: [];
    select: [id: string];
    inspect: [source: string, event: MouseEvent];
    failed: [error: unknown];
}>();

const open = ref(!!props.fixed);
const page = shallowRef<MapCasesReply>();
const state = ref<'reading' | 'ready' | 'failed'>('reading');
const goal_id = ref<string | null>(props.fixed?.id ?? null);
const focused = ref<[number, number]>([0, 0]);
const opened = ref<{ case: string; group: MapCaseGroup; citation?: { ref: string } }>();
const table = ref<HTMLElement>();
let pending: AbortController | undefined;

const goal = computed(() => page.value?.goals.find(({ id }) => id === page.value?.goal));
const place = computed(() => {
    const shown = page.value?.cases.find(({ id }) => id === opened.value?.case);
    if (!shown || !goal.value) return undefined;
    return { project: props.project, goal: goal.value.id, goal_rev: goal.value.rev, case: shown.id };
});
const gaps = computed(() =>
    page.value?.goals.length ? page.value.coverage.filter((area) => ['partial', 'unavailable'].includes(area.state)) : []
);

async function read() {
    pending?.abort();
    pending = new AbortController();
    const { signal } = pending;
    state.value = 'reading';
    emit('loaded', undefined);
    try {
        const reply = await read_cases(props.project, goal_id.value, props.known_at, signal);
        if (signal.aborted) return;
        if (props.fixed && reply.goals.find((item) => item.id === reply.goal)?.rev !== props.fixed.rev) {
            page.value = undefined;
            state.value = 'failed';
            return emit('stale');
        }
        page.value = reply;
        goal_id.value = reply.goal;
        focused.value = [Math.min(focused.value[0], Math.max(reply.cases.length - 1, 0)), focused.value[1]];
        state.value = 'ready';
        emit('loaded', reply.rev);
    } catch (error) {
        if (signal.aborted) return;
        page.value = undefined;
        if (is_map_lost(error)) emit('failed', error);
        else state.value = 'failed';
    }
}

function toggle() {
    open.value = !open.value;
    if (open.value) return void read();
    pending?.abort();
    page.value = opened.value = undefined;
}

function choose(event: Event) {
    goal_id.value = (event.target as HTMLSelectElement).value;
    opened.value = undefined;
    focused.value = [0, 0];
    void read();
}

function cell([row, column]: [number, number]) {
    return table.value?.querySelector<HTMLButtonElement>(`[data-cell="${row}-${column}"]`);
}

function inspect_reading(id: string, group: MapCaseGroup, record: string) {
    const row = page.value?.cases.findIndex((item) => item.id === id) ?? -1;
    if (row < 0) return;
    focused.value = [row, MAP_CASE_GROUPS.indexOf(group)];
    opened.value = { case: id, group, citation: { ref: record } };
}
defineExpose({ inspect_reading });

function move(event: KeyboardEvent, from: [number, number]) {
    if (event.altKey || event.metaKey || !page.value) return;
    const to = grid_move(event.key, from, page.value.cases.length, event.ctrlKey);
    if (!to) return;
    event.preventDefault();
    focused.value = to;
    cell(to)?.focus();
}

async function close() {
    opened.value = undefined;
    await nextTick();
    cell(focused.value)?.focus();
}

watch(
    () => props.known_at,
    () => {
        opened.value = page.value = undefined;
        goal_id.value = props.fixed?.id ?? null;
        if (open.value) void read();
    }
);
onMounted(() => {
    if (props.fixed) void read();
});
onUnmounted(() => pending?.abort());
</script>

<template>
    <section aria-label="Goal cases">
        <button v-if="!fixed" :aria-expanded="open" aria-controls="map-goal-cases" @click="toggle">
            {{ open ? '▾' : '▸' }} GOAL CASES · reveals what shows each
        </button>
        <div v-if="open" id="map-goal-cases" class="matrix">
            <p v-if="state === 'reading' && !page" role="status">Reading every run of this project…</p>
            <p v-else-if="state === 'failed'" role="alert">Could not read the cases. <button @click="read">Try again</button></p>
            <template v-if="page">
                <p v-if="!goal" role="status">
                    {{
                        known_at === null
                            ? 'No goal is written down yet. Goals are kept on the IDEAS page.'
                            : 'No goal was written down yet at that time.'
                    }}
                </p>
                <template v-else>
                    <div v-if="!fixed" class="controls">
                        <label>
                            Goal
                            <select :value="goal.id" @change="choose">
                                <option v-for="each in page.goals" :key="each.id" :value="each.id">
                                    {{ each.title }} · {{ each.state }}
                                </option>
                            </select>
                        </label>
                        <button :disabled="state === 'reading'" @click="read">Reload</button>
                    </div>
                    <p id="map-goal-tally" role="status">
                        {{ tally_words(goal) }} · goal revision {{ goal.rev }} · map revision {{ page.rev
                        }}{{ page.as_of === null ? '' : ' · as of ' + new Date(page.as_of * 1000).toLocaleString() }}
                    </p>
                    <p class="quiet">
                        A record counts for a case only after you read it against that case. A 0 means that no record is there, not that
                        work is needed.
                    </p>
                    <p v-for="area in gaps" :key="area.kind" class="quiet">
                        {{ area.kind }}s · {{ coverage_words(area) }} · what they say of a case is unknown
                    </p>
                    <p v-if="!page.cases.length">This goal names no case, so nothing can show it.</p>
                    <table v-else ref="table" role="grid" aria-label="Cases by evidence" aria-describedby="map-goal-tally">
                        <thead role="rowgroup">
                            <tr role="row">
                                <th role="columnheader" scope="col">Case</th>
                                <th v-for="group in MAP_CASE_GROUPS" :key="group" role="columnheader" scope="col">
                                    {{ GROUP_WORDS[group] }}
                                </th>
                            </tr>
                        </thead>
                        <tbody role="rowgroup">
                            <tr v-for="(row, y) in page.cases" :key="row.id" role="row" :class="{ shown: opened?.case === row.id }">
                                <th role="rowheader" scope="row">
                                    <strong>{{ row.title }}</strong>
                                    <span v-if="row.conditions">{{ row.conditions }}</span>
                                    <span class="state" :data-state="row.state">{{ STATE_WORDS[row.state] }}</span>
                                    <span v-if="row.excluded">Left out · {{ row.excluded }}</span>
                                    <span v-if="row.conflicting" class="flag">Conflicting evidence</span>
                                    <span v-if="row.stale" class="flag">{{ row.stale }} stale</span>
                                </th>
                                <td v-for="(group, x) in MAP_CASE_GROUPS" :key="group" role="gridcell">
                                    <button
                                        :data-cell="y + '-' + x"
                                        :class="{ none: !row.counts[group] }"
                                        :tabindex="focused[0] === y && focused[1] === x ? 0 : -1"
                                        :aria-label="cell_label(row, group)"
                                        :aria-pressed="opened?.case === row.id && opened.group === group"
                                        @focus="focused = [y, x]"
                                        @keydown="move($event, [y, x])"
                                        @keydown.esc.stop="close"
                                        @click="opened = { case: row.id, group }"
                                    >
                                        <span class="column">{{ GROUP_WORDS[group] }}</span> {{ row.counts[group] }}
                                    </button>
                                </td>
                            </tr>
                        </tbody>
                    </table>
                    <CaseEvidence
                        v-if="place && opened"
                        :key="place.goal + place.case"
                        :place="place"
                        :known_at="known_at"
                        :group="opened.group"
                        :citation="opened.citation"
                        @close="close"
                        @changed="
                            read();
                            emit('changed');
                        "
                        @select="emit('select', $event)"
                        @inspect="(source, event) => emit('inspect', source, event)"
                        @failed="emit('failed', $event)"
                    />
                </template>
            </template>
        </div>
    </section>
</template>

<style scoped>
.matrix {
    padding: 0 14px 14px;
}
.controls {
    display: flex;
    flex-wrap: wrap;
    align-items: end;
    gap: 8px;
}
label {
    display: grid;
    gap: 4px;
    min-width: 0;
    max-width: 100%;
}
.quiet {
    color: var(--rack-muted);
}
table {
    width: 100%;
    border-collapse: collapse;
}
th,
td {
    border: 1px solid var(--line);
    padding: 6px 8px;
    text-align: left;
    vertical-align: top;
}
thead th {
    color: var(--rack-muted);
    font: 700 14px/1.35 var(--fui-mono);
}
tbody th {
    font-weight: 400;
}
tbody th > * {
    display: block;
}
.shown {
    background: var(--lit);
}
.state,
.flag {
    font: 700 14px/1.5 var(--fui-mono);
}
.state[data-state='supported'] {
    color: var(--color-accent-green);
}
.state[data-state='contradicted'],
.flag {
    text-decoration: underline;
}
td button {
    width: 100%;
    min-width: 44px;
    min-height: 44px;
}
td button[aria-pressed='true'] {
    border-color: currentColor;
    color: var(--fui-accent);
}
.none {
    color: var(--rack-muted);
    font-weight: 400;
}
.column {
    display: none;
}
@container (max-width: 669px) {
    table,
    tbody,
    tbody th {
        display: block;
    }
    thead {
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip-path: inset(50%);
    }
    tbody tr {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(8.5rem, 1fr));
        gap: 6px;
        margin-bottom: 12px;
        border: 1px solid var(--line);
        padding: 8px;
    }
    tbody th {
        grid-column: 1 / -1;
    }
    th,
    td {
        border: 0;
        padding: 0;
    }
    .column {
        display: inline;
    }
}
</style>
