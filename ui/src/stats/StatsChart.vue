<script setup lang="ts">
import { computed, ref } from 'vue';

import { arrow_step, clamp, line_path, linear_scale, nearest_index, nice_ticks, nice_top, type Point } from '../evals/chart-geometry.ts';
import { use_width } from '../evals/use-width.ts';
import { labelled, runs_of, type ChartData } from './stats-model.ts';

/**
 * One chart of the STATS page: stacked bars a day, or a line per part over time. Both have the same legend, readout
 * (pointer or arrow keys) and table, so no value is reachable by colour or by hovering alone.
 */
const props = defineProps<{
    title: string;
    kind: 'bars' | 'lines';
    data: ChartData;
    format: (value: number) => string;
    /** Seconds from one stop to the next, for a line: a longer gap is a break. */
    step?: number;
    /** Said in place of a chart with nothing in it. */
    empty: string;
}>();

const MARGIN = { top: 10, right: 12, bottom: 26, left: 56 };
const HEIGHT = 210;
const BAR_MAX = 24;
/** The surface shown between two stacked fills. */
const GAP = 2;
const CORNER = 4;
/** A stop's label and the room around it. */
const LABEL_WIDTH = computed(() => (props.kind === 'bars' ? 64 : 124));

const box = ref<HTMLElement | null>(null);
const width = use_width(box, 640);
const right = computed(() => Math.max(MARGIN.left + 40, width.value - MARGIN.right));
const bottom = HEIGHT - MARGIN.bottom;

const stops = computed(() => props.data.stops);
const series = computed(() => props.data.series);
const total_at = (i: number): number => series.value.reduce((total, entry) => total + (entry.values[i] ?? 0), 0);
const highest = computed(() =>
    props.kind === 'bars'
        ? Math.max(0, ...stops.value.map((_, i) => total_at(i)))
        : Math.max(0, ...series.value.flatMap((entry) => entry.values.map((value) => value ?? 0)))
);
const is_empty = computed(() => series.value.length === 0 || stops.value.length === 0);

const top = computed(() => nice_top(highest.value, 4));
const y = computed(() => linear_scale([0, top.value], [bottom, MARGIN.top]));
const y_ticks = computed(() => nice_ticks(0, top.value, 4));

const band = computed(() => (right.value - MARGIN.left) / Math.max(1, stops.value.length));
const line_x = computed(() => {
    const [first, last] = [stops.value[0]?.at ?? 0, stops.value.at(-1)?.at ?? 0];
    // One stop has no span: it stands at the right end, where "now" is.
    return first === last ? () => right.value - 6 : linear_scale([first, last], [MARGIN.left + 6, right.value - 6]);
});
const xs = computed(() =>
    stops.value.map((stop, i) => (props.kind === 'bars' ? MARGIN.left + band.value * (i + 0.5) : line_x.value(stop.at)))
);
const x_labels = computed(() =>
    labelled(xs.value, LABEL_WIDTH.value).map((i) => {
        const half = LABEL_WIDTH.value / 2;
        const anchor = xs.value[i] + half > width.value ? 'end' : xs.value[i] - half < 0 ? 'start' : 'middle';
        return {
            i,
            x: anchor === 'end' ? Math.min(width.value, xs.value[i] + BAR_MAX / 2) : xs.value[i],
            anchor,
            label: stops.value[i].label,
        };
    })
);

/** A segment; only the stack's own end is rounded. */
function segment(left: number, up: number, wide: number, tall: number, rounded: boolean): string {
    const r = rounded ? Math.min(CORNER, wide / 2, tall) : 0;
    return `M${left},${up + tall}V${up + r}Q${left},${up} ${left + r},${up}H${left + wide - r}Q${left + wide},${up} ${left + wide},${up + r}V${up + tall}Z`;
}
const bars = computed(() => {
    const wide = Math.max(2, Math.min(BAR_MAX, band.value - GAP));
    return stops.value.flatMap((_, i) => {
        const filled = series.value.filter((entry) => (entry.values[i] ?? 0) > 0);
        let base = 0;
        return filled.map((entry, place) => {
            const from = y.value(base);
            base += entry.values[i] ?? 0;
            const is_end = place === filled.length - 1;
            const up = y.value(base) + (is_end ? 0 : GAP);
            // A value too small for its own pixel still shows one.
            return {
                key: `${entry.key} ${i}`,
                color: entry.color,
                d: segment(xs.value[i] - wide / 2, Math.min(up, from - 1), wide, Math.max(1, from - up), is_end),
            };
        });
    });
});

const lines = computed(() =>
    series.value.map((entry) => {
        const runs = runs_of(stops.value, entry.values, props.step ?? Infinity);
        const place = (i: number): Point => [xs.value[i], y.value(entry.values[i] ?? 0)];
        return {
            key: entry.key,
            color: entry.color,
            d: runs
                .filter((run) => run.length > 1)
                .map((run) => line_path(run.map(place)))
                .join(''),
            // A run of one has no line to draw.
            dots: runs.filter((run) => run.length === 1).map(([i]) => place(i)),
        };
    })
);

const at = ref<number | null>(null);
const readout = computed(() => {
    const i = at.value;
    if (i === null || i >= stops.value.length) return null;
    const rows = series.value.filter((entry) => entry.values[i] !== null && (props.kind === 'lines' || entry.values[i] !== 0));
    const x = xs.value[i];
    return {
        i,
        x,
        label: stops.value[i].label,
        rows,
        side: x > width.value / 2 ? { right: `${width.value - x + 14}px` } : { left: `${x + 14}px` },
    };
});
function on_move(event: PointerEvent): void {
    const left = (event.currentTarget as SVGElement).getBoundingClientRect().left;
    const nearest = nearest_index(xs.value, clamp(event.clientX - left, 0, width.value));
    at.value = nearest < 0 ? null : nearest;
}
function on_key(event: KeyboardEvent): void {
    const next = arrow_step(event.key, at.value, stops.value.length - 1);
    if (next !== undefined) {
        event.preventDefault();
        at.value = next;
    }
}
const cell = (value: number | null): string => (value === null ? '–' : props.format(value));
</script>

<template>
    <section class="st-chart" :aria-label="title">
        <header class="st-chart__head">
            <h2>{{ title }}</h2>
            <slot name="controls" />
        </header>
        <p v-if="is_empty" class="st-empty">{{ empty }}</p>
        <template v-else>
            <ul v-if="series.length > 1" class="st-legend">
                <li v-for="entry in series" :key="entry.key">
                    <i :class="`st-key st-key--${kind}`" :style="{ background: entry.color }"></i>{{ entry.label }}
                </li>
            </ul>
            <div ref="box" class="st-plotbox">
                <svg
                    class="st-plot"
                    :width="width"
                    :height="HEIGHT"
                    tabindex="0"
                    role="img"
                    :aria-label="`${title}. Left and right arrows read each point; the table below has them all.`"
                    @pointermove="on_move"
                    @pointerleave="at = null"
                    @keydown="on_key"
                    @blur="at = null"
                >
                    <g v-for="tick in y_ticks" :key="tick">
                        <line class="st-grid" :x1="MARGIN.left" :x2="right" :y1="y(tick)" :y2="y(tick)" />
                        <text :x="MARGIN.left - 8" :y="y(tick)" dy="0.35em" text-anchor="end">{{ format(tick) }}</text>
                    </g>
                    <text v-for="tick in x_labels" :key="tick.i" :x="tick.x" :y="bottom + 18" :text-anchor="tick.anchor">
                        {{ tick.label }}
                    </text>
                    <line v-if="readout" class="st-cross" :x1="readout.x" :x2="readout.x" :y1="MARGIN.top" :y2="bottom" />
                    <template v-if="kind === 'bars'">
                        <path v-for="bar in bars" :key="bar.key" class="st-bar" :d="bar.d" :fill="bar.color" />
                    </template>
                    <template v-else>
                        <g v-for="line in lines" :key="line.key">
                            <path class="st-line" :d="line.d" :stroke="line.color" />
                            <circle
                                v-for="dot in line.dots"
                                :key="dot[0]"
                                class="st-dot"
                                :cx="dot[0]"
                                :cy="dot[1]"
                                r="4"
                                :fill="line.color"
                            />
                        </g>
                        <template v-if="readout">
                            <circle
                                v-for="entry in readout.rows"
                                :key="entry.key"
                                class="st-dot"
                                :cx="readout.x"
                                :cy="y(entry.values[readout.i] ?? 0)"
                                r="4"
                                :fill="entry.color"
                            />
                        </template>
                    </template>
                    <line class="st-axis" :x1="MARGIN.left" :x2="right" :y1="bottom" :y2="bottom" />
                </svg>
                <div v-if="readout" class="st-tip" :style="readout.side" role="status">
                    <b>{{ readout.label }}</b>
                    <p v-if="readout.rows.length === 0">Nothing recorded</p>
                    <p v-for="entry in readout.rows" :key="entry.key">
                        <i :class="`st-key st-key--${kind}`" :style="{ background: entry.color }"></i>{{ entry.label }}
                        <span>{{ cell(entry.values[readout.i]) }}</span>
                    </p>
                    <p v-if="readout.rows.length > 1" class="st-tip__total">
                        Total <span>{{ format(total_at(readout.i)) }}</span>
                    </p>
                </div>
            </div>
            <details class="st-details">
                <summary>Table</summary>
                <div class="st-scroll" tabindex="0" role="region" :aria-label="`${title}, as a table`">
                    <table class="st-table">
                        <thead>
                            <tr>
                                <th scope="col">{{ kind === 'bars' ? 'Day' : 'From' }}</th>
                                <th v-for="entry in series" :key="entry.key" scope="col" class="st-num">{{ entry.label }}</th>
                            </tr>
                        </thead>
                        <tbody>
                            <tr v-for="(stop, i) in stops" :key="stop.at">
                                <th scope="row">{{ stop.label }}</th>
                                <td v-for="entry in series" :key="entry.key" class="st-num">{{ cell(entry.values[i]) }}</td>
                            </tr>
                        </tbody>
                    </table>
                </div>
            </details>
        </template>
    </section>
</template>
