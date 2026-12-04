import test from 'node:test';
import assert from 'node:assert/strict';
import {
    bridge_unreachable_message,
    enable_plugin_hint,
    read_bridge_error,
    unmounted_plugin_hint,
} from '../../src/laya-review/bridge-error.ts';

const reply = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

test('a plugin the bridge never mounted names how to enable it', async () => {
    const hint = enable_plugin_hint('docs-sync');
    assert.deepEqual(await read_bridge_error(reply(404, { error: 'unknown plugin: docs-sync' })), {
        error: 'unknown plugin: docs-sync',
        hint,
    });
    // The remedy names the plugin and the one file that enables it.
    assert.match(hint, /\bdocs-sync\b/);
    assert.match(hint, /~\/\.config\/tldrack\/plugins\.json/);
    assert.notEqual(enable_plugin_hint('nightly-report'), hint);
});

test("a plugin's own hint wins, and other failures get none invented", async () => {
    assert.equal((await read_bridge_error(reply(404, { error: 'unknown plugin: x', hint: 'mine' }))).hint, 'mine');
    assert.equal(unmounted_plugin_hint(404, 'Unknown eval route'), undefined);
    assert.equal(unmounted_plugin_hint(503, 'unknown plugin: docs-sync'), undefined);
    assert.equal(unmounted_plugin_hint(404, 'unknown plugin: ../../etc'), undefined);
    assert.deepEqual(await read_bridge_error(new Response('not json', { status: 502 })), { error: 'bridge responded 502' });
});

test('an unreachable bridge is named by its route, scheme and query cut away', () => {
    const where = bridge_unreachable_message(new TypeError('Failed to fetch'), 'http://127.0.0.1:7682/plugin/laya/next?session=a?b', 5000);
    assert.equal(where, 'Local bridge is not reachable on 127.0.0.1:7682/plugin/laya/next (Failed to fetch)');
    const timeout = new DOMException('late', 'TimeoutError');
    assert.equal(bridge_unreachable_message(timeout, 'https://h/x', 5000), 'The bridge did not answer h/x within 5s');
});

test('a long run of `?` is cut in linear time', () => {
    // The old `/\?.*$/` retried from every `?`: about 5 s on this string, quadratic in its length.
    const url = `http://h/x${'?'.repeat(100_000)}\n`;
    const started = performance.now();
    assert.equal(bridge_unreachable_message(new Error(''), url, 5000), 'Local bridge is not reachable on h/x');
    assert.ok(performance.now() - started < 1000, 'the cut must not scan the tail once per `?`');
});
