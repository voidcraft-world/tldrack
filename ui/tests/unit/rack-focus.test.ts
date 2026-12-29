/**
 * One session shown on the rack from another page (`src/agent-rack/rack-focus.ts`), held on both sides: the page that asks
 * (`rack-focus-ask.ts`), and the transport the rack page really runs (`rack-http-transport.ts`).
 */
import assert from 'node:assert/strict';
import { afterEach, describe, test } from 'node:test';

import { show_on_rack, type RackFocusDeps } from '../../src/agent-rack/rack-focus-ask.ts';
import { addressed_session, answer_focus, session_address } from '../../src/agent-rack/rack-focus.ts';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';

const cleanups: Array<() => void> = [];
afterEach(() => cleanups.splice(0).forEach((cleanup) => cleanup()));
let bridges = 0;
const bridge_of_its_own = (): string => `http://focus-${++bridges}.test:7682`;

test('an address names one session, and nothing that is not a session name', () => {
    assert.equal(session_address('http://rack.test/index.html', 'vc-1'), 'http://rack.test/index.html#session=vc-1');
    assert.equal(addressed_session('#session=vc-1'), 'vc-1');
    for (const hash of ['', '#', '#session=', '#session=attach:x', '#session=a b', '#review=vc-1']) assert.equal(addressed_session(hash), null);
});

describe('the page that asks', () => {
    function asking(bridge: string, more: Partial<RackFocusDeps> = {}) {
        const opened: string[] = [];
        const asked: string[] = [];
        const show = (session: string) =>
            show_on_rack(session, {
                base_url: (path) => bridge + path,
                fetch_impl: async (input) => {
                    asked.push(String(input));
                    return new Response('{"ok": true, "delivered": 2}');
                },
                open: (address) => opened.push(address) > 0,
                answer_ms: 60,
                ...more,
            });
        return { opened, asked, show };
    }

    test('opens no window when a rack page says that it went there', async () => {
        const bridge = bridge_of_its_own();
        // Allow for a busy event loop. A matching BroadcastChannel reply clears the timer as soon as it arrives.
        const { opened, asked, show } = asking(bridge, { answer_ms: 5_000 });
        const showing = show('vc-1');
        answer_focus({ bridge, session: 'vc-1', shown: true });
        assert.equal(await showing, 'shown');
        assert.deepEqual(asked, [`${bridge}/focus?session=vc-1&target=rack`]);
        assert.deepEqual(opened, []);
        const again = show('vc-2');
        answer_focus({ bridge, session: 'vc-2', shown: false });
        assert.equal(await again, 'gone');
        assert.deepEqual(opened, []);
    });

    test('opens one when only other pages listen, whatever the bridge counted', async () => {
        const bridge = bridge_of_its_own();
        const { opened, show } = asking(bridge);
        const showing = show('vc-1');
        answer_focus({ bridge: 'http://other.test:7682', session: 'vc-1', shown: true });
        answer_focus({ bridge, session: 'vc-9', shown: true });
        assert.equal(await showing, 'opened');
        assert.match(opened[0]!, /index\.html#session=vc-1$/);
    });

    test('opens one at once when the bridge does not answer, and says when the browser refused it', async () => {
        const fetch_impl = async () => Promise.reject(new TypeError('Failed to fetch'));
        assert.equal(await asking(bridge_of_its_own(), { fetch_impl, answer_ms: 60_000 }).show('vc-1'), 'opened');
        assert.equal(await asking(bridge_of_its_own(), { open: () => false }).show('vc-1'), 'blocked');
    });
});

describe('the rack page', () => {
    /** The page around the transport: a document that is shown, its own storage, and one event stream. */
    function rack(live: string[], hash = '') {
        const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch, EventSource: globalThis.EventSource };
        const target = { addEventListener: () => {}, removeEventListener: () => {} };
        const heard = new Map<string, (event: { data: string }) => void>();
        const addresses: string[] = [];
        const late: { answer: Promise<void> | null } = { answer: null };
        const snapshot = () => ({
            sessions: live.map((session) => ({ session, state: 'free', live: true })),
            profiles: [{ id: 'shell', label: 'SHELL', kind: 'shell', available: true }],
        });
        const store = new Map([['any', '']]);
        const storage = { getItem: (key: string) => store.get(key) ?? null, setItem: (key: string, value: string) => store.set(key, value) };
        Object.assign(globalThis, {
            document: { ...target, hidden: false, visibilityState: 'visible' },
            window: {
                ...target,
                sessionStorage: storage,
                localStorage: storage,
                location: { hash, pathname: '/index.html', search: '' },
                history: { state: null, replaceState: (_state: unknown, _title: string, address: string) => addresses.push(address) },
            },
            EventSource: class {
                addEventListener(name: string, listener: (event: { data: string }) => void) {
                    heard.set(name, listener);
                }
                close() {}
            },
            fetch: async (input: RequestInfo | URL) => {
                const { pathname } = new URL(String(input));
                if (pathname === '/spawn') return Response.json({ ok: true });
                if (pathname !== '/snapshot') return new Response(null, { status: 404 });
                const answer = snapshot(); // what is live when it is asked, however late the page has it
                await late.answer;
                return Response.json(answer);
            },
        });
        const bridge_origin = bridge_of_its_own();
        let visible = false;
        const transport = create_http_transport({ host: 'focus.test', ttyd_origin: 'http://focus.test:7681', bridge_origin } as never, {
            visible: () => visible, reveal: () => { visible = true; },
        });
        let payload: RackPayload | null = null;
        transport.subscribe((next) => (payload = next));
        cleanups.push(() => {
            transport.dispose();
            Object.assign(globalThis, saved);
        });
        const said: unknown[] = [];
        const channel = new BroadcastChannel('tldrack:rack-focus');
        channel.onmessage = ({ data }: MessageEvent) => said.push(data);
        cleanups.push(() => channel.close());
        return {
            addresses,
            visible: () => visible,
            focused: () => payload?.focused,
            press_new: () => transport.send('new', undefined, 'shell'),
            push: () => heard.get('snapshot')!({ data: JSON.stringify(snapshot()) }),
            /** Every answer that is asked for from now on waits for the call of what this returns. */
            hold_answers: () => {
                let release = (): void => {};
                late.answer = new Promise((resolve) => (release = resolve));
                return () => { late.answer = null; release(); };
            },
            said: () => said.filter((one) => (one as { bridge: string }).bridge === bridge_origin).map((one) => ({ ...(one as object), bridge: undefined })),
            command: (session: string, where = 'rack') =>
                heard.get('command')!({ data: JSON.stringify({ action: 'focus_session', session, target: where }) }),
        };
    }
    const until = async (true_now: () => boolean): Promise<void> => {
        for (let i = 0; i < 200 && !true_now(); i++) await new Promise((resolve) => setTimeout(resolve, 5));
        assert.ok(true_now());
    };

    test('goes to a live session and says so', async () => {
        const page = rack(['vc-1', 'vc-2']);
        await until(() => page.focused() === 'vc-1');
        page.command('vc-2');
        await until(() => page.said().length === 1);
        assert.equal(page.focused(), 'vc-2');
        assert.equal(page.visible(), true);
        assert.deepEqual(page.said(), [{ bridge: undefined, session: 'vc-2', shown: true }]);
    });

    test('reads again for one that has just started, and never goes to one that is not live', async () => {
        const live = ['vc-1'];
        const page = rack(live);
        await until(() => page.focused() === 'vc-1');
        page.command('vc-9');
        await until(() => page.said().length === 1);
        assert.deepEqual(page.said(), [{ bridge: undefined, session: 'vc-9', shown: false }]);
        assert.equal(page.focused(), 'vc-1');
        assert.equal(page.visible(), false);
        live.push('vc-3');
        page.command('vc-3');
        await until(() => page.focused() === 'vc-3');
    });

    test('stays on a session it just started when an answer from before that session comes last', async () => {
        const live = ['a-first-row'];
        const page = rack(live);
        await until(() => page.focused() === 'a-first-row');
        const release = page.hold_answers();
        page.press_new(); // asks for a snapshot at once: the new session is not in it
        await until(() => page.focused() === 'vc-1');
        live.push('vc-1');
        page.push();
        release();
        await new Promise((resolve) => setTimeout(resolve, 30));
        assert.equal(page.focused(), 'vc-1', 'what is typed next would go to another session');
    });

    test('leaves a command for another surface alone', async () => {
        const page = rack(['vc-1', 'vc-2']);
        await until(() => page.focused() === 'vc-1');
        page.command('vc-2', 'world');
        await new Promise((resolve) => setTimeout(resolve, 30));
        assert.equal(page.focused(), 'vc-1');
        assert.deepEqual(page.said(), []);
    });

    test('starts at the session its address names, once, and at another when that one is not live', async () => {
        const page = rack(['vc-1', 'vc-2'], '#session=vc-2');
        await until(() => page.focused() === 'vc-2');
        assert.deepEqual(page.addresses, ['/index.html']);
        const other = rack(['vc-1'], '#session=vc-2');
        await until(() => other.focused() === 'vc-1');
    });
});
