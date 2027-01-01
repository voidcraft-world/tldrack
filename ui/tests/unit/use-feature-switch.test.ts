import assert from 'node:assert/strict';
import test, { type TestContext } from 'node:test';
import { setImmediate as settle } from 'node:timers/promises';
import { createRenderer } from 'vue';

import { FEATURE_SWITCH_POLL_MS } from '../../src/agent-rack/feature-switch.ts';
import { use_feature_switch, use_rack_switches } from '../../src/agent-rack/use-feature-switch.ts';

// Run Vue's actual mount and teardown hooks. The component renders only a comment.
const renderer = createRenderer<object, object>({
    createElement: () => ({}), createText: () => ({}), createComment: () => ({}),
    parentNode: () => null, nextSibling: () => null,
    insert() {}, remove() {}, setText() {}, setElementText() {}, patchProp() {},
});
const base_url = (path: string) => 'https://rack.invalid' + path;

function mount<T>(t: TestContext, setup: () => T, replies: Response[]) {
    const page = Object.assign(new EventTarget(), { hidden: false });
    const frame = new EventTarget();
    for (const [key, value] of [['document', page], ['window', frame]] as const) {
        const previous = Object.getOwnPropertyDescriptor(globalThis, key);
        Object.defineProperty(globalThis, key, { value, configurable: true });
        t.after(() => {
            if (previous) Object.defineProperty(globalThis, key, previous);
            else Reflect.deleteProperty(globalThis, key);
        });
    }
    const urls: string[] = [];
    t.mock.method(globalThis, 'fetch', async (url: string) => {
        urls.push(url);
        return replies.shift() ?? Response.error();
    });
    t.mock.timers.enable({ apis: ['setInterval'] });
    let state!: T;
    const app = renderer.createApp({
        setup() {
            state = setup();
            return () => null;
        },
    });
    app.mount({});
    let mounted = true;
    function unmount() {
        if (mounted) app.unmount();
        mounted = false;
    }
    t.after(unmount);
    return { state, page, frame, urls, unmount };
}

test('a mounted switch distinguishes an unanswered request from a failed read and retains its last answer', async (t) => {
    const { state, urls } = mount(t, () => use_feature_switch(base_url, 'playbooks'), [
        Response.error(), Response.json({ features: [{ key: 'playbooks', on: true }] }),
        Response.error(), Response.json({ features: [] }),
    ]);
    const read = () => [state.asked.value, state.on.value];
    assert.deepEqual(read(), [false, null]);
    await settle();
    assert.deepEqual(read(), [true, null]);
    for (const expected of [true, true, false]) {
        t.mock.timers.tick(FEATURE_SWITCH_POLL_MS);
        await settle();
        assert.deepEqual(read(), [true, expected]);
    }
    assert.deepEqual(urls, Array(4).fill(base_url('/features')));
});

test('the rack shares one read for both switches, rests while hidden, resumes on return and stops on unmount', async (t) => {
    const { state, page, frame, urls, unmount } = mount(t, () => use_rack_switches(base_url), [
        Response.json({ features: [{ key: 'project_map', on: true }] }),
        Response.json({ features: [{ key: 'playbooks', on: true }, { key: 'project_map', on: false }] }),
    ]);
    const read = () => [state.playbooks_on.value, state.project_map_on.value];
    assert.deepEqual(read(), [false, false]);
    await settle();
    assert.deepEqual(read(), [false, true]);
    frame.dispatchEvent(new Event('focus'));
    page.hidden = true;
    page.dispatchEvent(new Event('visibilitychange'));
    t.mock.timers.tick(FEATURE_SWITCH_POLL_MS);
    await settle();
    assert.deepEqual(urls, [base_url('/features')]);
    page.hidden = false;
    page.dispatchEvent(new Event('visibilitychange'));
    await settle();
    assert.deepEqual(read(), [true, false]);
    assert.equal(urls.length, 2);
    unmount();
    page.dispatchEvent(new Event('visibilitychange'));
    t.mock.timers.tick(FEATURE_SWITCH_POLL_MS);
    await settle();
    assert.equal(urls.length, 2);
});
