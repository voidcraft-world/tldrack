<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, ref, shallowRef, watch, watchEffect } from 'vue';
import { MAP_SOURCE_ID_RE, type MapRecord } from '@tldrack/schemas/project-map.ts';
import { MAP_RECORD_ID_RE } from '@tldrack/schemas/project-map-ids.ts';
import type { MapAddress } from './address.ts';
import type { map_navigation } from './selection.ts';
import { NAMED_STACKS } from './scene-camera.ts';
import { scene_input } from './scene-input.ts';
import { scene_read } from './scene-read.ts';
import { SPACE_LINK, space_link } from './space-link.ts';
import {
    create_scene,
    dispose_scene,
    INK,
    update_scene,
    type MapScene,
    type SceneLabels,
    type SceneSelection,
    type SceneState,
} from './scene.ts';

import { SPACE_KEY, space_legend } from './space-legend.ts';

const props = defineProps<{
    selection: MapAddress;
    expect_grid: boolean;
    navigation: ReturnType<typeof map_navigation>;
    record: MapRecord | null;
    source?: string;
    select: (id: string) => void;
    inspect: (id: string, event: MouseEvent) => void;
    feature: (id: string) => void;
    failed: (error: unknown) => void;
    recap: () => void;
}>();
const link = inject(SPACE_LINK, space_link, true);
const { timeline, cell, scene: chosen } = props.navigation;
const restricted = computed(() => props.selection.known_at !== null || !!(timeline.value?.known_only && timeline.value.cutoff !== null));
const { page, plot, message, retry } = scene_read(
    props.selection.project,
    link.grid,
    () => props.expect_grid,
    () => timeline.value?.cutoff ?? null,
    () => restricted.value,
    props.failed
);
const places = computed(() => new Map(plot.value?.places.map((place) => [place.id, place])));
const flat = ref(false);
const selection = computed<SceneSelection | undefined>(() => {
    const point = timeline.value;
    const feature = point ? point.feature : (chosen.value?.feature ?? cell.value?.id);
    if (!plot.value) return undefined;
    const source = props.source ?? point?.citation;
    const refs = source
        ? [source]
        : chosen.value
          ? []
          : (link.tree.value ?? (props.record && !point ? [props.record.id, ...props.record.evidence] : []));
    for (const id of refs) {
        for (const place of places.value.values()) {
            if (feature && place.id !== feature) continue;
            const mark = place.marks.find((item) => item.sources.some((source) => source.ref === id));
            if (mark) return { feature: place.id, entry: mark.entry };
        }
    }
    const place = feature && places.value.get(feature);
    if (!place) return undefined;
    const mark = place.marks.find(
        (item) => item.entry === chosen.value?.entry || (point?.cutoff != null && !chosen.value && item.at === point.cutoff)
    );
    return { feature: place.id, entry: mark?.entry };
});
const selected_mark = computed(() => {
    const active = selection.value;
    return active && places.value.get(active.feature)?.marks.find((item) => item.entry === active.entry);
});
function pick(next: SceneSelection, from_grid = false) {
    const place = places.value.get(next.feature);
    if (!page.value || !place || (next.entry && !place.marks.some((mark) => mark.entry === next.entry))) return;
    if (!timeline.value && !props.selection.ref && !link.grid.value) void props.recap();
    const keep = from_grid || !!link.grid.value?.history;
    props.navigation.pick_scene(next, page.value.days, keep);
    if (!from_grid && !timeline.value && !props.selection.ref && window.innerWidth >= 1000) void nextTick(() => reveal_row(false));
}
function reveal_row(focus = true) {
    const row = document.querySelector<HTMLElement>('.direction-grid .chosen [aria-current=true]');
    if (focus) row?.focus({ preventScroll: true });
    row?.scrollIntoView({ block: 'center' });
}

const evidence = ref<HTMLElement>();
function browse(offset: number, event?: KeyboardEvent) {
    const buttons = evidence.value?.querySelectorAll<HTMLButtonElement>('.feature > button');
    if (!buttons?.length) return;
    const from = Array.from(buttons).findIndex((button) =>
        event ? button === event.target : button.getAttribute('aria-pressed') === 'true'
    );
    buttons[Math.max(0, Math.min(buttons.length - 1, from + offset))].focus();
}
watchEffect(() => {
    link.scene.value = {
        selection: selection.value,
        sources: selected_mark.value?.sources.map((item) => item.ref) ?? [],
        pick,
        focus_tree: props.navigation.focus_tree,
    };
});
onBeforeUnmount(() => {
    link.scene.value = undefined;
});
const canvas = ref<HTMLCanvasElement>();
const labels = shallowRef<SceneLabels>([]);
const state = ref<SceneState>();
const legend = computed(() => plot.value && space_legend(plot.value));
const open_run = ref<string>();
watch(selection, (next) => {
    const path = plot.value?.paths.find(({ run }) => run === open_run.value);
    if (!path?.stops.some(({ mark }) => mark.feature === next?.feature && mark.entry === next.entry)) open_run.value = undefined;
});
function toggle_run(run: string) {
    open_run.value = open_run.value === run ? undefined : run;
    if (open_run.value) scene?.fit(null);
}
const compact = computed(() => places.value.size > NAMED_STACKS);
const names = computed(() =>
    labels.value.flatMap((box) => {
        const place = places.value.get(box.session);
        if (!place) return [];
        const top = place.marks.at(-1);
        const glyph = top ? SPACE_KEY[top.kind].glyph : place.gaps.length ? SPACE_KEY.unknown.glyph : '';
        return [{ ...box, name: compact.value ? String(place.slot) : glyph + ' ' + place.name }];
    })
);
let scene: MapScene | undefined;
let input: ReturnType<typeof scene_input> | undefined;

watch(canvas, (element, _, cleanup) => {
    labels.value = [];
    if (!element || !plot.value) return;
    state.value = undefined;
    const current = create_scene(element, {
        labels: (next) => (labels.value = next),
        state: (next) => {
            if (next !== 'ready') input?.cancel();
            state.value = next;
        },
    });
    input = scene_input(element, current, pick);
    scene = current;
    update_scene(current, plot.value, selection.value, open_run.value);
    cleanup(() => {
        input?.dispose();
        input = undefined;
        dispose_scene(current);
        scene = undefined;
    });
});
watch([plot, flat], () => input?.cancel());
watch([plot, selection, open_run], ([next, selected, run]) => {
    if (scene && next) update_scene(scene, next, selected, run);
});

function day(seconds: number) {
    return new Date(seconds * 1000).toLocaleDateString();
}
</script>

<template>
    <section ref="evidence" class="evidence" aria-label="3D evidence">
        <p v-if="restricted" role="status">3D is off for historical observations. Use the dated evidence in the map.</p>
        <p v-else-if="message" role="status">
            {{ message }} <button @click="retry">{{ link.grid.value ? 'Refresh direction' : 'Retry' }}</button>
        </p>
        <p v-else-if="!plot || !legend" role="status">Checking 3D evidence…</p>
        <p v-else-if="!plot.places.length">No features to show.</p>
        <template v-else>
            <div class="controls">
                <button @click="browse(0)">Jump to features ↓</button>
                <button v-if="state === 'unavailable'" @click="state = undefined">Retry 3D</button>
                <button v-else @click="flat = !flat">{{ flat ? 'Show 3D' : 'List only' }}</button>
                <button v-if="selection && !timeline" @click="feature(selection.feature)">Open timeline</button>
            </div>
            <p v-if="timeline?.cutoff != null">Loaded history through {{ new Date(plot.cutoff * 1000).toLocaleString() }}</p>
            <div v-if="state !== 'unavailable' && !flat" class="controls">
                <button type="button" aria-label="Turn left" @click="scene?.turn(-1)">←</button>
                <button type="button" aria-label="Turn right" @click="scene?.turn(1)">→</button>
                <button aria-label="Zoom in" @click="scene?.zoom(-2)">+</button>
                <button aria-label="Zoom out" @click="scene?.zoom(2)">−</button>
                <button type="button" @click="scene?.fit(null)">FIT</button>
                <button type="button" @click="scene?.reset()">RESET</button>
            </div>
            <div v-if="state !== 'unavailable'" v-show="!flat" class="stage" aria-hidden="true">
                <canvas :key="plot.project" ref="canvas" />
                <svg class="leaders" width="100%" height="100%">
                    <line
                        v-for="box in names"
                        :key="box.session"
                        :x1="box.x"
                        :y1="box.y"
                        :x2="box.left + box.width / 2"
                        :y2="box.top + 11"
                    />
                </svg>
                <span
                    v-for="box in names"
                    :key="box.session"
                    :class="{ selected: selection?.feature === box.session }"
                    :style="{ left: box.left + 'px', top: box.top + 'px', width: box.width + 'px' }"
                    >{{ box.name }}</span
                >
            </div>
            <div v-if="selection" class="selected-place" role="status">
                <b>{{ places.get(selection.feature)?.name }}</b>
                <template v-if="selected_mark"> · {{ selected_mark.title }} · {{ selected_mark.state }}</template>
                <button v-if="cell && !timeline && !props.selection.ref" @click="reveal_row()">Show grid row</button>
            </div>
            <p v-if="!state && !flat" role="status">Starting 3D…</p>
            <p v-if="state === 'lost'" role="status">3D paused. Use the list while the view recovers.</p>
            <p v-if="state === 'unavailable'" role="status">3D unavailable. Evidence is listed below.</p>
            <p v-if="compact && !flat && state === 'ready'">Numbers match the features below. Turn or reset for obscured stacks.</p>
            <p>{{ legend.note }} Counts cover loaded history only.</p>
            <p v-if="legend.unknown">{{ legend.unknown.glyph }} {{ legend.unknown.label }}</p>
            <div v-if="legend.rows.some((row) => row.entries.length)" class="key">
                <span v-for="(count, kind) in legend.counts" :key="kind">
                    <b :style="{ borderColor: INK[kind] }">{{ SPACE_KEY[kind].glyph }}</b> {{ SPACE_KEY[kind].label }} {{ count }}
                </span>
            </div>
            <p v-if="legend.paths.length && state === 'ready' && !flat">
                Open a shared run or pick a stop to show its line. The line connects listed stops and may pass other stacks.
            </p>
            <details v-for="path in legend.paths" :key="path.run" :open="open_run === path.run">
                <summary @click.prevent="toggle_run(path.run)">
                    <b class="route">{{ path.glyph }}</b> {{ path.label }} · {{ path.run }} · {{ path.features.join(', ') }}
                </summary>
                <ol>
                    <li v-for="stop in path.stops" :key="stop.feature + stop.entry">
                        <button
                            type="button"
                            :aria-current="selection?.feature === stop.feature && selection.entry === stop.entry"
                            @click="pick({ feature: stop.feature, entry: stop.entry })"
                        >
                            {{ day(stop.at) }} · {{ places.get(stop.feature)?.name }} · {{ stop.title }} · {{ stop.state }}
                        </button>
                    </li>
                </ol>
            </details>
            <p>↑ ↓ move between features. Enter selects.</p>
            <div v-for="row in legend.rows" :key="row.id" class="feature">
                <button
                    type="button"
                    @keydown.up.prevent="browse(-1, $event)"
                    @keydown.down.prevent="browse(1, $event)"
                    @keydown.home.prevent="browse(-Infinity, $event)"
                    @keydown.end.prevent="browse(Infinity, $event)"
                    :aria-pressed="selection?.feature === row.id"
                    @click="pick({ feature: row.id })"
                >
                    <template v-if="compact">{{ places.get(row.id)?.slot }} · </template>{{ row.name }}
                </button>
                <div v-if="selection?.feature === row.id" class="controls">
                    <button v-if="cell && !timeline && !props.selection.ref" @click="reveal_row()">Go to grid</button>
                    <button v-if="!flat && state === 'ready'" @click="canvas?.scrollIntoView({ block: 'center' })">Show stack</button>
                </div>
                <span v-if="row.entries.length">{{ row.entries.length }} plotted · {{ row.undated_label }}</span>
                <span v-else-if="row.undated">{{ row.undated_label }}</span>
                <span v-if="row.unknown">{{ row.unknown.glyph }} {{ row.unknown.gaps.join(' · ') }}</span>
                <details v-if="row.entries.length" :open="selection?.feature === row.id && !!selection.entry">
                    <summary>Latest · {{ day(row.entries.at(-1)!.at) }} · {{ row.entries.at(-1)!.caption }}</summary>
                    <button
                        v-for="entry in row.entries"
                        :key="entry.entry"
                        type="button"
                        :aria-pressed="selection?.feature === row.id && selection.entry === entry.entry"
                        @click="pick({ feature: row.id, entry: entry.entry })"
                    >
                        {{ entry.glyph }} {{ entry.caption }} · {{ day(entry.at) }} · {{ entry.title }}
                    </button>
                    <div v-if="selection?.feature === row.id && selected_mark" class="sources">
                        <b>{{ selected_mark.title }}</b>
                        <template v-for="item in selected_mark.sources" :key="item.ref">
                            <button v-if="MAP_SOURCE_ID_RE.test(item.ref)" @click="inspect(item.ref, $event)">
                                Inspect {{ timeline?.cutoff != null ? 'current ' : '' }}{{ item.kind }} · {{ item.title }}
                            </button>
                            <button v-else-if="MAP_RECORD_ID_RE.test(item.ref)" @click="select(item.ref)">
                                Open {{ timeline?.cutoff != null ? 'current ' : '' }}{{ item.kind }} · {{ item.title }}
                            </button>
                            <p v-else>{{ item.kind }} · {{ item.title }}</p>
                        </template>
                    </div>
                </details>
            </div>
        </template>
    </section>
</template>

<style scoped>
.evidence {
    padding: 12px;
    font-size: 14px;
    overflow-wrap: anywhere;
}
.controls,
.key {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 10px;
}
.stage {
    position: relative;
    height: clamp(240px, 38dvh, 480px);
    margin-block: 10px;
    background: var(--rack-base);
    overflow: hidden;
}
canvas {
    touch-action: pan-y;
    cursor: grab;
    width: 100%;
    height: 100%;
    display: block;
}
canvas:active {
    cursor: grabbing;
}
.leaders {
    position: absolute;
    inset: 0;
    pointer-events: none;
    stroke: var(--rack-muted);
}
.stage span {
    position: absolute;
    box-sizing: border-box;
    padding-inline: 4px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    pointer-events: none;
    color: var(--rack-text);
    background: var(--rack-surface);
    border: 1px solid var(--line);
    border-radius: 4px;
    font:
        600 13px/20px system-ui,
        sans-serif;
    text-align: center;
}
.selected-place {
    border-inline-start: 3px solid var(--fui-accent);
    padding: 8px;
    background: var(--lit);
}
.selected-place button {
    display: block;
    margin-top: 6px;
}
.evidence :is(button, summary) {
    box-sizing: border-box;
    min-height: 44px;
    min-width: 44px;
    align-content: center;
}
.feature:focus-within,
.feature:has(> button[aria-pressed='true']) {
    background: var(--lit);
}
@media (min-width: 1000px) and (min-height: 720px) {
    .stage {
        position: sticky;
        top: 0;
        z-index: 1;
        height: 29dvh;
        border-bottom: 1px solid var(--line);
    }
    .evidence:has(.stage) :is(button, summary) {
        scroll-margin-top: 31dvh;
    }
}
.controls + .controls {
    margin-top: 6px;
}
.stage .selected,
.feature button[aria-pressed='true'],
details button[aria-current='true'] {
    border-color: var(--fui-accent);
    color: var(--fui-accent);
}
.route {
    color: var(--fui-accent);
}
.key b {
    border-bottom: 3px solid;
}
.feature {
    display: grid;
    justify-items: start;
    gap: 4px;
    padding-block: 10px;
    border-bottom: 1px solid var(--line);
}
.feature button,
details button {
    white-space: normal;
    overflow-wrap: anywhere;
    text-align: left;
    display: block;
    margin-block: 4px;
}
details {
    min-width: 0;
}
summary {
    cursor: pointer;
    padding-block: 6px;
}
</style>
