import test from 'node:test';
import assert from 'node:assert/strict';
import { artifact_viewer_url, parse_canvas_artifacts, read_opened_artifacts, remember_artifact } from '../../src/agent-rack/canvas-artifacts.ts';

const file = {
    id: 'a'.repeat(24), revision: 'b'.repeat(64), name: 'diagram.html', path: 'output/diagram.html', bytes: 120,
};
const shelf = { key: '7-1760000000', artifacts: [file], error: null };

test('shelf messages accept bounded metadata and strip untrusted extra fields', () => {
    assert.deepEqual(parse_canvas_artifacts({ ...shelf, artifacts: [{ ...file, url: 'https://example.test/' }] }), shelf);
    assert.deepEqual(parse_canvas_artifacts({ key: null, artifacts: [], error: null }), { key: null, artifacts: [], error: null });
    assert.equal(parse_canvas_artifacts({ ...shelf, key: null }), null);
    assert.equal(parse_canvas_artifacts(undefined), null);
});

test('shelf boundary rejects paths disguised as IDs, oversized payloads and corrupt rows', () => {
    for (const key of ['../private', '7-1760000000/other', '7-1?x=2']) {
        assert.equal(parse_canvas_artifacts({ ...shelf, key }), null);
    }
    for (const invalid of [{ id: '../escape' }, { revision: 'bad' }, { bytes: -1 }, { bytes: 9000000 }, { name: '' }, { path: 'x'.repeat(2049) }]) {
        assert.equal(parse_canvas_artifacts({ ...shelf, artifacts: [{ ...file, ...invalid }] }), null);
    }
    assert.equal(parse_canvas_artifacts({ ...shelf, artifacts: Array(33).fill(file) }), null);
});

test('viewer URLs stay on the selected bridge and include a revision for refreshed files', () => {
    const url = new URL(artifact_viewer_url('http://127.0.0.1:7791/', shelf.key, file));
    assert.equal(url.origin, 'http://127.0.0.1:7791');
    assert.equal(url.pathname, '/plugin/agent-canvas/artifact');
    assert.equal(url.searchParams.get('key'), shelf.key);
    assert.equal(url.searchParams.get('id'), file.id);
    assert.equal(url.searchParams.get('revision'), file.revision);
});

test('an open belongs to one bridge, shelf, file and revision', () => {
    const origin = 'https://example.test';
    const url = artifact_viewer_url(origin, shelf.key, file);
    const opened = remember_artifact(new Set(), url);
    const restored = read_opened_artifacts(JSON.stringify([...opened]));
    assert.ok(restored.has(url));
    assert.ok(!restored.has(artifact_viewer_url('https://other.test', shelf.key, file)));
    assert.ok(!restored.has(artifact_viewer_url(origin, '8-1760000000', file)));
    assert.ok(!restored.has(artifact_viewer_url(origin, shelf.key, { ...file, id: 'c'.repeat(24) })));
    assert.ok(!restored.has(artifact_viewer_url(origin, shelf.key, { ...file, revision: 'd'.repeat(64) })));
});

test('history ignores damaged storage and keeps recent opens, including reopens', () => {
    for (const raw of [null, '{', '{}', '[null, 2]']) assert.equal(read_opened_artifacts(raw).size, 0);
    const full = read_opened_artifacts(JSON.stringify(Array.from({ length: 512 }, (_, i) => String(i))));
    const next = remember_artifact(remember_artifact(full, '0'), '512');
    assert.equal(next.size, 512);
    assert.ok(next.has('0'));
    assert.ok(!next.has('1'));
    assert.ok(next.has('512'));
});
