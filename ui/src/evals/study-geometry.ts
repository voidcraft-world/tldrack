import { STUDY_MISS_LIMIT } from '@tldrack/schemas/study-results.ts';

import { linear_scale, nice_ticks, nice_top } from './chart-geometry.ts';
import type { Mark, Plot } from './study-model.ts';

export const PLOT_BOTTOM = 266;
export const PLOT_TOP = 48;

export function study_geometry(plot: Plot, width: number) {
    const { sides, limit, marks } = plot;
    const xmax = sides ? 1 : nice_top(Math.max(limit === 'x' ? STUDY_MISS_LIMIT * 1.5 : 1, ...marks.map((m) => m.x)));
    const ymax = sides ? 1 : limit === 'y' ? Math.min(100, nice_top(Math.max(STUDY_MISS_LIMIT * 1.5, ...marks.map((m) => m.y)))) : 100;
    const ymin = sides ? Math.floor(Math.min(0.9, ...marks.map((m) => m.interval?.lo ?? m.y)) * 10) / 10 : 0;
    const x = linear_scale([0, xmax], sides ? [78, width - 68] : [42, width - 24]);
    // Spread the whiskers within each category, without changing any score.
    const step = Math.min(18, 44 / Math.max(1, plot.lines.length - 1));
    const px = (m: Mark) => x(m.x) + (m.slot !== undefined ? (m.slot - (plot.lines.length - 1) / 2) * step : 0);
    const y = linear_scale([ymin, ymax], [PLOT_BOTTOM, PLOT_TOP]);
    return {
        x,
        y,
        px,
        left: x(0),
        right: x(xmax),
        xticks: sides ? [0, 1] : nice_ticks(0, xmax, width < 430 ? 4 : 7).filter(Number.isInteger),
        yticks: nice_ticks(ymin, ymax, 6),
    };
}
