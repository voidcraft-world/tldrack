import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { code_repos_schema, code_state_schema, code_text_schema, type CodeFile } from '@tldrack/schemas/code-map.ts';
import {
    address_hash,
    box_at,
    build_tree,
    crumbs,
    dir_at_path,
    fmt_share,
    lang_fill,
    lang_totals,
    layout,
    leaves,
    parse_address,
    path_matches,
    squarify,
    type CodeGroup,
} from '../../src/code-map/code-map-model.ts';

const fixture = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/code-map.json', import.meta.url), 'utf8'));
const { files } = code_state_schema.parse(fixture.state);
const tree = (...groups: CodeGroup[]) => build_tree(files, new Set(groups));
const near = (a: number, b: number) => assert.ok(Math.abs(a - b) < 1e-6, `${a} is not ${b}`);

test('the plugin’s answers are read by the schemas', () => {
    assert.equal(code_repos_schema.parse(fixture.repos).repos.length, 1);
    assert.equal(code_text_schema.parse(fixture.file).total_lines, 3);
});

test('a total is the lines of the kinds that are on, and third-party code is a kind of its own', () => {
    assert.equal(tree('source').lines, 450);
    assert.equal(tree('source', 'doc', 'config').lines, 550);
    assert.equal(tree('vendored').lines, 900);
    assert.deepEqual([tree().lines, tree().files], [0, 0]);
});

test('the tree holds the most lines first, and an empty or uncounted file is not in it', () => {
    const empty: CodeFile = { ...files[0], path: 'src/empty.ts', lines: 0 };
    const root = build_tree([...files, empty], new Set<CodeGroup>(['source']));
    const src = dir_at_path(root, 'src');
    assert.deepEqual(src.children.map((child) => [child.kind, child.name, child.lines]), [['dir', 'beds', 400], ['file', 'main.ts', 50]]);
    assert.equal(src.files, 3);
    assert.deepEqual(leaves(root).map((leaf) => leaf.path), ['src/beds/rose.ts', 'src/beds/fern.py', 'src/main.ts']);
});

test('a directory that is gone opens the nearest one above it', () => {
    assert.equal(dir_at_path(tree('source'), 'src/beds/old/deep').path, 'src/beds');
    assert.equal(dir_at_path(tree('source'), 'nowhere').path, '');
    assert.deepEqual(crumbs('garden', 'src/beds').map(({ name, path }) => `${name}=${path}`), ['garden=', 'src=src', 'beds=src/beds']);
});

test('rectangles are in proportion, fill the space and do not overlap', () => {
    const weights = [60, 60, 40, 30, 20, 10, 10, 1];
    const rects = squarify(weights, { x: 5, y: 7, w: 600, h: 400 });
    const unit = (600 * 400) / weights.reduce((sum, weight) => sum + weight, 0);
    rects.forEach((rect, index) => {
        near(rect.w * rect.h, weights[index] * unit);
        assert.ok(rect.x >= 5 - 1e-6 && rect.y >= 7 - 1e-6 && rect.x + rect.w <= 605 + 1e-6 && rect.y + rect.h <= 407 + 1e-6);
        for (const other of rects.slice(index + 1)) {
            const wide = Math.min(rect.x + rect.w, other.x + other.w) - Math.max(rect.x, other.x);
            const tall = Math.min(rect.y + rect.h, other.y + other.h) - Math.max(rect.y, other.y);
            assert.ok(wide < 1e-6 || tall < 1e-6, 'two rectangles overlap');
        }
    });
    // The paper's own example: 6 6 4 3 2 2 1 in 6 × 4 starts with two of 3 × 2.
    const [first, second] = squarify([6, 6, 4, 3, 2, 2, 1], { x: 0, y: 0, w: 6, h: 4 });
    assert.deepEqual([first, second], [{ x: 0, y: 0, w: 3, h: 2 }, { x: 0, y: 2, w: 3, h: 2 }]);
    assert.ok(squarify([1, 2], { x: 0, y: 0, w: 0, h: 9 }).every(({ w, h }) => w === 0 && h === 0));
    assert.deepEqual(squarify([], { x: 0, y: 0, w: 9, h: 9 }), []);
});

test('a point finds the innermost box, and a directory too small to open is one block', () => {
    const boxes = layout(tree('source'), { x: 0, y: 0, w: 800, h: 600 });
    const at = (path: string) => boxes.find((box) => box.node.path === path)!;
    const rose = at('src/beds/rose.ts').rect;
    assert.equal(box_at(boxes, rose.x + rose.w / 2, rose.y + rose.h / 2)?.node.path, 'src/beds/rose.ts');
    assert.ok(at('src').named);
    assert.equal(box_at(boxes, at('src').rect.x + 5, at('src').rect.y + 5)?.node.path, 'src', 'its name is its own');
    assert.equal(box_at(boxes, -1, 5), null);
    const small = layout(tree('source'), { x: 0, y: 0, w: 9, h: 9 });
    assert.deepEqual(small.map((box) => [box.node.path, box.closed]), [['src', true]]);
});

test('languages are added up over the files given', () => {
    assert.deepEqual(lang_totals(leaves(tree('source'))), [{ lang: 'ts', lines: 350, files: 2 }, { lang: 'py', lines: 100, files: 1 }]);
    assert.match(lang_fill('ts'), /^rgb\(\d+ \d+ \d+\)$/);
    assert.equal(lang_fill('unheard-of'), lang_fill('another'));
});

test('a search takes its words in any order', () => {
    assert.ok(path_matches('src/beds/Rose.ts', 'rose SRC') && path_matches('a', '  '));
    assert.ok(!path_matches('src/beds/rose.ts', 'rose fern'));
});

test('an address round-trips, and an empty part is not in it', () => {
    const address = { repo: 'ab12', dir: 'src/a b&c', file: '' };
    assert.deepEqual(parse_address(address_hash(address)), address);
    assert.ok(!address_hash(address).includes('file'));
    assert.deepEqual(parse_address(''), { repo: '', dir: '', file: '' });
});

test('a share that is there never reads as none', () => {
    assert.deepEqual([fmt_share(1, 1000), fmt_share(0, 10), fmt_share(1, 3), fmt_share(1, 0)], ['<1%', '0%', '33%', '0%']);
});
