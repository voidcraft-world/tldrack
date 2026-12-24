import assert from 'node:assert/strict';
import { test } from 'node:test';
import { directory_holding, parse_address } from '../../src/playbooks/run-address.ts';

test('an address names one run, or a playbook and a directory, and any other hash is left alone', () => {
    assert.deepEqual(parse_address('#run=RUN-0a1b2c3d'), { run: 'RUN-0a1b2c3d' });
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
