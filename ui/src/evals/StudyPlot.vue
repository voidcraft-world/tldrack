<script setup lang="ts">
import { computed, ref } from 'vue';
import { STUDY_MISS_LIMIT as limit } from '@tldrack/schemas/study-results.ts';

import ChartTip from './ChartTip.vue';
import { arrow_step, line_path } from './chart-geometry.ts';
import { fmt_count } from './evals-model.ts';
import { study_geometry, PLOT_BOTTOM as bottom, PLOT_TOP as top } from './study-geometry.ts';
import { paint_order, type Plot } from './study-model.ts';
import { use_width } from './use-width.ts';

const props = defineProps<{ plot: Plot; focus: string }>();
const box = ref<HTMLElement | null>(null);
const width = use_width(box, 760);
const g = computed(() => study_geometry(props.plot, width.value));
const painted = computed(() => paint_order(props.plot.marks));
const at = ref<number | null>(null);
const tip = computed(() => (at.value === null ? null : props.plot.marks[at.value]));
const selected = computed(() => tip.value?.name ?? props.focus);

function on_key(event: KeyboardEvent) {
    const next = arrow_step(event.key, at.value, props.plot.marks.length - 1);
    if (next === undefined) return;
    event.preventDefault();
    at.value = next;
}
</script>

<template>
    <p v-if="!plot.marks.length" class="ev-empty">{{ plot.title }} unavailable.</p>
    <div v-else ref="box" class="ev-plotbox">
        <svg
            class="ev-plot"
            :width="width"
            :height="plot.sides ? 306 : 324"
            tabindex="0"
            :aria-label="`${plot.title}. Use the left and right arrow keys for individual scores.`"
            @keydown="on_key"
            @blur="at = null"
            @pointerleave="at = null"
        >
            <text class="ev-plot__title" y="14">{{ plot.title }}</text>
            <g v-for="t in g.yticks" :key="t">
                <line class="ev-grid" :x1="g.left" :x2="g.right" :y1="g.y(t)" :y2="g.y(t)" />
                <text :x="g.left - (plot.sides ? 36 : 12)" :y="g.y(t)" dy=".35em" text-anchor="end">{{ t }}</text>
            </g>
            <g v-for="t in g.xticks" :key="t">
                <line class="ev-grid" :x1="g.x(t)" :x2="g.x(t)" :y1="top" :y2="bottom" />
                <text :x="g.x(t)" :y="bottom + 24" text-anchor="middle">{{ plot.sides?.[t] ?? fmt_count(t) }}</text>
            </g>
            <text v-if="plot.caption" class="ev-plot__title" :x="g.right" :y="bottom + 50" text-anchor="end">{{ plot.caption }}</text>
            <g v-if="plot.limit === 'x'">
                <line :x1="g.x(limit)" :x2="g.x(limit)" :y1="top - 6" :y2="bottom" stroke="var(--ev-ink)" stroke-dasharray="5 4" />
                <text class="ev-plot__mark" :x="g.x(limit)" :y="top - 10" text-anchor="middle">Limit {{ limit }}</text>
            </g>
            <g v-if="plot.limit === 'y'">
                <line :x1="g.left" :x2="g.right" :y1="g.y(limit)" :y2="g.y(limit)" stroke="var(--ev-ink)" stroke-dasharray="5 4" />
                <text class="ev-plot__mark" :x="g.right" y="14" text-anchor="end">Limit {{ limit }}</text>
            </g>
            <path
                v-for="(line, i) in plot.lines"
                :key="i"
                class="ev-line"
                :class="{ 'ev-line--focus': line.some((m) => selected === m.name) }"
                :stroke="line[1].color"
                :d="line_path(line.map((m) => [g.px(m), g.y(m.y)]))"
            />
            <g v-for="{ m, i } in painted" :key="i" :transform="`translate(${g.px(m)} 0)`" @pointerenter="at = i">
                <g v-if="m.interval && m.interval.lo !== null && m.interval.hi !== null" :stroke="m.color" stroke-width="2">
                    <line :y1="g.y(m.interval.lo)" :y2="g.y(m.interval.hi)" />
                    <path v-for="(y, end) in [m.interval.lo, m.interval.hi]" :key="end" :d="`M-6,${g.y(y)}h12`" />
                </g>
                <circle :cy="g.y(m.y)" r="5.5" class="ev-dot" :fill="m.color" />
            </g>
            <g
                v-for="m in plot.marks.filter((m) => selected === m.name)"
                :key="m.x"
                pointer-events="none"
                :transform="`translate(${g.px(m)} ${g.y(m.y)})`"
            >
                <circle r="8" stroke="var(--ev-ink)" stroke-width="2" :fill="plot.limit === 'x' ? 'none' : 'var(--ev-surface)'" />
                <circle v-if="plot.limit !== 'x'" r="5" :fill="m.color" />
            </g>
        </svg>
        <ChartTip v-if="tip" :head="tip.name" :x="g.px(tip)" :y="Math.min(170, g.y(tip.y))" :box_width="width">
            <div v-for="line in tip.tip" :key="line">{{ line }}</div>
        </ChartTip>
    </div>
</template>
