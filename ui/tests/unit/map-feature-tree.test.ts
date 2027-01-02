import assert from 'node:assert/strict';
import test from 'node:test';
import { map_direction_reply_schema } from '@tldrack/schemas/map-direction.ts';
import fixture from '../../../schemas/tests/fixtures/map-direction.json' with { type: 'json' };
import { map_hash, parse_map_address } from '../../src/project-map/address.ts';
import { direction_rows } from '../../src/project-map/direction.ts';
import { branch_memory, feature_outline, reveal_features } from '../../src/project-map/feature-tree.ts';

const page = map_direction_reply_schema.parse(fixture.exchange[1].reply);
const id = (i: number) => 'feature-' + String(i).padStart(12, '0');

test('100 features, twelve levels and a moved selection use the current hierarchy, even with children sorted first', () => {
    const features = Array.from({ length: 100 }, (_, i) => ({
        ...page.features[0],
        id: id(i),
        name: 'Part ' + (100 - i),
        parent: i > 0 && i < 12 ? id(i - 1) : null,
    }));
    const open = new Set<string>();
    const outline = () => feature_outline(features, direction_rows({ ...page, features }, 'name', false), open);
    assert.equal(outline().length, 90);
    reveal_features(features, [id(11)], open);
    const all = outline();
    assert.equal(all.length, 101);
    assert.deepEqual(
        all.filter((x) => x.level > 1).map((x) => x.level),
        Array.from({ length: 11 }, (_, i) => i + 2)
    );
    assert.equal(all.at(-1)?.row.id, null);
    features[10].parent = id(99);
    reveal_features(features, [id(11)], open);
    assert.equal(outline().find((x) => x.row.id === id(11))?.level, 3);
    assert.ok(open.has(id(99)));
});

test('flat and empty projects keep the order and the unassigned row', () => {
    for (const features of [[], page.features.map((f) => ({ ...f, parent: null }))]) {
        const rows = direction_rows({ ...page, features }, 'recent', false);
        const outline = feature_outline(features, rows, new Set());
        assert.deepEqual(
            outline.map((x) => x.row),
            rows
        );
        assert.ok(outline.every((x) => x.expanded === undefined && x.level === 1 && x.size === rows.length));
        assert.equal(outline.at(-1)?.row.id, null);
    }
});

test('only current branch ids survive by project, with an in-memory fallback when storage is blocked', (t) => {
    const data = new Map<string, string>();
    const descriptor = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
    t.after(() => {
        if (descriptor) Object.defineProperty(globalThis, 'localStorage', descriptor);
        else Reflect.deleteProperty(globalThis, 'localStorage');
    });
    Object.defineProperty(globalThis, 'localStorage', {
        configurable: true,
        value: { getItem: (key: string) => data.get(key), setItem: (key: string, value: string) => data.set(key, value) },
    });
    const memory = branch_memory('one');
    memory.write([{ ...page.features[1], parent: id(1) }], new Set([id(1), id(2)]));
    assert.deepEqual(memory.read(), new Set([id(1)]));
    assert.equal(branch_memory('two').read().size, 0);
    Object.defineProperty(globalThis, 'localStorage', {
        get() {
            throw new Error('denied');
        },
    });
    memory.write([], new Set());
    assert.equal(memory.read().size, 0);
});

test('a feature link cannot mix projects, a historical reading, a record or pilot data', () => {
    const address = { project: page.project.id, feature: id(1), ref: null, known_at: null };
    const hash = map_hash(address);
    assert.deepEqual(parse_map_address(hash), address);
    for (const suffix of ['&pilot=1', '&reading=1', '&at=0', '&record=result-000000000001', '&feature=' + id(2), '0']) {
        assert.equal(parse_map_address(hash + suffix), null);
    }
});
