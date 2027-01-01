import assert from 'node:assert/strict';
import { test } from 'node:test';
import { directory_holding, parse_address, take_address } from '../../src/playbooks/board-address.ts';
import { open_group_board } from '../../src/playbooks/run-address.ts';

test('an address names one run, or a playbook and a directory, and any other hash is left alone', () => {
    assert.deepEqual(parse_address('#run=RUN-0a1b2c3d'), { run: 'RUN-0a1b2c3d' });
    assert.deepEqual(parse_address('#draft=DRAFT-00000002'), { run: null, playbook: 'DRAFT-00000002', directory: null });
    assert.equal(parse_address('#draft=P-00000002'), null);
    // As the terminal's page writes it: `bridge/tests/test_image_paste.py` holds it to this spelling.
    const sent = '#playbook=P-00000002&directory=%2Fgarden%2Ffern%20%26%20co';
    assert.deepEqual(parse_address(sent), { run: null, playbook: 'P-00000002', directory: '/garden/fern & co' });
    assert.deepEqual(parse_address('#directory=%2Fa%2Bb'), { run: null, playbook: null, directory: '/a+b' });
    assert.deepEqual(parse_address('#playbook=P-00000002&directory=fern'), { run: null, playbook: 'P-00000002', directory: null });
    for (const other of ['', '#', '#elsewhere', '#run=1', '#run=RUN-0a1b2c3d0', '#playbook=RUN-0a1b2c3d', '#playbook=P-1&directory=/a'])
        assert.equal(parse_address(other), null, other);
});

test('a pane works in the nearest directory above it, by whole names', () => {
    const saved = ['/garden', '/garden/fern', '/garden/moss'];
    assert.equal(directory_holding('/garden/fern', saved), '/garden/fern');
    assert.equal(directory_holding('/garden/fern/ui/src', saved), '/garden/fern');
    assert.equal(directory_holding('/garden/fernery', saved), '/garden');
    assert.equal(directory_holding('/shed', saved), null);
    assert.equal(directory_holding('/shed', ['/']), '/');
    assert.equal(directory_holding(null, saved), null);
});

test('a group opens the named board and consumes a recognized address without dropping the search or history state', (t) => {
    const location = new URL('https://rack.test/sub/index.html?theme=dim#unrelated');
    const calls: string[][] = [];
    let focused = 0;
    const state = { page: 2 };
    const changes: unknown[][] = [];
    const prior = Object.getOwnPropertyDescriptor(globalThis, 'window');
    Object.defineProperty(globalThis, 'window', {
        configurable: true,
        value: {
            location,
            history: { state, replaceState: (...args: unknown[]) => changes.push(args) },
            open: (...args: string[]) => {
                calls.push(args);
                return calls.length === 1 ? { focus: () => focused++ } : null;
            },
        },
    });
    t.after(() => {
        if (prior) Object.defineProperty(globalThis, 'window', prior);
        else Reflect.deleteProperty(globalThis, 'window');
    });
    const playbook = 'P-00000002', run = 'RUN-0a1b2c3d';
    open_group_board({ playbook, run });
    open_group_board({ playbook });
    assert.deepEqual(calls, [
        ['https://rack.test/sub/playbooks.html#run=' + run, 'tldrack-playbooks'],
        ['https://rack.test/sub/playbooks.html#playbook=' + playbook, 'tldrack-playbooks'],
    ]);
    assert.equal(focused, 1, 'the blocked second window has no focus');
    assert.equal(take_address(), null);
    assert.deepEqual(changes, []);
    location.hash = '#run=' + run;
    assert.deepEqual(take_address(), { run });
    assert.deepEqual(changes, [[state, '', '/sub/index.html?theme=dim']]);
});
