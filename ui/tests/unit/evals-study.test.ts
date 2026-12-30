import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { study_blocks, STUDY_MISS_LIMIT } from '@tldrack/schemas/study-results.ts';

import { type Mark, bar_chart, block_label, legend_columns, paint_order, parse_study, study_charts, standings } from '../../src/evals/study-model.ts';
import { PLOT_BOTTOM, PLOT_TOP, study_geometry } from '../../src/evals/study-geometry.ts';

const raw = JSON.parse(readFileSync(new URL('../../../bench/studies/fixture.json', import.meta.url), 'utf8'));

function fixture() {
    const result = parse_study(raw);
    assert.ok(result.study && result.panels);
    return { study: result.study, panels: result.panels };
}

test('a bad study is refused whole, and an absent block yields no panel', () => {
    const { study, panels } = fixture();
    assert.equal(study.fixture, true);
    assert.deepEqual(panels.map((p) => p.figure), ['missed-work', 'gap', 'learning-curve', 'questions', 'resources']);
    const questions = study_blocks(study, 'questions');
    const partial = parse_study({ ...study, blocks: questions });
    assert.deepEqual(partial.panels?.map((p) => p.figure), ['questions']);
    assert.match(block_label(partial.panels![0].blocks[0]), /Operator-graded/);
    assert.match(block_label(partial.panels![0].blocks[1]), /Invented/);
    assert.ok(parse_study({ ...study, blocks: [...questions, {}] }).issues);
    assert.equal(parse_study({ ...study, extra: 'refused' }).panels, undefined);
});

test('misses come first, one mark per scored system even on ties, standing comes from both conditions', () => {
    const block = fixture().panels[0].blocks[0];
    assert.ok(block.block === 'ensembles');
    const { plots: [plot], rows, heads } = study_charts(block);
    const cols = legend_columns(heads, rows);
    assert.equal(plot.marks.length, block.systems.length);
    assert.equal(plot.limit, 'x');
    const below_but_over = block.systems.find((s) => s.misses.value! < STUDY_MISS_LIMIT && s.standing === 'over')!;
    assert.equal(plot.marks.find((m) => m.name === below_but_over.name)?.color, standings.over.color);
    const first = block.systems[0];
    assert.deepEqual([plot.marks[0].x, plot.marks[0].y], [first.misses.value, first.checked.value]);
    assert.match(cols[0].cells[first.name], /3\/73/);
    assert.equal(cols[0].under?.[first.name], '0.86–11.54');
    assert.match(cols[1].cells[first.name], /62\/77/);
    assert.match(cols[2].cells[first.name], /not proven/);
    first.checked = { n: 0, count: 0, value: null, lo: null, hi: null };
    const missing = study_charts(block);
    assert.equal(missing.plots[0].marks.length, rows.length - 1);
    assert.equal(missing.rows[0].cells[1][0], '—');
});

test('inside and proven points stay above tied misses without changing the readout order', () => {
    const block = fixture().panels[0].blocks[0];
    assert.ok(block.block === 'ensembles');
    const first = block.systems[0];
    assert.equal(first.kind, undefined);
    for (const standing of ['inside', 'proven'] as const) {
        const marks: Mark[] = study_charts({
            ...block,
            systems: [{ ...first, standing }, { ...first, name: 'other', standing: 'over' }],
        }).plots[0].marks;
        const painted = paint_order(marks);
        assert.deepEqual(painted.map(({ m }) => m.color), [standings.over.color, standings[standing].color]);
        assert.deepEqual(painted.map(({ i }) => i), [1, 0]);
        assert.equal(marks[0].name, first.name);
    }
});

test('the limit stays in view even if every system misses zero turns', () => {
    const models = study_blocks(fixture().study, 'models')[0];
    const plot = study_charts(models).plots[0];
    plot.marks = plot.marks.map((m) => ({ ...m, x: 0 }));
    const g = study_geometry(plot, 320);
    assert.ok(g.left < g.x(STUDY_MISS_LIMIT) && g.x(STUDY_MISS_LIMIT) < g.right);
    assert.equal(g.y(0), PLOT_BOTTOM);
    assert.equal(g.y(100), PLOT_TOP);
});

test('gap lines keep each side’s interval and row count, with distinct whiskers', () => {
    const gap = study_blocks(fixture().study, 'gap')[0];
    const { plots: [plot], rows } = study_charts(gap);
    assert.equal(plot.lines.length, gap.systems.length);
    const g = study_geometry(plot, 782);
    assert.notEqual(g.px(plot.lines[0][0]), g.px(plot.lines[1][0]));
    for (const [i, s] of gap.systems.entries()) {
        assert.deepEqual(plot.lines[i].map((m) => m.interval), [s.invented.auc, s.operator_graded.auc]);
        for (const [j, side] of [s.invented, s.operator_graded].entries()) {
            assert.ok(rows[i].cells[j][0].includes(side.turns + ' turns'));
            assert.ok(g.y(side.auc.lo!) <= PLOT_BOTTOM && g.y(side.auc.hi!) >= PLOT_TOP);
        }
    }
});

test('learning curves share their released origin, stay in seed order and break on missing scores', () => {
    const block = study_blocks(fixture().study, 'learning_curve')[0];
    block.systems.reverse();
    const [misses, checked] = study_charts(block).plots;
    assert.equal(misses.limit, 'y');
    assert.equal(checked.lines.filter(([m]) => !m.x).length, 2);
    for (const [a, b] of checked.lines) {
        assert.ok(a.x < b.x);
        if (a.x) assert.equal(a.color, b.color);
    }
    const point = block.systems.find((s) => s.training_rows === 255)!;
    point.checked = { n: 0, count: 0, value: null, lo: null, hi: null };
    assert.equal(study_charts(block).plots[1].lines.length, checked.lines.length - 2);
});

test('resources cannot borrow scores from another protocol or dataset, and missing costs stay blank', () => {
    const { study } = fixture();
    const block = study_blocks(study, 'resources')[0];
    const [model] = study_blocks(study, 'models');
    const bars = () => bar_chart(study, block).rows[0].bars;
    assert.equal(bars()[0].value, model.systems[0].auc!.value);
    assert.equal(bars()[1].value, block.systems[0].latency!.p50_ms);
    assert.equal(bars()[2].value, block.systems[0].memory!.peak_mb);
    block.systems[0].memory = null;
    assert.equal(bars()[2].label, '—');
    model.dataset.kind = 'operator_graded';
    assert.equal(bars()[0].label, '—');
    model.dataset.kind = 'invented';
    model.protocol.id = 'other';
    assert.equal(bars()[0].label, '—');
});

test('question bars distinguish no selection from no measurement and name the target', () => {
    const { study } = fixture();
    const block = study_blocks(study, 'questions')[0];
    const q = block.systems[0];
    q.kept = { grown: 0, cut_down: 1, fits: 2 };
    const bars = () => bar_chart(study, block).rows[0].bars;
    assert.deepEqual(bars().map((b) => b.value), [0, 0.5, q.finds]);
    q.kept = null;
    q.target = 'signal';
    q.signal = 'asking';
    assert.equal(bars()[0].label, '—');
    assert.equal(bars()[2].detail, 'asking');
});
