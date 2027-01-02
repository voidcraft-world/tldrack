import assert from 'node:assert/strict';
import test from 'node:test';
import { Vector3 } from 'three';
import { TREE_STACK_SIDE } from '../../src/project-map/scene.ts';
import * as fc from 'fast-check';
import { gate_params } from '../property.ts';
import { scene_camera, scene_labels, stack_pitch, stack_top } from '../../src/project-map/scene-camera.ts';
import { map_direction_reply_schema, map_feature_history_reply_schema, type MapEntry } from '@tldrack/schemas/map-direction.ts';
import fixture from '../../../schemas/tests/fixtures/map-direction.json' with { type: 'json' };
import { parent_line, place_features, plotted_history, scene_places } from '../../src/project-map/space-layout.ts';
import { space_legend } from '../../src/project-map/space-legend.ts';

const direction = map_direction_reply_schema.parse(fixture.exchange[1].reply);
const [hull, sail, flag] = direction.features;
const [report, merge, , decision, , verification] = direction.entries;
const page = map_feature_history_reply_schema.parse(fixture.exchange[4].reply);
const older = map_feature_history_reply_schema.parse(fixture.exchange[5].reply);

test('slots survive a reorder, a filter, a new feature beyond a hole and a fresh read', () => {
    const before = plotted_history(direction);
    const extra = { ...flag, id: 'feature-000000000099', name: 'Mast', slot: 18 };
    const features = [extra, ...direction.features.toReversed()];
    assert.deepEqual(place_features([extra]), [{ id: extra.id, name: 'Mast', slot: 18, x: 1, z: 2 }]);
    const reload = map_direction_reply_schema.parse(JSON.parse(JSON.stringify(direction)));
    const after = plotted_history({ ...reload, features, entries: reload.entries.toReversed() });
    assert.deepEqual(after.places.slice(0, -1), before.places);
    assert.deepEqual(after.paths, before.paths);
    const single = plotted_history({ ...direction, features: [sail] });
    assert.deepEqual(single.places, [before.places[1]]);
    assert.deepEqual(single.paths, []);
});

test('the cutoff includes its last second, keeps the same source ids and never invents evidence for an empty place', () => {
    const full = plotted_history(direction);
    const through = decision.at!;
    const then = plotted_history(direction, { through });
    assert.deepEqual(then.places[1].marks, full.places[1].marks.slice(0, 4));
    assert.deepEqual(then.places[1].marks.at(-1)?.sources, decision.records);
    assert.equal(full.places[1].marks.at(-1)?.kind, 'verification');
    assert.deepEqual(full.places[2].marks, []);
    assert.deepEqual(plotted_history(direction, { through: Infinity }), full);
    const empty = plotted_history(direction, { through: report.at! - 1 });
    assert.deepEqual(
        empty.places.flatMap((place) => place.marks),
        []
    );
    assert.deepEqual(empty.paths, []);
    const quiet = plotted_history(map_direction_reply_schema.parse(fixture.exchange[0].reply));
    assert.deepEqual(
        quiet.places.map(({ id, marks }) => [id, marks]),
        direction.features.map(({ id }) => [id, []])
    );
    assert.equal(space_legend(quiet).unknown, null);
    assert.deepEqual(plotted_history(map_direction_reply_schema.parse(fixture.exchange[3].reply)).places, []);
});

test('a dated crossing names only the records that cite the same run at each end', () => {
    const left = { ...report, features: [report.features[0]] };
    const right = { ...merge, features: [merge.features[1]] };
    const plot = plotted_history({ ...direction, entries: [right, left] });
    const legend = space_legend(plot);
    assert.equal(plot.paths.length, 1);
    assert.equal(plot.paths[0].run, report.records[0].locator.run);
    assert.deepEqual(legend.paths[0].stops, [
        { feature: hull.id, entry: left.id, at: left.at, title: left.title, state: left.state, refs: left.records.map((row) => row.ref) },
        { feature: sail.id, entry: right.id, at: right.at, title: right.title, state: right.state, refs: right.records.slice(0, 2).map((row) => row.ref) },
    ]);
    assert.equal(plot.paths[0].stops[1].mark, plot.places[1].marks[0]);
    const reroute = (run: string) => ({
        ...right,
        title: left.title,
        records: right.records.map((row) => ({ ...row, locator: { ...row.locator, run } })),
    });
    for (const other of [reroute('R0101-ffff'), reroute('bad'), decision, { ...right, records: [right.records[2]] }]) {
        assert.deepEqual(plotted_history({ ...direction, entries: [left, other] }).paths, []);
    }
    assert.deepEqual(plotted_history({ ...direction, entries: [left, right] }, { through: left.at! }).paths, []);
});

test('the flat key counts each entry once and preserves every date, state and citation for inspection', () => {
    const plot = plotted_history(direction);
    const flat = space_legend(plot);
    assert.deepEqual(flat.counts, { change: 2, decision: 1, experiment: 2, verification: 1, refuted: 0, issue: 0 });
    for (const [index, place] of plot.places.entries()) {
        const row = flat.rows[index];
        assert.equal(row.name, place.name);
        assert.deepEqual(
            row.entries.map(({ glyph, label, caption, ...item }) => {
                assert.ok(glyph && label && caption.includes(item.state));
                return item;
            }),
            place.marks.map(({ entry, at, kind, title, state, sources }) => ({ entry, at, kind, title, state, sources }))
        );
    }
    assert.deepEqual(
        flat.unknown?.coverage,
        direction.coverage.filter((area) => area.reason === 'off')
    );
    assert.deepEqual(flat.rows[2].unknown?.gaps, ['No mapping rules']);
});

test('history pages add older dates once and never blend projects, versions or cutoffs', () => {
    const plot = plotted_history(direction, { history: [page, older, older] });
    const marks = plot.places[0].marks;
    assert.equal(marks.length, 5);
    assert.equal(marks[0].entry, older.entries.at(-1)?.id);
    assert.ok(!marks.some((mark) => mark.entry === page.entries[0].id));
    assert.deepEqual(plot.places[0].gaps, ['History not fully loaded']);
    const stale = [
        { project: { ...older.project, id: 'prj-000000000000' } },
        { rev: 10 },
        { version: 12 },
        { cutoff: 1 },
        { days: 1 },
        { feature: null },
    ];
    const history = stale.map((change) => ({ ...older, ...change }));
    assert.deepEqual(plotted_history(direction, { history }), plotted_history(direction));
});

function issue(id: string, state: string, finding: boolean): MapEntry {
    const source = decision.records[0];
    return {
        ...decision,
        id,
        state,
        features: [decision.features[0]],
        kind: finding ? 'activity' : 'decision',
        exception: finding ? 'observation' : 'unsettled',
        questions: decision.questions.map(({ ref }) => ({ ref, place: null })),
        records: [
            {
                ...source,
                state,
                ref: 'src-' + id,
                kind: finding ? 'finding' : 'decision',
                locator: finding ? { finding: id } : source.locator,
            },
        ],
    };
}

test('open findings and unanswered questions are separate from settled work and unknown coverage', () => {
    const entries = [
        issue('entry-000000000001', 'asked', false),
        issue('entry-000000000002', 'open', true),
        issue('entry-000000000003', 'withdrawn', false),
        issue('entry-000000000004', 'resolved', true),
    ];
    const questions = page.questions.filter((q) => decision.questions.some(({ ref }) => q.ref === ref));
    const history = [map_feature_history_reply_schema.parse({ ...page, entries, questions, counted: 0, total: 4, next_after: null })];
    const flat = space_legend(plotted_history(direction, { history }));
    const open = flat.rows[0].entries.filter((entry) => entry.kind === 'issue');
    assert.deepEqual(
        open.map((mark) => mark.sources[0].ref),
        entries.slice(0, 2).map((entry) => entry.records[0].ref)
    );
    assert.equal(flat.counts.decision, 1);
    assert.equal(flat.counts.issue, 2);
    assert.equal(flat.rows[0].unknown, null);
    assert.equal(open[0].label, 'Open issue');
    assert.equal(flat.unknown?.label, 'Unknown coverage');
    assert.notEqual(open[0].glyph, flat.unknown?.glyph);
});

test('hundreds of coincident dates get distinct, deterministic heights without a time for undated or stale evidence', () => {
    const entries = Array.from({ length: 500 }, (_, i) => ({
        ...(i % 2 ? decision : verification),
        features: verification.features,
        at: decision.at,
        id: 'entry-' + i.toString(16).padStart(12, '0'),
    }));
    const undated: MapEntry = { ...verification, at: null, exception: 'undated' };
    const stale: MapEntry = { ...verification, exception: 'stale' };
    const plot = plotted_history({ ...direction, entries: [undated, stale, ...entries.toReversed()] });
    assert.deepEqual(
        plot.places[1].marks.map(({ entry, y }) => [entry, y]),
        entries.map(({ id }, i) => [id, i + 1])
    );
    assert.deepEqual(plot.paths, []);
});

test('a later citation cannot supply a run or a source before it appears', () => {
    const later = { ...merge.records[0], at: verification.at };
    const early = { ...merge, records: [later, merge.records[2]] };
    const preview = plotted_history({ ...direction, entries: [early] }, { through: merge.at! });
    assert.deepEqual(preview.paths, []);
    assert.deepEqual(preview.places[0].marks[0].sources, [merge.records[2]]);
    const full = plotted_history({ ...direction, entries: [early] });
    assert.deepEqual(
        full.paths[0].stops.map(({ refs }) => refs),
        [[later.ref], [later.ref]]
    );
});

test('a refuted check has its own key, count and glyph', () => {
    const refuted = { ...verification, id: 'other', state: 'refuted' };
    const flat = space_legend(plotted_history({ ...direction, entries: [verification, refuted] }));
    const checks = flat.rows[1].entries;
    assert.notEqual(checks[0].glyph, checks[1].glyph);
    assert.equal(flat.counts.verification, 1);
    assert.match(checks.find((e) => e.state === 'refuted')!.label, /refuted/i);
});

test('an empty preview distinguishes older work outside the windows from unknown work', () => {
    const through = hull.first_at!;
    const read = { ...direction, features: [{ ...hull, exceptions: 0 }, sail] };
    const [known, unknown] = space_legend(plotted_history(read, { through })).rows;
    assert.match(known.unknown?.gaps.join(' ') ?? '', /older work.*not loaded/i);
    assert.match(unknown.unknown?.gaps.join(' ') ?? '', /no known.*by this date/i);
    const loaded = space_legend(plotted_history(read, { through, history: [older] }));
    assert.ok(loaded.rows[0].entries.length);
    assert.doesNotMatch(loaded.rows[0].unknown?.gaps.join(' ') ?? '', /older work/i);
});

test('slot addresses survive new and moved branches, with a clear route to each parent', async () => {
    const trees = fc.array(fc.nat(), { minLength: 3, maxLength: 100 });
    await fc.assert(fc.property(trees, (choices) => {
        const features = choices.map((choice, i) => ({
            ...flag, id: String(i), slot: i * 3 + 1,
            parent: i < 2 ? null : String(choice % i),
        }));
        const before = place_features(features);
        assert.deepEqual(place_features(features.slice(0, -1).reverse()), before.slice(0, -1));
        const changed = features.map((row, i) => i === 2 ? { ...row, parent: row.parent === '0' ? '1' : '0' } : row);
        const moved = place_features(changed);
        const render = (rows: typeof features) => scene_places(plotted_history({ ...direction, features: rows, entries: [] }).places);
        const places = render(features);
        const centers = (rows: typeof places) => rows.map(({slot,x,z}) => [slot,x,z]).sort((a,b) => a[0] - b[0]);
        assert.deepEqual(centers(render(features.slice(0, -1))), centers(places).slice(0, -1));
        assert.deepEqual(centers(render(features.slice(0, 2))), centers(places).slice(0, 2));
        const branch = new Set(['2']);
        for (const [i, row] of features.entries()) {
            if (row.parent && branch.has(row.parent)) branch.add(row.id);
            if (branch.has(row.id)) assert.notDeepEqual(moved[i], before[i]);
            else assert.deepEqual(moved[i], before[i]);
        }
        const folded = plotted_history({ ...direction, features, entries: [] }, { open_branches: new Set(['0', '1']) });
        const visible = new Set(folded.places.map(p => p.id));
        assert.deepEqual(centers(scene_places(folded.places, folded.features)), centers(places.filter(p => visible.has(p.id))));
        for (const child of places) {
            assert.ok(child.size > 0);
            for (const other of places) {
                if (child !== other) assert.ok(Math.max(Math.abs(child.x - other.x), Math.abs(child.z - other.z)) > 0.41 * (child.size + other.size));
            }
            const parent = places.find(p => p.id === child.parent);
            if (!parent) continue;
            const line = parent_line(parent, child, places);
            assert.equal(line[0], parent);
            assert.equal(line.at(-1), child);
            for (const base of places) {
                if (base === child || base === parent) continue;
                for (let i = 1; i < line.length; i++) {
                    // A segment entering the base crosses one of its diagonals or ends inside.
                    const a = line[i - 1], b = line[i];
                    const x: number = a.x - base.x, z: number = a.z - base.z;
                    const dx = b.x - a.x, dz = b.z - a.z;
                    for (const t of [0, 1, (z - x) / (dx - dz), -(z + x) / (dx + dz)]) {
                        if (t >= 0 && t <= 1) assert.ok(Math.max(Math.abs(x + t * dx), Math.abs(z + t * dz)) > 0.41 * base.size);
                    }
                }
            }
        }
    }), gate_params());
});

test('a folded branch counts siblings once, keeps the source feature and never previews future totals', () => {
    const tree = map_direction_reply_schema.parse(fixture.exchange[9].reply);
    const [boat] = tree.features;
    const full = plotted_history(tree);
    assert.deepEqual(full.places.map(p => p.depth), [0, 1, 1, 2, 3]);
    assert.equal(full.places[0].marks.length, 0);
    const open_branches = new Set<string>();
    const closed = plotted_history(tree, { open_branches });
    assert.equal(closed.places.length, 1);
    const [root] = closed.places;
    assert.equal(root.whole, boat.own_and_below);
    assert.deepEqual(root.marks.map(m => m.entry), tree.entries.slice(0, 6).map(e => e.id));
    assert.equal(root.marks.at(-1)?.source_feature, sail.id);
    assert.deepEqual(root.marks.at(-1)?.sources, tree.entries[5].records);
    assert.deepEqual(closed.paths, []);
    const preview = plotted_history(tree, { open_branches, through: tree.entries[1].at! });
    assert.equal(preview.places[0].whole, undefined);
    assert.equal(preview.places[0].marks.length, 2);
    open_branches.add(boat.id);
    const partial = plotted_history(tree, { open_branches });
    assert.deepEqual(partial.places.map(p => p.id), [boat.id, hull.id, sail.id]);
    assert.deepEqual(partial.paths, full.paths);
});

test('a hundred nested features keep a bounded key for the picked stack', () => {
    const features = Array.from({length: 100}, (_, i) => ({
        ...flag, id: String(i), slot: i + 1, parent: i === 0 ? null : String(Math.floor((i - 1) / 4)),
    }));
    const places = scene_places(plotted_history({ ...direction, features, entries: [] }).places);
    assert.equal(places.length, 100);
    const pitch = stack_pitch(places);
    const camera = scene_camera(places, pitch, 288 / 300, Math.PI / 8, null)!;
    const boxes = scene_labels(camera, places, pitch, 288, 300, '99');
    assert.equal(boxes[0].session, '99');
    for (const [i, box] of boxes.entries()) {
        assert.ok(box.left >= 0 && box.top >= 0 && box.left + box.width <= 288 && box.top + box.height <= 300);
        for (const other of boxes.slice(0, i)) {
            assert.ok(Math.abs(box.top - other.top) >= box.height || box.left >= other.left + other.width || other.left >= box.left + box.width);
        }
    }
});

function stack_width(place: ReturnType<typeof scene_places>[number], camera: NonNullable<ReturnType<typeof scene_camera>>, pitch: number) {
    const half = TREE_STACK_SIDE * place.size / 2;
    const xs = [-half, half].flatMap(x => [-half, half].map(z =>
        new Vector3(place.x + x, stack_top(place, pitch), place.z + z).project(camera).x * 144));
    return Math.max(...xs) - Math.min(...xs);
}

test('a grandchild never reduces the whole project to pinpoints in the default desktop column', () => {
    const parents = [0, 0, 0, 0, 0, 0, 0, 0, 2, 2, 2, 4, 4, 4, 7, 7, 7, 9, 9, 9];
    const features = parents.map((parent, i) => ({
        ...flag, id: String(i + 1), slot: i + 1, parent: parent ? String(parent) : null,
    }));
    const entries = direction.entries.slice(0, 6).map(entry => ({
        ...entry, features: features.map(({ id }) => ({ feature: id, by: 'path' as const })),
    }));
    for (const open_branches of [undefined, new Set(['2', '9'])]) {
        const places = scene_places(plotted_history({ ...direction, features, entries }, { open_branches }).places);
        const pitch = stack_pitch(places);
        const camera = scene_camera(places, pitch, 288 / 261, Math.PI / 8, null)!;
        const labels = scene_labels(camera, places, pitch, 288, 261);
        assert.ok(labels.length >= 8);
        for (const place of places) {
            const center = new Vector3(place.x, stack_top(place, pitch), place.z).project(camera);
            const x = (1 + center.x) * 144, y = (1 - center.y) * 130.5;
            for (const box of labels) {
                assert.ok(x < box.left || x > box.left + box.width || y < box.top || y > box.top + box.height);
            }
            assert.ok(stack_width(place, camera, pitch) >= 14, place.id);
        }
    }
});

test('eight folded roots fill the column independently of their hundred slots', () => {
    const roots = [7, 20, 33, 46, 59, 72, 85, 98];
    const names = ['Booking', 'Boarding', 'Boats', 'Routes', 'Payments', 'Dock', 'Messages', 'Reports'];
    const features = Array.from({ length: 100 }, (_, i) => {
        const slot = i + 7;
        const root = roots[Math.floor(i / 13)];
        const group = root + 1 + Math.floor((slot - root - 1) / 4) * 4;
        const parent = slot === root ? null : String(slot === group ? root : group);
        return { ...flag, id: String(slot), name: names[roots.indexOf(slot)] ?? 'Group ' + slot, slot, parent };
    });
    const counts = [7, 10, 11, 6, 10, 4, 9, 7];
    const entries = Array.from({ length: 11 }, (_, i) => ({
        ...report, id: 'item-' + i, features: roots.flatMap((slot, j) =>
            i < counts[j] ? [{ feature: String(slot + 1), by: 'path' as const }] : []),
    }));
    const render = (...opened: string[]) => scene_places(plotted_history(
        { ...direction, features, entries }, { open_branches: new Set(opened) }
    ).places);
    const closed = render();
    const centers = (rows: typeof closed) => rows.filter(p => !p.parent).map(({ id, x, z }) => [id, x, z]);
    assert.equal(closed.length, 8);
    const opened = render('7');
    assert.deepEqual(centers(opened), centers(closed));
    const open_pitch = stack_pitch(opened);
    const open_camera = scene_camera(opened, open_pitch, 288 / 432, Math.PI / 8, null)!;
    const visible = scene_labels(open_camera, opened, open_pitch, 288, 432);
    assert.ok(visible.some(box => box.name === 'Group 8' && box.count === '7'));
    const pitch = stack_pitch(closed);
    const camera = scene_camera(closed, pitch, 288 / 432, Math.PI / 8, null)!;
    for (const place of closed) assert.ok(stack_width(place, camera, pitch) >= 24, place.name);
    const labels = scene_labels(camera, closed, pitch, 288, 432);
    assert.deepEqual(new Set(labels.map(box => box.name)), new Set(names));
    assert.equal(labels.find(box => box.name === 'Boats')?.count, '11');
});

test('a parent and five children all get labels in the column', () => {
    const features = ['Ferry', 'Booking', 'Boats', 'Routes', 'Payments', 'Dock'].map((name, i) => ({
        ...flag, name, id: name, slot: i + 1, parent: i ? 'Ferry' : null,
    }));
    const counts = [3, 1, 5, 1, 1, 3];
    const entries = Array.from({ length: 5 }, (_, i) => ({
        ...report, id: 'item-' + i, features: features.flatMap(({ id }, j) =>
            i < counts[j] ? [{ feature: id, by: 'path' as const }] : []),
    }));
    const places = scene_places(plotted_history({ ...direction, features, entries }).places);
    const pitch = stack_pitch(places);
    const camera = scene_camera(places, pitch, 288 / 432, Math.PI / 8, null)!;
    const labels = scene_labels(camera, places, pitch, 288, 432);
    assert.deepEqual(new Set(labels.map(box => box.name)), new Set(features.map(f => f.name)));
});

test('one to twenty siblings keep clear bases around a root or a child, even with gaps in slots', () => {
    for (const stride of [1, 8]) for (const deep of [false, true]) for (let count = 1; count <= 20; count++) {
        const names = ['Ferry', 'Quay', ...(deep ? ['Tickets'] : [])];
        const parent = deep ? 'Tickets' : 'Ferry';
        const features = [...names, ...Array.from({ length: count }, (_, i) => 'Gate ' + i)].map((id, i) => ({
            ...flag, id, name: id, slot: i * stride + 1, parent: i < 2 ? null : i < names.length ? 'Ferry' : parent,
        }));
        const places = scene_places(plotted_history({ ...direction, features, entries: [] }).places);
        const sizes = places.filter(p => p.parent === parent).map(p => p.size);
        assert.equal(sizes.length, count);
        assert.ok(Math.min(...sizes) >= Math.max(...sizes) / 2, JSON.stringify({ stride, deep, count, sizes }));
        for (const [i, a] of places.entries()) for (const b of places.slice(i + 1)) {
            assert.ok(Math.max(Math.abs(a.x - b.x), Math.abs(a.z - b.z)) > 0.41 * (a.size + b.size));
        }
        if (count === 12) {
            const pitch = stack_pitch(places);
            const camera = scene_camera(places, pitch, 288 / 432, Math.PI / 8, null)!;
            for (const place of places) assert.ok(stack_width(place, camera, pitch) >= 14, place.name);
        }
    }
});
