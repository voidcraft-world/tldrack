import { computed, useTemplateRef } from 'vue';
import { clamp, linear_scale } from './chart-geometry.ts';
import { use_width } from './use-width.ts';

const LAYOUTS = {
    evals: { top: 34, right: 18, bottom: 54, left: 50, fallback: 460, min: 280, max: 460 },
    training: { top: 12, right: 14, bottom: 40, left: 60, fallback: 360, min: 240, max: 420 },
};

/** Keep the two probability axes on the same scale as the plot resizes. */
export function use_unit_plot(page: keyof typeof LAYOUTS) {
    const margin = LAYOUTS[page];
    const box = useTemplateRef<HTMLElement>('box');
    const box_width = use_width(box, margin.fallback);
    const size = computed(() => clamp(box_width.value, margin.min, margin.max));
    const inner = computed(() => size.value - margin.left - margin.right);
    const height = computed(() => margin.top + inner.value + margin.bottom);
    const x = computed(() => linear_scale([0, 1], [margin.left, margin.left + inner.value]));
    const y = computed(() => linear_scale([0, 1], [margin.top + inner.value, margin.top]));
    return { box_width, size, inner, height, x, y, margin };
}
