<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue';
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
import type { SpacePlot } from './space-layout.ts';
import { SPACE_KEY, space_legend } from './space-legend.ts';

const { plot, selection = undefined } = defineProps<{ plot: SpacePlot; selection?: SceneSelection }>();
const emit = defineEmits<{ select: [selection: SceneSelection] }>();
const canvas = ref<HTMLCanvasElement>();
const labels = shallowRef<SceneLabels>([]);
const state = ref<SceneState>();
const legend = computed(() => space_legend(plot));
const places = computed(() => new Map(plot.places.map((place) => [place.id, place])));
const names = computed(() =>
    labels.value.flatMap((box) => {
        const place = places.value.get(box.session);
        if (!place) return [];
        const top = place.marks.at(-1);
        const glyph = top ? SPACE_KEY[top.kind].glyph : place.gaps.length ? SPACE_KEY.unknown.glyph : '';
        return [{ ...box, glyph, name: place.name }];
    })
);
let scene: MapScene | undefined;

watch(canvas, (element, _, cleanup) => {
    labels.value = [];
    if (!element) return;
    state.value = undefined;
    const current = create_scene(element, {
        labels: (next) => (labels.value = next),
        state: (next) => (state.value = next),
    });
    scene = current;
    update_scene(current, plot, selection);
    cleanup(() => {
        dispose_scene(current);
        scene = undefined;
    });
});
watch([() => plot, () => selection], () => {
    if (scene) update_scene(scene, plot, selection);
});

function focus_feature(feature: string) {
    emit('select', { feature });
    scene?.fit(feature);
}

function day(seconds: number) {
    return new Date(seconds * 1000).toLocaleDateString();
}
</script>

<template>
    <section class="evidence" aria-label="3D evidence">
        <p v-if="!plot.places.length">No features to show.</p>
        <template v-else>
            <div v-if="state !== 'unavailable'" class="controls">
                <button type="button" aria-label="Turn left" @click="scene?.turn(-1)">←</button>
                <button type="button" aria-label="Turn right" @click="scene?.turn(1)">→</button>
                <button type="button" @click="scene?.fit(null)">FIT</button>
                <button type="button" @click="scene?.reset()">RESET</button>
            </div>
            <div v-if="state !== 'unavailable'" class="stage" aria-hidden="true">
                <canvas :key="plot.project" ref="canvas" />
                <span
                    v-for="box in names"
                    :key="box.session"
                    :class="{ selected: selection?.feature === box.session }"
                    :style="{ left: box.left + 'px', top: box.top + 'px', width: box.width + 'px' }"
                    >{{ box.glyph }} {{ box.name }}</span
                >
            </div>
            <p v-if="state === 'lost'" role="status">3D paused. Use the list while the view recovers.</p>
            <p v-if="state === 'unavailable'" role="status">3D unavailable. Evidence is listed below.</p>
            <p>{{ legend.note }} Counts cover loaded history only.</p>
            <p v-if="legend.unknown">{{ legend.unknown.glyph }} {{ legend.unknown.label }}</p>
            <div class="key">
                <span v-for="(count, kind) in legend.counts" :key="kind">
                    <b :style="{ borderColor: INK[kind] }">{{ SPACE_KEY[kind].glyph }}</b> {{ SPACE_KEY[kind].label }} {{ count }}
                </span>
            </div>
            <details v-for="path in legend.paths" :key="path.run">
                <summary>
                    <b class="route">{{ path.glyph }}</b> {{ path.label }} · {{ path.run }}
                </summary>
                <ol>
                    <li v-for="(stop, i) in path.stops" :key="i">{{ day(stop.at) }} · {{ places.get(stop.feature)?.name }}</li>
                </ol>
            </details>
            <div v-for="(row, i) in legend.rows" :key="row.id" class="feature">
                <button type="button" :aria-pressed="selection?.feature === row.id" @click="focus_feature(row.id)">
                    {{ row.name }}
                </button>
                <span>{{ row.entries.length }} plotted · {{ plot.places[i].undated }} with no known date</span>
                <span v-if="row.unknown">{{ row.unknown.glyph }} {{ row.unknown.gaps.join(' · ') }}</span>
                <details v-if="row.entries.length">
                    <summary>Latest · {{ day(row.entries.at(-1)!.at) }} · {{ row.entries.at(-1)!.label }}</summary>
                    <button
                        v-for="entry in row.entries"
                        :key="entry.entry"
                        type="button"
                        :aria-pressed="selection?.feature === row.id && selection.entry === entry.entry"
                        @click="emit('select', { feature: row.id, entry: entry.entry })"
                    >
                        {{ entry.glyph }} {{ entry.label }} · {{ day(entry.at) }} · {{ entry.title }}
                    </button>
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
    width: 100%;
    height: 100%;
    display: block;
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
.stage .selected,
.feature button[aria-pressed='true'] {
    border-color: var(--fui-accent);
    color: var(--fui-accent);
}
.route {
    color: #cf8728;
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
.feature button {
    white-space: normal;
    overflow-wrap: anywhere;
    text-align: left;
}
details {
    min-width: 0;
}
details button {
    display: block;
    margin-block: 4px;
}
summary {
    cursor: pointer;
    padding-block: 6px;
}
</style>
