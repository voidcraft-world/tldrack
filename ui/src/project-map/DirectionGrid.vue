<script setup lang="ts">
import { inject, computed, defineAsyncComponent, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue';
import { MAP_DIRECTION_DAYS_DEFAULT, type MapDirectionReply, type MapFeatureHistoryReply } from '@tldrack/schemas/map-direction.ts';
import { MAP_SOURCE_ID_RE } from '@tldrack/schemas/project-map.ts';
import { MAP_RECORD_ID_RE } from '@tldrack/schemas/project-map-ids.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { use_section_switches } from '../findings-page/section-switches.ts';
import { is_local_access_blocked, on_local_access_change } from '../engine/terminal/local-network-gate.ts';
import { SHOW_GOAL } from './selection.ts';
import { SPACE_LINK } from './space-link.ts';
import type { MapCell } from './address.ts';
import { MapFailure } from './client.ts';
import {
    cell_entries,
    depth_strip,
    direction_rows,
    DIRECTION_SWITCHES,
    evidence_groups,
    feature_names,
    load_direction,
    more_history,
    type Column,
    type DirectionRow,
} from './direction.ts';

const FeatureEditor = defineAsyncComponent(() => import('./FeatureEditor.vue'));
const { project, cell = undefined } = defineProps<{ project: string; cell?: MapCell }>();
const emit = defineEmits<{
    cell: [cell?: MapCell];
    feature: [id: string | null];
    inspect: [id: string, event: MouseEvent];
    failed: [error: unknown];
}>();
const windows = ['prior', 'current'] as const;
const labels = { both: 'Both periods', prior: 'Prior', current: 'Current', depth: 'Depth' };
const page = shallowRef<MapDirectionReply>();
const history = shallowRef<MapFeatureHistoryReply>();
// A page of older work belongs to this exact direction read, even after another row is selected.
const loaded = shallowRef(new Map<string, MapFeatureHistoryReply>());
const show_goal = inject(SHOW_GOAL, null);
const link = inject(SPACE_LINK, null);
const highlighted = computed(() => link?.scene.value?.selection?.entry);
const days = ref(cell?.days ?? MAP_DIRECTION_DAYS_DEFAULT);
const sort = ref<'order' | 'name' | 'recent'>('order');
const loose = ref(false);
const editing = ref(false);
const accepted = ref<number>();
const message = ref('');
const loading = ref(false);
const reading = ref(false);
const table = ref<HTMLTableElement>();
const focus = ref<string | null>();
const selected = computed(() => cell);
const rows = computed(() => (page.value ? direction_rows(page.value, sort.value, loose.value) : []));
const active = computed(() => rows.value.find((row) => row.id === selected.value?.id));
const index = computed(() => new Map(page.value?.entries.map((e) => [e.id, e])));
const named = computed(() => history.value?.questions ?? page.value?.questions ?? []);
const questions = computed(() => new Map(named.value.map((q) => [q.ref, q])));
const groups = computed(() => {
    const entries = active.value && selected.value ? cell_entries(active.value, selected.value.column, index.value) : [];
    return evidence_groups(history.value?.entries ?? entries, named.value);
});
type Group = keyof typeof groups.value;
const group = ref<Group>('All entries');
const entries = computed(() => groups.value[group.value]);
const gaps = computed(() => page.value?.coverage.filter((c) => c.state !== 'covered') ?? []);
const on_row = computed(() => (rows.value.some((r) => r.id === focus.value) ? focus.value : rows.value[0]?.id));
const access = ref(true);
const { on, asked, reread } = use_section_switches((path) => bridge_origin() + path, DIRECTION_SWITCHES);
const stop = on_local_access_change((state) => {
    access.value = state === 'open';
});
if (link) {
    watch(
        [page, history, loaded],
        () => {
            link.grid.value = {
                page: page.value,
                switches: on.value,
                refresh: refresh_grid,
                history: history.value,
                loaded: [...loaded.value.values()],
            };
        },
        { immediate: true }
    );
    onBeforeUnmount(() => (link.grid.value = undefined));
}
const stale_cutoff = ref<number>();
let pending: AbortController | undefined;
let detail: AbortController | undefined;

function reset_detail() {
    stale_cutoff.value = undefined;
    detail?.abort();
    reading.value = false;
    history.value = undefined;
    group.value = 'All entries';
}

function close() {
    reset_detail();
    emit('cell');
}

watch(
    [highlighted, active],
    ([entry, row]) => {
        const saved = row?.id && loaded.value.get(row.id);
        if (saved && entry && !index.value.has(entry) && saved.entries.some((item) => item.id === entry)) history.value = saved;
        if (!entry) return;
        if (!entries.value.some((item) => item.id === entry)) group.value = 'All entries';
    },
    { flush: 'post' }
);
watch(selected, (next) => {
    reset_detail();
    if (next) {
        if (next.id !== null) loose.value = false;
        days.value = next.days;
        focus.value = next.id;
    }
});

function clear() {
    pending?.abort();
    editing.value = false;
    loading.value = false;
    page.value = undefined;
    loaded.value = new Map();
    reset_detail();
}

function failed(error: unknown) {
    if (
        is_local_access_blocked(error) ||
        (error instanceof MapFailure && ['off', 'not_operator', 'unknown_project', 'unplaced', 'no_session'].includes(error.code))
    ) {
        clear();
        emit('failed', error);
        return;
    }
    message.value =
        error instanceof MapFailure && error.code === 'full'
            ? 'Too many entries. Choose a shorter period.'
            : 'Direction unavailable. Refresh to check access and reload the evidence.';
}

function refresh_grid() {
    reread();
    if (!loading.value) void refresh(undefined, stale_cutoff.value ?? page.value?.cutoff);
}

async function refresh(saved?: number, cutoff?: number) {
    accepted.value = saved;
    clear();
    message.value = '';
    if (document.hidden || !access.value || !on.value?.includes('project_map')) {
        message.value = 'Cannot verify project map access.';
        return;
    }
    loading.value = true;
    pending = new AbortController();
    const { signal } = pending;
    try {
        const result = await load_direction(project, days.value, signal, cutoff);
        if (!signal.aborted && !document.hidden) page.value = result;
    } catch (error) {
        if (!signal.aborted) failed(error);
    } finally {
        if (!signal.aborted) loading.value = false;
    }
}

watch(sort, async () => {
    await nextTick();
    const chosen = table.value?.querySelector<HTMLElement>('.chosen');
    const box = table.value?.parentElement;
    if (chosen && box)
        box.scrollTop += chosen.getBoundingClientRect().top - box.getBoundingClientRect().top - (table.value?.tHead?.offsetHeight ?? 0);
});

watch([on, asked, access, days, () => project], () => {
    if (asked.value) void refresh();
});
onBeforeUnmount(() => {
    stop();
    clear();
});

function select_cell(row: DirectionRow, column: Column, toggle = true) {
    const same = active.value === row && selected.value?.column === column && !history.value;
    reset_detail();
    focus.value = row.id;
    emit('cell', toggle && same ? undefined : { id: row.id, column, days: days.value });
    if (!toggle) void nextTick(() => table.value?.querySelector<HTMLButtonElement>('button[aria-current="true"]')?.focus());
}

function toggle_entry(event: MouseEvent, feature: string | null, entry: string) {
    const details = (event.currentTarget as HTMLElement).closest('details');
    if (!feature || !link?.scene.value || !details || details.open) return;
    // The linked pick can set open before the browser toggles it. Open once, even for an unplotted entry.
    event.preventDefault();
    details.open = true;
    link.scene.value.pick({ feature, entry }, true);
}

function move(event: KeyboardEvent, position: number) {
    const button = event.target as HTMLButtonElement;
    const column = button.dataset.column as Column;
    const row = rows.value[position];
    if (column === 'both' && ['ArrowLeft', 'ArrowRight'].includes(event.key)) {
        event.preventDefault();
        if (event.key === 'ArrowRight' && active.value !== row) select_cell(row, 'both');
        if (event.key === 'ArrowLeft' && active.value === row) close();
        return;
    }
    const end = rows.value.length - 1;
    const target: Record<string, number> = {
        ArrowUp: Math.max(0, position - 1),
        ArrowDown: Math.min(end, position + 1),
        Home: 0,
        End: end,
    };
    if (!Object.hasOwn(target, event.key)) return;
    event.preventDefault();
    table.value?.querySelectorAll<HTMLButtonElement>('[data-column="' + column + '"]')[target[event.key]]?.focus();
}

function escape(event: KeyboardEvent) {
    if (!selected.value) return;
    event.stopPropagation();
    const opener = table.value?.querySelector<HTMLButtonElement>('button[aria-current="true"]');
    close();
    void nextTick(() => opener?.focus());
}

async function load_history() {
    if (!active.value || !page.value || reading.value) return;
    const { cutoff } = page.value;
    detail = new AbortController();
    const { signal } = detail;
    reading.value = true;
    try {
        const reply = await more_history(page.value, active.value.id, signal, history.value);
        if (signal.aborted || document.hidden) return;
        history.value = reply;
        if (reply.feature) loaded.value = new Map(loaded.value).set(reply.feature.id, reply);
        group.value = 'All entries';
    } catch (error) {
        if (!signal.aborted) {
            clear();
            if (error instanceof MapFailure && error.code === 'stale_rev') {
                stale_cutoff.value = cutoff;
                message.value = 'Evidence changed while loading history.';
            } else failed(error);
        }
    } finally {
        if (!signal.aborted) reading.value = false;
    }
}

// Restart at page one with the same time boundary. A further write leaves another explicit choice, never a retry loop.
async function refresh_history() {
    const row = selected.value;
    await refresh(undefined, stale_cutoff.value);
    if (row === selected.value && active.value) await load_history();
}

function when(at: number | null) {
    return at === null ? 'Unknown' : new Date(at * 1000).toLocaleString();
}

function count(n: number, noun: string) {
    return n + ' ' + noun + (n === 1 ? '' : 's');
}

function source_count(key: Group, n: number) {
    const kind = key === 'Reviews' ? 'review' : key === 'Findings' ? 'finding' : null;
    const gap = gaps.value.find((area) => area.kind === kind);
    if (!gap) return n;
    if (n) return n + ' · ' + gap.state;
    return gap.state === 'missing' ? 'none recorded' : gap.state === 'partial' ? 'partial' : 'unavailable';
}

function merges(n: number | null) {
    return 'Unproven merges · ' + (n ?? 'unknown');
}

const strips = computed(() => {
    const names = new Map(page.value?.questions.map((q) => [q.ref, q.title]));
    return rows.value.map((row) =>
        windows.map((period) => ({
            period,
            trails: depth_strip(cell_entries(row, period, index.value), names),
        }))
    );
});
</script>

<template>
    <section class="direction direction-grid" aria-label="Direction" @keydown.esc="escape">
        <div class="direction-bar">
            <h3>Direction</h3>
            <label
                >Period
                <select v-model="days" @change="close">
                    <option v-for="n in [1, 7, 14, 30, 90, 180, 365]" :key="n" :value="n">{{ n }} {{ n === 1 ? 'day' : 'days' }}</option>
                </select></label
            >
            <button @click="on?.includes('project_map') ? refresh() : reread()">Refresh direction</button>
            <button v-if="page" @click="editing = true">Edit feature rules</button>
        </div>
        <p v-if="accepted !== undefined" role="status">Feature rules accepted · v{{ accepted }}</p>
        <p v-if="!page" role="status">
            {{ message || (loading ? 'Reading evidence…' : 'Checking access…') }}
            <button v-if="stale_cutoff !== undefined" @click="refresh_history">Refresh direction and load history</button>
        </p>
        <template v-else>
            <div class="periods">
                <div v-for="period in windows" :key="period">
                    <b>{{ labels[period] }}</b> · {{ when(page.windows[period].after) }} → {{ when(page.windows[period].through) }}
                    <strong>{{ page.breadth[period] }} of {{ count(page.breadth.of, 'mapped feature') }} with proven work</strong>
                    {{
                        page.breadth.unproven_only[period] === null
                            ? 'Features with only unproven merges · unknown'
                            : page.breadth.unproven_only[period] + ' more with only unproven merges'
                    }}
                    <p>
                        {{ count(page.totals[period].changes, 'verified change') }} ·
                        {{ count(page.totals[period].decisions, 'decision') }} ·
                        {{ count(page.totals[period].experiments + page.totals[period].verifications, 'check') }}
                    </p>
                    <b>{{ count(page.totals[period].further, 'follow-up') }} on existing questions</b>
                </div>
            </div>
            <p v-if="!page.breadth.of">No mapped features. Edit rules to name areas of work.</p>
            <details v-if="page.groups.some((g) => g.unassigned)">
                <summary>Unassigned work by path · both periods</summary>
                <p>Shared entries may appear under more than one path.</p>
                <p v-for="area in page.groups.filter((g) => g.unassigned)" :key="area.path ?? ''">
                    {{ area.path ?? 'Path unknown' }} · {{ area.unassigned }} of {{ area.entries }} unassigned
                </p>
            </details>
            <p v-if="page.partial" role="status"><b>Partial evidence.</b> Counts cover visible work only.</p>
            <p v-if="gaps.length">
                Source gaps · {{ gaps.map((c) => [c.kind, c.state, c.reason].join(' · ').replaceAll('_', ' ')).join(' / ') }}
            </p>
            <details>
                <summary>
                    How to read these periods · rules v{{ page.version }} ·
                    {{ page.exceptions.reduce((sum, x) => sum + x.entries, 0) }} excluded through cutoff
                </summary>
                <p>
                    Each period excludes its start and includes its end. Breadth counts features with a verified change or decision. Shared
                    entries count once in project totals. Unassigned work stays outside breadth.
                </p>
                <p>
                    Depth numbers show the position on each question. Checks are experiments and verifications. A follow-up is a decision or
                    check after earlier evidence.
                </p>
                <p v-for="item in page.exceptions" :key="item.reason">
                    {{ item.reason === 'unscoped' ? 'Outside project scope' : item.reason }} · {{ item.entries }}
                </p>
                <p>After cutoff · {{ page.later }}. Open history on a row for earlier and excluded work.</p>
                <template v-if="page.remapping">
                    <b
                        >{{ page.remapping.moved.length }} entries changed features since v{{ page.remapping.version }} under the same
                        evidence</b
                    >
                    <p v-for="item in page.remapping.moved" :key="item.entry">
                        {{ index.get(item.entry)?.title }} · {{ feature_names(item.before, page.remapping.features) }} →
                        {{ feature_names(item.after, page.features) }}
                    </p>
                </template>
            </details>
            <div class="direction-bar">
                <label
                    >Order
                    <select v-model="sort">
                        <option value="order">Feature order</option>
                        <option value="recent">Latest work</option>
                        <option value="name">Name</option>
                    </select></label
                >
                <label><input v-model="loose" type="checkbox" @change="close" /> Unassigned only</label>
                <span>↑ ↓ move between rows · Tab across · Enter to inspect</span>
            </div>
            <div class="direction-scroll">
                <table ref="table" aria-label="Feature activity">
                    <thead>
                        <tr>
                            <th scope="col">Feature</th>
                            <th scope="col">Prior</th>
                            <th scope="col">Current</th>
                            <th scope="col">Depth by question</th>
                        </tr>
                    </thead>
                    <tbody v-for="(row, i) in rows" :key="row.id ?? 'none'">
                        <tr class="feature-row" :class="{ chosen: active === row }" @focusin="focus = row.id" @keydown="move($event, i)">
                            <th scope="row">
                                <button
                                    data-column="both"
                                    :tabindex="on_row === row.id ? 0 : -1"
                                    :aria-expanded="active === row"
                                    :aria-current="active === row && selected?.column === 'both'"
                                    @click="active === row ? close() : select_cell(row, 'both')"
                                >
                                    {{ active === row ? '▾' : '▸' }} {{ row.name }}
                                    <b v-if="row.mark">{{ row.mark }}</b>
                                    <small v-if="row.last !== null">Last counted · {{ when(row.last) }}</small>
                                    <small v-if="row.exceptions">{{ row.exceptions }} excluded</small>
                                </button>
                            </th>
                            <td v-for="period in windows" :key="period">
                                <button
                                    :data-column="period"
                                    :tabindex="on_row === row.id ? 0 : -1"
                                    :aria-current="active === row && selected?.column === period"
                                    @click="select_cell(row, period)"
                                >
                                    <b class="cell-label">{{ labels[period] }}</b>
                                    <template v-if="!row.mapped">Outside scope</template>
                                    <template v-else>
                                        {{ count(row[period].changes, 'change') }} · {{ count(row[period].decisions, 'decision') }}
                                        <small
                                            >{{ count(row[period].experiments + row[period].verifications, 'check') }} ·
                                            {{ count(row[period].further, 'follow-up') }}</small
                                        >
                                        <small>{{ merges(row[period].unproven_merges) }}</small>
                                    </template>
                                </button>
                            </td>
                            <td>
                                <button
                                    data-column="depth"
                                    :tabindex="on_row === row.id ? 0 : -1"
                                    :aria-current="active === row && selected?.column === 'depth'"
                                    @click="select_cell(row, 'depth')"
                                >
                                    <b class="cell-label">Depth</b>
                                    <template v-if="!row.mapped">Outside scope</template>
                                    <template v-else>
                                        <small v-for="{ period, trails } in strips[i]" :key="period">
                                            {{ labels[period] }} · {{ trails.length ? '' : 'No checks or decisions' }}
                                            <span v-for="trail in trails.slice(0, 2)" :key="trail.ref">
                                                <span class="question-name" :title="trail.question">{{ trail.question }}</span>
                                                {{ trail.sequence }}
                                            </span>
                                            <span v-if="trails.length > 2"> +{{ trails.length - 2 }} more questions</span>
                                        </small>
                                    </template>
                                </button>
                            </td>
                        </tr>
                        <tr v-if="active === row && selected" class="expanded-row">
                            <td colspan="4">
                                <div class="direction-bar">
                                    <b>{{ row.name }} · {{ history ? 'All history' : labels[selected.column] }}</b>
                                    <button v-if="row.id && show_goal" @click="show_goal">Compare goals · {{ row.name }}</button>
                                    <button @click="emit('feature', row.id)">Open timeline · {{ row.name }}</button>
                                    <button v-if="!history || history.next_after" :disabled="reading" @click="load_history">
                                        {{ reading ? 'Reading…' : history ? 'Load older entries' : 'Include earlier and excluded work' }}
                                    </button>
                                    <button v-if="history" @click="select_cell(row, selected.column, false)">Back to cell</button>
                                </div>
                                <p v-if="history">
                                    {{ history.entries.length }} of {{ history.total }} entries loaded · {{ history.counted }} counted
                                    overall. Filters apply to loaded entries.
                                </p>
                                <div class="evidence-groups">
                                    <button v-for="(items, key) in groups" :key="key" :aria-pressed="key === group" @click="group = key">
                                        {{ key }} · {{ source_count(key, items.length) }}
                                    </button>
                                </div>
                                <p
                                    v-if="
                                        !history &&
                                        selected.column !== 'depth' &&
                                        windows.some(
                                            (period) =>
                                                (selected?.column === 'both' || selected?.column === period) && row[period].unproven_merges
                                        )
                                    "
                                >
                                    Unproven merges are excluded from these entries. Include earlier and excluded work to inspect them.
                                </p>
                                <details open>
                                    <summary>
                                        {{ group }} · {{ source_count(group, entries.length) }}
                                        {{ history ? 'newest first' : 'oldest first' }}
                                    </summary>
                                    <p v-if="!entries.length">
                                        {{ !row.mapped ? 'Outside scope' : 'No matching entries in the available evidence.' }}
                                    </p>
                                    <details
                                        v-for="item in entries"
                                        :key="item.id"
                                        :data-shown="item.id"
                                        class="evidence-entry"
                                        :aria-current="highlighted === item.id"
                                        :open="highlighted === item.id"
                                    >
                                        <summary @click="toggle_entry($event, row.id, item.id)">
                                            <span>{{ when(item.at) }} · {{ item.window ?? 'Undated' }}</span>
                                            <b>{{ item.kind }} · {{ item.title }}</b>
                                            <span>{{ item.state }} · {{ count(item.record_count, 'record') }}</span>
                                        </summary>
                                        <p v-if="item.exception">
                                            Excluded · {{ item.exception === 'unscoped' ? 'outside project scope' : item.exception }}
                                        </p>
                                        <p v-if="item.unplaced">
                                            Unassigned ·
                                            {{
                                                { unknown: 'paths unknown', unmatched: 'no matching rule', nowhere: 'operator override' }[
                                                    item.unplaced
                                                ]
                                            }}
                                        </p>
                                        <p v-else>
                                            Assigned by {{ item.features.find((f) => f.feature === row.id)?.by }} ·
                                            {{
                                                feature_names(
                                                    item.features.map((f) => f.feature),
                                                    page.features
                                                )
                                            }}
                                        </p>
                                        <p v-for="q in item.questions" :key="q.ref">
                                            {{ questions.get(q.ref)?.kind.replace('_', ' ') }} · {{ questions.get(q.ref)?.title }}
                                            <b v-if="q.place">· position {{ q.place }}</b>
                                        </p>
                                        <p v-if="item.path_count">
                                            Paths · {{ item.paths.length }} of {{ item.path_count }} · {{ item.paths.join(', ') }}
                                        </p>
                                        <p v-if="item.records.length < item.record_count">
                                            Showing {{ item.records.length }} of {{ count(item.record_count, 'record') }}. Source counts may
                                            be incomplete.
                                        </p>
                                        <div v-for="record in item.records" :key="record.ref" class="evidence-record">
                                            <b>{{ record.kind.replace('_', ' ') }} · {{ record.proof ? 'proof' : 'context' }}</b>
                                            <div>
                                                {{ record.title }} · {{ record.state }} · {{ record.standing }}
                                                <small
                                                    >{{
                                                        Object.entries(record.locator)
                                                            .map(([k, v]) => k + ' ' + v)
                                                            .join(' · ')
                                                    }}
                                                    · {{ when(record.at) }}</small
                                                >
                                                <small v-if="record.coverage.state !== 'covered'"
                                                    >{{ record.coverage.state }} · {{ record.coverage.reason?.replaceAll('_', ' ') }}</small
                                                >
                                            </div>
                                            <button
                                                v-if="MAP_SOURCE_ID_RE.test(record.ref) || MAP_RECORD_ID_RE.test(record.ref)"
                                                @click="emit('inspect', record.ref, $event)"
                                            >
                                                Inspect {{ record.kind.replace('_', ' ') }}
                                            </button>
                                            <span v-else>{{ record.ref }}</span>
                                        </div>
                                    </details>
                                </details>
                            </td>
                        </tr>
                    </tbody>
                </table>
            </div>
            <FeatureEditor
                v-if="editing"
                :project="project"
                :version="page.version"
                @close="editing = false"
                @accepted="refresh"
                @failed="failed"
            />
        </template>
    </section>
</template>

<style scoped>
.evidence-entry[aria-current='true'] {
    border-inline-start: 3px solid var(--fui-accent);
    padding-inline-start: 8px;
}
.direction-grid {
    padding: 16px;
    font-size: 14px;
    font-variant-numeric: tabular-nums;
}
.direction-grid h3 {
    margin: 0 auto 0 0;
    color: var(--fui-accent);
    font: 700 17px var(--fui-mono);
}
.direction-grid :is(button, select, summary) {
    min-height: 44px;
    overflow-wrap: anywhere;
}
.direction-grid summary,
.direction-bar label {
    cursor: pointer;
    align-content: center;
}
.direction-bar,
.evidence-groups {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    margin-bottom: 8px;
}
.direction-bar span {
    color: var(--rack-muted);
}
.periods {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    border: 1px solid var(--line);
}
.periods > div {
    padding: 12px;
}
.periods > div:last-child {
    background: var(--lit);
}
.periods strong {
    display: block;
    font-size: 18px;
    margin-top: 8px;
}
.direction-scroll {
    max-height: 65dvh;
    overflow: auto;
    scroll-padding-top: 52px;
    border: 1px solid var(--line);
}
.direction-grid table {
    table-layout: fixed;
    border-spacing: 0;
    width: 100%;
    text-align: left;
}
.direction-grid thead th {
    position: sticky;
    top: 0;
    background: var(--rack-base);
    padding: 10px;
    z-index: 1;
}
.direction-grid :is(td, th) {
    border-bottom: 1px solid var(--line);
    padding: 0;
}
.direction-grid .feature-row button {
    display: block;
    width: 100%;
    margin: 0;
    background: transparent;
    border: 0;
    text-align: left;
    outline-offset: -4px;
    padding: 10px;
    font: inherit;
}
.direction-grid .feature-row th {
    border-inline-start: 4px solid transparent;
}
.direction-grid .chosen th {
    border-inline-start-color: var(--fui-accent);
}
.direction-grid .feature-row:is(:hover, :focus-within),
.direction-grid .chosen {
    background: var(--lit);
}
.direction-grid button:is([aria-current='true'], [aria-pressed='true']) {
    box-shadow: inset 0 -3px var(--fui-accent);
    color: var(--fui-accent);
    font-weight: 700;
}
.question-name {
    display: block;
    overflow-wrap: anywhere;
    color: var(--rack-text);
    font-weight: 600;
}
.direction-grid small {
    display: block;
    font-size: 13px;
    color: var(--rack-muted);
}
.direction-grid .feature-row th b {
    display: block;
    color: var(--fui-accent);
}
.direction-grid .cell-label {
    position: absolute;
    clip-path: inset(50%);
    width: 1px;
    height: 1px;
}
.direction-grid .expanded-row td {
    padding: 12px;
}
.evidence-record,
.evidence-entry summary {
    display: grid;
    align-items: center;
    grid-template-columns: 1fr 2fr 1fr;
    gap: 8px;
    padding: 6px;
    border-block-start: 1px solid var(--line);
}
.evidence-entry summary b::before {
    content: '▸ ';
}
.evidence-entry[open] summary b::before {
    content: '▾ ';
}
.evidence-entry[open] {
    background: var(--rack-base);
    padding: 8px;
}
@container (max-width: 669px) {
    .periods,
    .evidence-record,
    .evidence-entry summary {
        grid-template-columns: minmax(0, 1fr);
    }
    .direction-grid thead {
        display: none;
    }
    .direction-grid :is(table, tbody, .expanded-row, .expanded-row td) {
        display: block;
    }
    .direction-grid .feature-row {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .direction-grid .feature-row :is(th, td:last-child) {
        grid-column: span 2;
    }
    .direction-grid .cell-label {
        display: block;
        clip-path: none;
        position: static;
        width: auto;
        height: auto;
    }
    .direction-grid :is(button, summary, select) {
        scroll-margin-top: 160px;
    }
    .direction-scroll {
        scroll-padding-top: 0;
    }
}
@media (forced-colors: active) {
    .direction-grid button:is([aria-current='true'], [aria-pressed='true']) {
        border: 2px solid Highlight;
    }
}
</style>
