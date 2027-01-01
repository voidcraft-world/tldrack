<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue';
import type { SourceRef } from '@tldrack/schemas/project-map.ts';
import type { TimelineReply, TimelineRequest } from '@tldrack/schemas/map-timeline.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { on_local_access_change } from '../engine/terminal/local-network-gate.ts';
import { use_section_switches } from '../findings-page/section-switches.ts';
import { MapFailure } from './client.ts';
import { end_of_day, local_day, stops, timeline_reader } from './cutoff.ts';
import { timeline_selection, type TimelinePoint } from './selection.ts';

const DecisionTree = defineAsyncComponent(() => import('./DecisionTree.vue'));
const SourceDrawer = defineAsyncComponent(() => import('./SourceDrawer.vue'));
const props = defineProps<{ project: string; known_at: number | null; point: TimelinePoint }>();
const emit = defineEmits<{ select: [id: string]; close: []; failed: [error: unknown] }>();
const dialog = ref<HTMLDialogElement>();
const back = ref<HTMLButtonElement>();
const selection = shallowRef(timeline_selection(props.project, props.known_at, props.point));
const reply = shallowRef<TimelineReply>();
const cut = timeline_reader();
const busy = ref(false);
const lost = ref(false);
const filter = defineModel<string>('filter', { required: true });
const dates = ref<number[]>([]);
const now = ref(0);
const through = computed(() => selection.value.cutoff);
const index = computed(() => dates.value.filter((date) => date <= (through.value ?? Infinity)).length - 1);
const previous = computed(() => {
    const at = through.value;
    return at === null || dates.value[index.value] < at ? index.value : index.value - 1;
});
const stamp = (at: number | null) => (at === null ? 'Date unknown' : new Date(at * 1000).toLocaleString());
const rows = computed(() => {
    const query = filter.value.trim().toLowerCase();
    return (
        reply.value?.events.filter(
            (event) =>
                !query ||
                [event.source.title, event.source.kind, ...event.files.map((file) => file.path)].some((word) =>
                    word.toLowerCase().includes(query)
                )
        ) ?? []
    );
});
const tree = computed(() => reply.value?.tree);
const card = computed(() => tree.value?.page.records.find((r) => r.id === selection.value.ref));
const cited = shallowRef<SourceRef>();
const drawer = computed(
    () => selection.value.file ?? cited.value?.id ?? (selection.value.ref?.startsWith('decision-') ? selection.value.ref : null)
);
const checked = new Map<string, SourceRef>();
const places: { opener: HTMLElement; top: number; selection: TimelineRequest }[] = [];
const { on } = use_section_switches(
    (path) => bridge_origin() + path,
    ['project_map', 'shared_memory', 'adversarial_review', 'lead_lessons', 'playbooks']
);
const stop = on_local_access_change((state) => {
    if (state !== 'open') emit('failed', new MapFailure('off'));
});
watch(on, (enabled, previous) => {
    if (enabled && (previous || !enabled.includes('project_map'))) {
        reply.value = undefined;
        cited.value = undefined;
        if (!enabled.includes('project_map') || places.length) emit('failed', new MapFailure('off'));
        else void load(selection.value);
    }
});

async function load(request: TimelineRequest) {
    selection.value = request;
    if (!request.ref && history.state?.timeline === 0) {
        const point = { feature: request.feature, cutoff: request.cutoff, known_only: known_only.value };
        history.replaceState({ ...history.state, point }, '');
    }
    lost.value = false;
    busy.value = true;
    try {
        const result = await cut.load(request);
        if (!result || document.hidden || selection.value !== request) return;
        reply.value = result;
        now.value = result.read_at;
        if (request.cutoff === null || !dates.value.length) dates.value = stops(result.events);
    } catch (error) {
        if (selection.value !== request) return;
        reply.value = undefined;
        if (error instanceof MapFailure && error.code === 'unknown_ref') lost.value = true;
        else emit('failed', error);
    } finally {
        if (selection.value === request) busy.value = false;
    }
}

function scrub(cutoff: number | null) {
    void load({ ...selection.value, cutoff, known_at: props.known_at ?? (known_only.value ? cutoff : null) });
}
const known_only = ref(props.known_at !== null || props.point.known_only);
watch(known_only, () => scrub(through.value));
function change_feature(event: Event) {
    dates.value = [];
    void load({ ...selection.value, feature: (event.target as HTMLSelectElement).value || null, cutoff: null, known_at: props.known_at });
}
function change_date(event: Event) {
    scrub(end_of_day((event.target as HTMLInputElement).value, now.value));
}
function slide(event: Event) {
    scrub(dates.value[(event.target as HTMLInputElement).valueAsNumber]);
}
function remember(event: MouseEvent) {
    places.push({ opener: event.currentTarget as HTMLElement, top: dialog.value?.scrollTop ?? 0, selection: selection.value });
    history.pushState({ ...history.state, timeline: places.length }, '');
}
async function inspect(event: MouseEvent, record: string, file: string | null = null) {
    remember(event);
    const request = { ...selection.value, ref: record, file };
    await load(request);
    if (!drawer.value && selection.value === request) {
        dialog.value?.scrollTo(0, 0);
        back.value?.focus();
    }
}
function citation(source: SourceRef, event: MouseEvent) {
    remember(event);
    cited.value = source;
}
function close() {
    if (history.state?.timeline !== undefined) history.back();
    else emit('close');
}
async function popped() {
    const prior = places.pop();
    if (!prior || history.state?.timeline !== places.length) {
        dialog.value?.close();
        emit('close');
        return;
    }
    if (cited.value) cited.value = undefined;
    else await load(prior.selection);
    await nextTick();
    if (dialog.value) dialog.value.scrollTop = prior.top;
    (prior.opener.isConnected ? prior.opener : back.value)?.focus({ preventScroll: true });
}
onMounted(() => {
    window.addEventListener('popstate', popped);
    dialog.value?.showModal();
    void load(selection.value);
});
onUnmounted(() => {
    cut.cancel();
    stop();
    window.removeEventListener('popstate', popped);
});
</script>

<template>
    <dialog ref="dialog" aria-labelledby="timeline-title" @cancel.prevent="close" @keydown.esc.stop>
        <div class="heading">
            <button ref="back" autofocus @click="close">← {{ selection.ref ? 'Timeline' : 'Map' }}</button>
            <h2 id="timeline-title">Feature timeline</h2>
            <span v-if="reply">Feature version {{ reply.version }}</span>
        </div>
        <div v-show="!selection.ref">
            <div class="controls">
                <label
                    >Feature
                    <select :value="selection.feature ?? ''" @change="change_feature" @keydown.esc.stop>
                        <option value="">Unassigned</option>
                        <option v-for="feature in reply?.features" :key="feature.id" :value="feature.id">{{ feature.name }}</option>
                    </select>
                </label>
                <label
                    >Through date
                    <input
                        type="date"
                        min="1970-01-01"
                        :max="now ? local_day(now) : undefined"
                        :value="through === null ? '' : local_day(through)"
                        @change="change_date"
                    />
                </label>
                <label
                    >Filter events
                    <input type="search" v-model="filter" placeholder="Title, kind or path" />
                </label>
                <button @click="scrub(null)">Latest</button>
            </div>
            <div class="rail" v-if="dates.length">
                <button aria-label="Previous event" :disabled="previous < 0" @click="scrub(dates[previous])">←</button>
                <input
                    type="range"
                    min="0"
                    :max="dates.length - 1"
                    :value="Math.max(index, 0)"
                    aria-label="Merge or event date"
                    :aria-valuetext="stamp(through ?? dates[index])"
                    @input="slide"
                />
                <button aria-label="Next event" :disabled="index >= dates.length - 1" @click="scrub(dates[index + 1])">→</button>
            </div>
            <p class="point" aria-live="polite">
                {{ through === null ? 'Latest evidence' : 'Through ' + stamp(through) }} · {{ dates.length }} stops · merges when available
            </p>
            <label v-if="known_at === null" class="known"
                ><input type="checkbox" v-model="known_only" /> Only what the map knew by this time</label
            >
            <p v-else>Known by {{ stamp(known_at) }}</p>
            <div v-if="reply" v-show="!busy">
                <details v-if="reply.gaps.length">
                    <summary>Gaps in evidence · {{ reply.gaps.length }}</summary>
                    <p v-for="gap in reply.gaps" :key="gap">{{ gap.replaceAll('_', ' ') }}</p>
                </details>
                <p v-if="!rows.length">No matching evidence at this point. Try another feature or date.</p>
                <p role="status">{{ rows.length }} of {{ reply.events.length }} events at this point</p>
                <ol aria-label="Events">
                    <li
                        v-for="item in rows"
                        :data-shown="item.source.ref"
                        :key="item.source.ref + '-' + item.source.at + '-' + item.source.locator.rev"
                    >
                        <div class="time">
                            <strong>{{ stamp(item.source.at) }}</strong>
                            <span
                                >{{ item.recorded ? 'Observed' : 'Read now · first observation unknown' }} ·
                                {{ stamp(item.observed_at) }}</span
                            >
                            <b v-if="item.recorded && item.source.at !== null && item.observed_at > item.source.at">Backfilled</b>
                        </div>
                        <div>
                            <span>{{ item.source.kind }} · {{ item.source.state }} {{ item.source.proof ? '· verified' : '' }}</span>
                            <h3>{{ item.source.title }}</h3>
                            <p v-if="item.detail">{{ item.detail }}</p>
                            <p v-if="item.revision">
                                <code>{{ item.revision }}</code>
                            </p>
                            <button v-if="item.record?.startsWith('result-')" @click="inspect($event, item.record)">
                                Open decision tree →
                            </button>
                            <button v-else-if="item.record?.startsWith('decision-')" @click="inspect($event, item.record)">
                                Inspect decision →
                            </button>
                            <button v-if="item.record && known_at === null" @click="emit('select', item.record)">
                                Open current {{ item.record.split('-')[0] }} →
                            </button>
                            <details v-if="item.files.length">
                                <summary>Changed files · {{ item.files.length + item.more }}</summary>
                                <button
                                    v-for="file in item.files"
                                    :key="file.id"
                                    class="file"
                                    @click="inspect($event, item.record!, file.id)"
                                >
                                    {{ file.path }} {{ file.symbol }}
                                </button>
                                <p v-if="item.more">{{ item.more }} more files omitted.</p>
                            </details>
                            <p v-else-if="item.source.kind === 'merge'">No file list available.</p>
                        </div>
                    </li>
                </ol>
            </div>
        </div>
        <p v-if="busy" role="status">Checking evidence…</p>
        <p v-else-if="lost" role="alert">This reference is no longer available.</p>
        <template v-else-if="tree && card && selection.ref">
            <p>{{ through === null ? 'Latest evidence' : 'Through ' + stamp(through) }}</p>
            <DecisionTree
                :card="card"
                :page="tree.page"
                :snapshot="tree"
                :checked="checked"
                @inspect="citation"
                @failed="emit('failed', $event)"
            />
        </template>
        <SourceDrawer
            v-if="!busy && reply && drawer"
            :project="project"
            :id="drawer"
            :record="card ?? null"
            :cited="cited"
            :dated="reply"
            @access_lost="emit('failed', $event)"
            @close="close"
        />
    </dialog>
</template>

<style scoped>
dialog {
    color: inherit;
    background: var(--rack-surface);
    border: 1px solid var(--line);
    padding: 0 18px 20px;
    box-sizing: border-box;
    width: min(72rem, 96vw);
    max-width: 96vw;
    height: 92dvh;
    overscroll-behavior: contain;
    overflow-wrap: anywhere;
}
dialog::backdrop {
    background: rgb(0 0 0 / 62%);
}
.heading,
.controls,
.rail,
.known {
    display: flex;
    gap: 12px;
    align-items: center;
}
.heading,
.controls {
    flex-wrap: wrap;
}
.heading {
    position: sticky;
    top: 0;
    z-index: 3;
    background: var(--rack-surface);
    padding: 12px 0;
    border-bottom: 1px solid var(--line);
}
.controls {
    margin: 16px 0;
    align-items: flex-end;
}
.controls label {
    display: grid;
    flex: 1 1 10rem;
    min-width: 0;
    gap: 4px;
}
.controls input {
    box-sizing: border-box;
    width: 100%;
    min-width: 0;
    background: var(--rack-base);
    color: inherit;
    padding: 8px;
    border: 1px solid var(--line);
    font: inherit;
}
.controls :is(input, select),
button,
summary,
.known {
    min-height: 44px;
}
.rail input {
    flex: 1;
    min-width: 0;
    height: 44px;
}
.rail button {
    min-width: 44px;
}
button:disabled {
    opacity: 0.55;
    cursor: default;
}
input {
    accent-color: var(--fui-accent);
}
.point,
.time b {
    color: var(--fui-accent);
    font-weight: 700;
}
summary {
    cursor: pointer;
    line-height: 44px;
}
ol {
    list-style: none;
    margin: 0;
    padding: 0;
}
li {
    display: grid;
    grid-template-columns: minmax(12rem, 1fr) 3fr;
    gap: 16px;
    padding: 16px 0;
    border-top: 1px solid var(--line);
}
.time {
    display: grid;
    align-content: start;
    gap: 4px;
    border-left: 3px solid var(--fui-accent);
    padding-left: 12px;
}
span {
    font-size: 14px;
    color: var(--rack-muted);
}
h3 {
    margin: 4px 0;
}
code {
    font-size: 14px;
    user-select: text;
}
.file {
    display: block;
    margin: 4px 0;
    text-align: left;
}
@media (max-width: 660px) {
    li {
        grid-template-columns: minmax(0, 1fr);
    }
    dialog {
        padding: 0 12px 16px;
    }
    .heading span {
        display: none;
    }
}
</style>
