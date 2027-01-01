import assert from 'node:assert/strict';
import test from 'node:test';
import { map_hash, open_map, parse_map_address, PICK_PROJECT } from '../../src/project-map/address.ts';

const project = 'prj-aabbcc001122';
const record = 'result-0123456789ab';
const selection = { project, ref: record, known_at: 0 };

test('the picker and each kind of selection round-trip without labels or paths', () => {
    assert.deepEqual(parse_map_address(map_hash(PICK_PROJECT)), PICK_PROJECT);
    for (const ref of [null, record, 'decision-0123456789ab', 'idea-0123456789ab']) {
        for (const known_at of [null, 0, 1000123, Number.MAX_SAFE_INTEGER]) {
            const address = { project, ref, known_at };
            assert.deepEqual(parse_map_address(map_hash(address)), address);
        }
    }
    assert.equal(map_hash(selection), `#project=${project}&record=${record}&at=0`);
});

test('comparison readings round-trip only on live result links', () => {
    const address = { project, ref: record, known_at: null, reading: true };
    const hash = map_hash(address);
    assert.equal(hash, `#project=${project}&record=${record}&reading=1`);
    assert.deepEqual(parse_map_address(hash), address);
    for (const invalid of [hash + '&at=0', hash + '&reading=1', hash.replace('=1', '=0'), hash.replace('result-', 'idea-'), `#project=${project}&reading=1`])
        assert.equal(parse_map_address(invalid), null);
    assert.throws(() => map_hash({ ...address, ref: null }), TypeError);
});

test('a malformed or ambiguous fragment never selects a wider scope', () => {
    const base = `#project=${project}`;
    for (const hash of [
        '#project=',
        '#project=elsewhere',
        '#project=%2Ftmp',
        '#at=1',
        `#record=${record}`,
        base + '0',
        base + '&',
        base + '&title=notes',
        base + '&project=prj-000000000000',
        base + '&record=',
        base + '&record=src-0123456789abcdef',
        base + '&record=R0101-1111',
        base + `&record=${record}&record=idea-0123456789ab`,
        base + '&at=1&at=1',
        ...['', '-1', '01', '0.5', '1e3', '+1', '9007199254740992'].map((at) => base + '&at=' + at),
    ])
        assert.equal(parse_map_address(hash), null, hash);
    assert.throws(() => map_hash({ ...selection, ref: 'a title' }), TypeError);
});

test('the named map opens beside the rack and reports blocked or inaccessible windows', (t) => {
    const calls: string[][] = [];
    const location = new URL('https://rack.test/sub/index.html?private=1#pane');
    let focused = 0;
    const popup = { location, closed: false, focus: () => focused++ };
    let target: typeof popup | null = popup;
    Object.defineProperty(globalThis, 'window', {
        configurable: true,
        value: {
            location,
            open: (...args: string[]) => {
                calls.push(args);
                return target;
            },
        },
    });
    t.after(() => {
        Reflect.deleteProperty(globalThis, 'window');
    });
    assert.ok(open_map(selection));
    assert.ok(open_map());
    assert.deepEqual(calls, [
        ['https://rack.test/sub/map.html' + map_hash(selection), 'tldrack-project-map'],
        ['https://rack.test/sub/map.html', 'tldrack-project-map'],
    ]);
    assert.equal(open_map({ ...selection, project: '../elsewhere' }), false);
    assert.equal(calls.length, 2);
    target = null;
    assert.equal(open_map(), false);
    target = { ...popup, closed: true };
    assert.equal(open_map(), false);
    target = {
        ...popup,
        get location(): URL {
            throw new DOMException('Access lost', 'SecurityError');
        },
    };
    assert.equal(open_map(), false);
    assert.equal(focused, 2);
});

test('pilot links admit only the current project without a selection', () => {
    const address = { project, ref: null, known_at: null, pilot: true };
    const hash = map_hash(address);
    assert.equal(hash, `#project=${project}&pilot=1`);
    assert.deepEqual(parse_map_address(hash), address);
    for (const invalid of ['#pilot=1', hash + '&at=0', hash + '&pilot=1', hash.replace('=1', '=0'), hash + '&reading=1', hash + '&record=' + record])
        assert.equal(parse_map_address(invalid), null);
    assert.throws(() => map_hash({ ...PICK_PROJECT, pilot: true }), TypeError);
    assert.throws(() => map_hash({ ...address, ref: record }), TypeError);
});
