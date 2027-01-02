<script setup lang="ts">
import { inject, computed, defineAsyncComponent, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue';
import {
    map_branch_entries,
    MAP_DIRECTION_DAYS_DEFAULT,
    type MapDirectionReply,
    type MapFeatureHistoryReply,
} from '@tldrack/schemas/map-direction.ts';
import { MAP_SOURCE_ID_RE } from '@tldrack/schemas/project-map.ts';
import { MAP_RECORD_ID_RE } from '@tldrack/schemas/project-map-ids.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { use_section_switches } from '../findings-page/section-switches.ts';
import { is_local_access_blocked, on_local_access_change } from '../engine/terminal/local-network-gate.ts';
import { SHOW_GOAL } from './selection.ts';
import { SPACE_LINK } from './space-link.ts';
import { branch_history } from './feature-tree.ts';
import FeatureTree from './FeatureTree.vue';
import { map_hash, type MapCell } from './address.ts';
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
import EraseButton from './EraseButton.vue';

const FeatureEditor = defineAsyncComponent(() => import('./FeatureEditor.vue'));
const {
    project,
    cell = undefined,
    compact,
    reveal = undefined,
} = defineProps<{ project: string; cell?: MapCell; reveal?: string | null; compact?: boolean }>();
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
const combined = shallowRef<Awaited<ReturnType<typeof branch_history>>>();
const past = computed(() => combined.value ?? history.value);
const more = computed(() => combined.value?.more ?? history.value?.next_after);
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
const grid = ref<HTMLElement>();
const tree = shallowRef<InstanceType<typeof FeatureTree>>();
const branch = ref(false);
const filters = ref(false);
const show_rows = computed(() => !compact || !!page.value?.features.length || !!cell);
const selected = computed(() => cell);
const rows = computed(() => (page.value ? direction_rows(page.value, sort.value, loose.value) : []));
const feature = computed(() => page.value?.features.find((f) => f.id === cell?.id));
const whole = computed(() =>
    feature.value && page.value?.features.some((f) => f.parent === feature.value?.id) ? feature.value.own_and_below : undefined
);
const branch_work = computed(() =>
    page.value && whole.value && feature.value
        ? map_branch_entries(page.value.features, page.value.entries).get(feature.value.id)
        : undefined
);
const active = computed(() => rows.value.find((row) => row.id === selected.value?.id));
const index = computed(() => new Map(page.value?.entries.map((e) => [e.id, e])));
const named = computed(() => past.value?.questions ?? page.value?.questions ?? []);
const questions = computed(() => new Map(named.value.map((q) => [q.ref, q])));
const groups = computed(() => {
    if (past.value) return evidence_groups(past.value.entries, named.value);
    if (branch.value && branch_work.value && selected.value) {
        const column = selected.value.column;
        return evidence_groups(
            branch_work.value.filter((e) => column === 'both' || e.window === column),
            named.value
        );
    }
    const entries = active.value && selected.value ? cell_entries(active.value, selected.value.column, index.value) : [];
    return evidence_groups(entries, named.value);
});
type Group = keyof typeof groups.value;
const group = ref<Group>('All entries');
const entries = computed(() => groups.value[group.value]);
const gaps = computed(() => page.value?.coverage.filter((c) => c.state !== 'covered') ?? []);
const access = ref(true);
const { on, asked, reread } = use_section_switches((path) => bridge_origin() + path, DIRECTION_SWITCHES);
const stop = on_local_access_change((state) => {
    access.value = state === 'open';
});
function edit_features() {
    if (page.value) editing.value = true;
}
if (link) {
    watch(
        [page, history, loaded, tree],
        () => {
            link.grid.value = {
                page: tree.value && page.value,
                switches: on.value,
                refresh: refresh_grid,
                open_branches: tree.value?.open_branches,
                toggle_branch: tree.value?.toggle_branch,
                edit_features,
                history: history.value,
                loaded: [...loaded.value.values()],
            };
        },
        { immediate: true }
    );
    onBeforeUnmount(() => (link.grid.value = undefined));
}
const stale_cutoff = ref<number>();
let stale_branch = false;
let pending: AbortController | undefined;
let detail: AbortController | undefined;

function reset_detail(include_descendants = false) {
    branch.value = include_descendants;
    stale_cutoff.value = undefined;
    detail?.abort();
    reading.value = false;
    history.value = undefined;
    combined.value = undefined;
    group.value = 'All entries';
}

function close() {
    reset_detail();
    emit('cell');
}

watch(
    [highlighted, active],
    ([entry, row]) => {
        if (entry && branch.value) reset_detail();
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

watch([sort, active, () => reveal], async () => {
    await nextTick();
    const chosen = grid.value?.querySelector<HTMLElement>('.feature-tree [aria-selected=true]');
    const box = grid.value?.querySelector<HTMLElement>('.feature-tree');
    if (chosen && box) {
        const top = chosen.offsetTop - box.offsetTop;
        if (top < box.scrollTop || top + chosen.offsetHeight > box.scrollTop + box.clientHeight) box.scrollTop = top;
    }
});
watch(
    () => reveal,
    (id) => {
        if (id) loose.value = false;
    }
);

watch([on, asked, access, days, () => project], () => {
    if (asked.value) void refresh();
});
onBeforeUnmount(() => {
    stop();
    clear();
});

function select_cell(row: DirectionRow, column: Column) {
    const same = active.value === row && selected.value?.column === column && !past.value;
    reset_detail();
    emit('cell', same ? undefined : { id: row.id, column, days: days.value });
    if (column === 'both' && !same)
        void nextTick(() => grid.value?.querySelector('.expanded-row h3')?.scrollIntoView({ block: 'nearest' }));
}

function back_to_cell() {
    reset_detail(branch.value);
    if (!branch.value) emit('cell', selected.value);
    void nextTick(() => grid.value?.querySelector<HTMLButtonElement>('[data-column][aria-current="true"]')?.focus());
}

function toggle_entry(event: MouseEvent, feature: string | null, entry: string) {
    const details = (event.currentTarget as HTMLElement).closest('details');
    if (!feature || !link?.scene.value || !details || details.open) return;
    // The linked pick can set open before the browser toggles it. Open once, even for an unplotted entry.
    event.preventDefault();
    details.open = true;
    link.scene.value.pick({ feature, entry }, true);
}

function escape(event: KeyboardEvent) {
    if (!selected.value) return;
    event.stopPropagation();
    const opener = grid.value?.querySelector<HTMLButtonElement>('[role=treeitem][aria-selected=true]');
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
        const id = active.value.id;
        if (branch.value && id) {
            const result = await branch_history(page.value, id, signal, combined.value?.pages);
            if (signal.aborted || document.hidden) return;
            combined.value = result;
        } else {
            const reply = await more_history(page.value, id, signal, history.value);
            if (signal.aborted || document.hidden) return;
            history.value = reply;
            if (reply.feature) loaded.value = new Map(loaded.value).set(reply.feature.id, reply);
        }
        group.value = 'All entries';
    } catch (error) {
        if (!signal.aborted) {
            stale_branch = branch.value;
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
    if (row === selected.value && active.value) {
        branch.value = stale_branch && !!whole.value;
        await load_history();
    }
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
    return windows.map((period) => ({
        period,
        trails: active.value ? depth_strip(cell_entries(active.value, period, index.value), names) : [],
    }));
});
function toggle_scope() {
    branch.value = !branch.value;
    group.value = 'All entries';
}
</script>

<template>
    <section ref="grid" class="direction direction-grid" aria-label="Direction" @keydown.esc="escape">
        <div class="direction-bar">
            <h3>{{ page && !page.features.length ? 'No features yet' : 'Features' }}</h3>
            <button v-show="!compact" :aria-expanded="filters" @click="filters = !filters">Periods &amp; filters · {{ days }}d</button>
            <button
                v-if="page"
                v-show="!compact || !page.features.length"
                :class="{ primary: !page.features.length }"
                @click="edit_features"
            >
                {{ page.features.length ? 'Edit feature rules' : 'Start a feature tree' }}
            </button>
        </div>
        <div v-show="(!compact && filters) || !!message" class="direction-bar">
            <label
                >Period
                <select v-model="days" @change="close">
                    <option v-for="n in [1, 7, 14, 30, 90, 180, 365]" :key="n" :value="n">{{ n }} {{ n === 1 ? 'day' : 'days' }}</option>
                </select></label
            >
            <button @click="on?.includes('project_map') ? refresh() : reread()">Refresh direction</button>
        </div>
        <p v-if="accepted !== undefined" role="status">Feature rules accepted · v{{ accepted }}</p>
        <p v-if="!page" role="status">
            {{ message || (loading ? 'Reading evidence…' : 'Checking access…') }}
            <button v-if="stale_cutoff !== undefined" @click="refresh_history">Refresh direction and load history</button>
        </p>
        <template v-else>
            <div v-show="!compact && filters">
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
                        The tree counts entries in both periods. Shared entries count once per branch. Each period excludes its start and
                        includes its end. Breadth counts features with a verified change or decision. Shared entries count once in project
                        totals. Unassigned work stays outside breadth.
                    </p>
                    <p>
                        Depth numbers show the position on each question. Checks are experiments and verifications. A follow-up is a
                        decision or check after earlier evidence.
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
                    <span>↑ ↓ move · → open · ← close · Enter to inspect</span>
                </div>
            </div>
            <p v-if="selected && !active" role="status">This feature is unavailable.</p>
            <div v-show="show_rows" class="legend">
                <span>Entries · two {{ days }}-day periods</span>
                <span v-if="!loose && page.features.some((f) => f.parent)">Branch includes descendants</span>
                <span v-if="tree?.marks.has('?')">? Partial or unknown</span>
                <span v-if="tree?.marks.has('*')">* Excluded work</span>
            </div>
            <FeatureTree
                v-show="show_rows"
                ref="tree"
                :key="project"
                :page="page"
                :selected="selected?.id"
                :both="selected?.column === 'both'"
                :reveal="reveal"
                :rows="rows"
                @choose="(row) => (active === row ? close() : select_cell(row, 'both'))"
                @close="close"
            />
            <div v-if="active && selected" class="expanded-row" :class="{ chosen: selected.column !== 'both' }">
                <div class="direction-bar">
                    <h3>{{ active.name }} · Own work</h3>
                    <span>{{ active.mark }}</span>
                    <span v-if="active.last !== null">Last counted · {{ when(active.last) }}</span>
                    <span v-if="active.exceptions">{{ active.exceptions }} excluded</span>
                    <a v-if="active.id" :href="map_hash({ project, feature: active.id, ref: null, known_at: null })">Feature link</a>
                    <button @click="close">Close</button>
                </div>
                <EraseButton v-if="feature" :project="project" :item="feature" :version="page.version" />
                <div class="metrics">
                    <template v-for="period in windows" :key="period">
                        <button :data-column="period" :aria-current="selected?.column === period" @click="select_cell(active, period)">
                            <b class="cell-label">{{ labels[period] }}</b>
                            <template v-if="!active.mapped">Outside scope</template>
                            <template v-else>
                                {{ count(active[period].changes, 'change') }} · {{ count(active[period].decisions, 'decision') }}
                                <small
                                    >{{ count(active[period].experiments + active[period].verifications, 'check') }} ·
                                    {{ count(active[period].further, 'follow-up') }}</small
                                >
                                <small>{{ merges(active[period].unproven_merges) }}</small>
                            </template>
                        </button>
                    </template>
                    <button data-column="depth" :aria-current="selected?.column === 'depth'" @click="select_cell(active, 'depth')">
                        <b class="cell-label">Depth</b>
                        <template v-if="!active.mapped">Outside scope</template>
                        <template v-else>
                            <small v-for="{ period, trails } in strips" :key="period">
                                {{ labels[period] }} · {{ trails.length ? '' : 'No checks or decisions' }}
                                <span v-for="trail in trails.slice(0, 2)" :key="trail.ref">
                                    <span class="question-name" :title="trail.question">{{ trail.question }}</span>
                                    {{ trail.sequence }}
                                </span>
                                <span v-if="trails.length > 2"> +{{ trails.length - 2 }} more questions</span>
                            </small>
                        </template>
                    </button>
                </div>
                <div v-if="whole" class="branch">
                    <strong>Own and below · {{ whole.exceptions }} excluded{{ whole.partial ? ' · partial' : '' }}</strong>
                    <p v-for="period in windows" :key="period">
                        {{ labels[period] }} · {{ count(whole[period].changes, 'change') }} ·
                        {{ count(whole[period].decisions, 'decision') }} ·
                        {{ count(whole[period].experiments + whole[period].verifications, 'check') }} ·
                        {{ count(whole[period].further, 'follow-up') }} · {{ merges(whole[period].unproven_merges) }}
                    </p>
                    <button v-if="!past && !reading && selected.column !== 'depth'" :aria-pressed="branch" @click="toggle_scope">
                        {{ branch ? 'Show own entries' : 'Include descendants' }}
                    </button>
                </div>
                <div class="direction-bar">
                    <b>{{ active.name }} · {{ branch ? 'Own and below · ' : '' }}{{ past ? 'All history' : labels[selected.column] }}</b>
                    <button v-if="active.id && show_goal" @click="show_goal">Compare goals · {{ active.name }}</button>
                    <button @click="emit('feature', active.id)">Open timeline · {{ active.name }}</button>
                    <button v-if="!past || more" :disabled="reading" @click="load_history">
                        {{ reading ? 'Reading…' : past ? 'Load older entries' : 'Include earlier and excluded work' }}
                    </button>
                    <button v-if="past" @click="back_to_cell">Back to cell</button>
                </div>
                <p v-if="combined">{{ combined.entries.length }} entries loaded{{ more ? ' · More available' : '' }}</p>
                <p v-else-if="history">
                    {{ history.entries.length }} of {{ history.total }} entries loaded · {{ history.counted }} counted overall. Filters
                    apply to loaded entries.
                </p>
                <div class="evidence-groups">
                    <button v-for="(items, key) in groups" :key="key" :aria-pressed="key === group" @click="group = key">
                        {{ key }} · {{ source_count(key, items.length) }}
                    </button>
                </div>
                <p
                    v-if="
                        !past &&
                        selected.column !== 'depth' &&
                        windows.some(
                            (period) =>
                                (selected?.column === 'both' || selected?.column === period) &&
                                (branch ? whole : active)?.[period].unproven_merges
                        )
                    "
                >
                    Unproven merges are excluded from these entries. Include earlier and excluded work to inspect them.
                </p>
                <details open>
                    <summary>
                        {{ group }} · {{ source_count(group, entries.length) }}
                        {{ past ? 'newest first' : 'oldest first' }}
                    </summary>
                    <p v-if="!entries.length">
                        {{ !branch && !active.mapped ? 'Outside scope' : 'No matching entries in the available evidence.' }}
                    </p>
                    <details
                        v-for="item in entries"
                        :key="item.id"
                        :data-shown="item.id"
                        class="evidence-entry"
                        :aria-current="highlighted === item.id"
                        :open="highlighted === item.id"
                    >
                        <summary @click="toggle_entry($event, branch ? null : active.id, item.id)">
                            <span>{{ when(item.at) }} · {{ item.window ?? 'Undated' }}</span>
                            <b>{{ item.kind }} · {{ item.title }}</b>
                            <span>{{ item.state }} · {{ count(item.record_count, 'record') }}</span>
                        </summary>
                        <p v-if="item.exception">
                            Excluded · {{ item.exception === 'unscoped' ? 'outside project scope' : item.exception }}
                        </p>
                        <p v-if="item.unplaced">
                            Unassigned ·
                            {{ { unknown: 'paths unknown', unmatched: 'no matching rule', nowhere: 'operator override' }[item.unplaced] }}
                        </p>
                        <p v-else>
                            <template v-if="!branch">Assigned by {{ item.features.find((f) => f.feature === active?.id)?.by }} ·</template
                            ><template v-else>Assigned to </template>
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
                        <p v-if="item.path_count">Paths · {{ item.paths.length }} of {{ item.path_count }} · {{ item.paths.join(', ') }}</p>
                        <p v-if="item.records.length < item.record_count">
                            Showing {{ item.records.length }} of {{ count(item.record_count, 'record') }}. Source counts may be incomplete.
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
.direction-grid .primary {
    border-color: var(--fui-accent);
    background: var(--lit);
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
.legend {
    display: flex;
    gap: 4px 18px;
    flex-wrap: wrap;
    color: var(--rack-muted);
    padding: 6px 0;
}
.expanded-row {
    padding: 14px 0;
}
.metrics {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 6px;
    margin-block: 8px;
}
.metrics button {
    text-align: left;
    font: inherit;
}
.cell-label {
    display: block;
}
.branch {
    padding: 10px;
    border-inline-start: 3px solid var(--fui-accent);
    margin-block: 10px;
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
    .metrics {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .metrics button:last-child {
        grid-column: span 2;
    }
    .direction-grid :is(button, summary, select) {
        scroll-margin-top: 160px;
    }
}
@media (forced-colors: active) {
    .direction-grid button:is([aria-current='true'], [aria-pressed='true']) {
        border: 2px solid Highlight;
    }
}
</style>
