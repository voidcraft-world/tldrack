import {
    studyResultsSchema,
    study_blocks,
    type StudyAuc,
    type StudyBlock,
    type StudyGap,
    type StudyLearningPoint,
    type StudyResults,
    type StudyScored,
    type StudyShare,
    type StudyStanding,
} from '@tldrack/schemas/study-results.ts';

import { fmt_count, fmt_fixed, fmt_ms, series_color, type LegendColumn } from './evals-model.ts';
import { STUDY_FIGURES, figure_blocks, type StudyFigure } from './study-figures.ts';

const titles: Record<StudyFigure, string> = {
    'missed-work': 'Missed work against checked turns',
    gap: 'Invented against real',
    'learning-curve': 'Learning curve',
    questions: 'What each question adds',
    resources: 'Quality against latency and memory',
};

export function parse_study(raw: unknown) {
    const parsed = studyResultsSchema.safeParse(raw);
    if (!parsed.success) return { issues: parsed.error.issues.slice(0, 8).map((issue) => issue.path.join('.') || '(file)') };
    const study = parsed.data;
    const panels = (Object.keys(STUDY_FIGURES) as StudyFigure[]).flatMap((figure) => {
        const blocks = figure_blocks(study.blocks, figure);
        return blocks.length ? [{ figure, title: titles[figure], blocks }] : [];
    });
    return { study, panels };
}

export function block_label(block: StudyBlock): string {
    if (block.block === 'gap') return 'Public invented and operator-graded turns';
    const { kind, name, turns } = block.dataset;
    const scope = { models: 'Models', ensembles: 'Ranked systems', routing: 'Routes' };
    const prefix = block.block === 'models' || block.block === 'ensembles' || block.block === 'routing' ? scope[block.block] + ' · ' : '';
    return `${prefix}${kind === 'invented' ? 'Invented' : 'Operator-graded'} · ${name} · ${fmt_count(turns)} turns`;
}

export const standings: Record<StudyStanding, { label: string; color: string }> = {
    proven: { label: 'Proven', color: series_color(3) },
    inside: { label: 'Inside · not proven', color: series_color(1) },
    misses_only: { label: 'Incomplete · not proven', color: 'var(--ev-warn-line)' },
    over: { label: 'Over limit', color: 'var(--ev-critical)' },
};

type Cell = [value: string, detail?: string];
export interface StudyRow {
    name: string;
    color: string;
    cells: Cell[];
}

function interval(e: StudyAuc | StudyShare, digits: number) {
    return e.lo === null || e.hi === null ? 'No interval' : `${fmt_fixed(e.lo, digits)}–${fmt_fixed(e.hi, digits)}`;
}

function share(s: StudyShare): Cell {
    return s.value === null ? ['—'] : [`${fmt_fixed(s.value, 2)}% · ${s.count}/${s.n}`, interval(s, 2)];
}

type Score = Pick<StudyScored, 'misses' | 'checked' | 'standing'> & Partial<Pick<StudyScored, 'needs_misses' | 'ungraded'>>;

function scores(s: Score): Cell[] {
    return [
        share(s.misses),
        share(s.checked),
        [
            standings[s.standing].label,
            s.ungraded
                ? `${s.ungraded} ungraded`
                : s.needs_misses?.n
                  ? `Needs you · ${s.needs_misses.count}/${s.needs_misses.n}`
                  : s.needs_misses
                    ? 'Needs you unknown'
                    : undefined,
        ],
    ];
}

export function legend_columns(heads: string[], rows: StudyRow[]): LegendColumn[] {
    return heads.map((head, i) => ({
        head,
        cells: Object.fromEntries(rows.map((r) => [r.name, r.cells[i][0]])),
        under: Object.fromEntries(rows.map((r) => [r.name, r.cells[i][1] ?? ''])),
    }));
}

export interface Mark {
    name: string;
    color: string;
    x: number;
    y: number;
    tip: string[];
    interval?: StudyAuc;
    slot?: number;
    inside?: boolean;
}

export interface Plot {
    title: string;
    caption: string;
    marks: Mark[];
    lines: Mark[][];
    limit?: 'x' | 'y';
    sides?: string[];
}

const color_at = (i: number) => series_color(i < 8 ? i + 1 : null);
const score_heads = ['Missed', 'Checked', 'Limit'];

function score_tip(s: Score) {
    return [`Missed ${share(s.misses)[0]}`, `Checked ${share(s.checked)[0]}`, standings[s.standing].label];
}

// SVG paints the last mark on top. Keep the original index for keyboard and pointer readouts.
export function paint_order(marks: Mark[]) {
    return marks.map((m, i) => ({ m, i })).sort((a, b) => Number(a.m.inside ?? false) - Number(b.m.inside ?? false));
}

function scatter(systems: (Score & { name: string })[]) {
    const marks: Mark[] = [];
    const rows = systems.map((s) => {
        const color = standings[s.standing].color;
        if (s.misses.value !== null && s.checked.value !== null) {
            const inside = s.standing === 'inside' || s.standing === 'proven';
            marks.push({ name: s.name, color, x: s.misses.value, y: s.checked.value, tip: score_tip(s), inside });
        }
        return { name: s.name, color, cells: scores(s) };
    });
    const plot: Plot = { title: 'Checked per 100 skippable turns', caption: 'Missed per 100 open turns', marks, lines: [], limit: 'x' };
    return { plots: [plot], heads: score_heads, rows };
}

function gap(systems: StudyGap[]) {
    const sides = ['Public · invented', 'Operator-graded'];
    const lines = systems.map((s, i) =>
        [s.invented, s.operator_graded].map(({ auc, turns }, x) => ({
            name: s.name,
            color: color_at(i),
            x,
            y: auc.value,
            interval: auc,
            slot: i,
            tip: [sides[x], `${turns} turns · AUC ${fmt_fixed(auc.value, 3)}`, interval(auc, 3)],
        }))
    );
    const plot: Plot = { title: 'Area under the ROC curve', caption: '', sides, marks: lines.flat(), lines };
    const rows = systems.map((s, i) => ({
        name: s.name,
        color: color_at(i),
        cells: [s.invented, s.operator_graded].map(({ turns, auc }): Cell => [
            `${fmt_fixed(auc.value, 3)} · ${fmt_count(turns)} turns`,
            interval(auc, 3),
        ]),
    }));
    return { plots: [plot], heads: ['Invented AUC', 'Operator-graded AUC'], rows };
}

// A released model is the shared origin of its own runs. Never connect two seeds
// at the same training size, or draw through a missing measurement.
function learning(systems: StudyLearningPoint[]) {
    const runs = new Map<string, StudyLearningPoint[]>();
    for (const point of systems) {
        if (!point.training_rows) continue;
        const key = JSON.stringify([point.from, point.arm, point.seed]);
        const run = runs.get(key);
        if (run) run.push(point);
        else runs.set(key, [point]);
    }
    const colors = new Map<string, string>();
    const groups = [...runs.values()].map((group, i) => {
        for (const s of group) colors.set(s.name, color_at(i));
        const origin = systems.find((s) => !s.training_rows && s.name === group[0].from);
        return (origin ? [origin, ...group] : group).sort((a, b) => a.training_rows - b.training_rows);
    });
    const rows = systems.map((s) => ({
        name: s.name,
        color: colors.get(s.name) ?? 'var(--ev-ink)',
        cells: [[fmt_count(s.training_rows)] as Cell, ...scores(s)],
    }));
    const plots = (['misses', 'checked'] as const).map((key): Plot => {
        const marks = new Map<string, Mark>();
        systems.forEach((s, i) => {
            const y = s[key].value;
            if (y !== null) marks.set(s.name, { name: s.name, color: rows[i].color, x: s.training_rows, y, tip: score_tip(s) });
        });
        const lines = groups.flatMap((group) =>
            group.slice(1).flatMap((s, i) => {
                const prev = marks.get(group[i].name);
                const next = marks.get(s.name);
                return prev && next && prev.x < next.x ? [[prev, next]] : [];
            })
        );
        return {
            title: key === 'misses' ? 'Missed per 100 open' : 'Checked per 100 skippable',
            caption: 'Training rows',
            marks: [...marks.values()],
            lines,
            limit: key === 'misses' ? 'y' : undefined,
        };
    });
    return { plots, heads: ['Rows', ...score_heads], rows };
}

export function study_charts(block: Exclude<StudyBlock, { block: 'questions' | 'resources' }>) {
    if (block.block === 'gap') return gap(block.systems);
    if (block.block === 'learning_curve') return learning(block.systems);
    return scatter(block.systems);
}

function bar(value: number | null | undefined, label?: string, detail?: string) {
    return { value, label: value == null ? '—' : (label ?? fmt_fixed(value, 3)), detail };
}

export function bar_chart(study: StudyResults, block: Extract<StudyBlock, { block: 'questions' | 'resources' }>) {
    if (block.block === 'questions') {
        const rows = block.systems.map((q) => {
            const kept = q.kept;
            const fits = (n?: number) => (kept && n !== undefined ? bar(n / kept.fits, `${n}/${kept.fits}`) : bar(null));
            return {
                name: q.voter,
                detail: q.question,
                bars: [
                    fits(kept?.grown),
                    fits(kept?.cut_down),
                    bar(q.finds, undefined, q.target === 'open' ? 'open work' : (q.signal ?? 'signal')),
                ],
            };
        });
        return { rows, heads: ['Kept · grow', 'Kept · trim', 'Target AUC'], tops: [1, 1, 1] };
    }
    const models = study_blocks(study, 'models').find(
        (b) =>
            b.protocol.id === block.protocol.id &&
            b.protocol.study === block.protocol.study &&
            b.dataset.name === block.dataset.name &&
            b.dataset.kind === block.dataset.kind
    );
    const rows = block.systems.map(({ name, latency, memory }) => {
        const auc = models?.systems.find((s) => s.name === name)?.auc;
        return {
            name,
            detail: '',
            bars: [
                bar(auc?.value, undefined, auc ? interval(auc, 3) : undefined),
                bar(latency?.p50_ms, latency ? fmt_ms(latency.p50_ms) : undefined, latency?.hardware),
                bar(memory?.peak_mb, memory ? `${fmt_count(memory.peak_mb)} MB` : undefined, memory?.hardware),
            ],
        };
    });
    const peak = (index: number) => Math.max(1, ...rows.map((r) => r.bars[index].value ?? 0));
    return { rows, heads: ['Model AUC', 'Median latency', 'Peak memory'], tops: [1, peak(1), peak(2)] };
}
