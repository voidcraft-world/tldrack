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

const LINEAGE = '11111111-2222-4333-8444-555555555555';
const OTHER_LINEAGE = '99999999-2222-4333-8444-555555555555';
const cleanups: Array<() => void> = [];
/** The last page first: each puts back the globals that it found. */
afterEach(async () => {
    await new Promise((resolve) => setTimeout(resolve, 10)); // a list that a press asked for is still on its way
    for (const cleanup of cleanups.splice(0).reverse()) cleanup();
});
let bridges = 0;
const bridge_of_its_own = (): string => `http://focus-${++bridges}.test:7682`;

test('an address names one session, and nothing that is not a session name', () => {
    assert.equal(session_address('http://rack.test/index.html', 'vc-1'), 'http://rack.test/index.html#session=vc-1');
    assert.deepEqual(addressed_session('#session=vc-1'), { session: 'vc-1' });
    for (const hash of ['', '#', '#session=', '#session=attach:x', '#session=a b', '#review=vc-1']) assert.equal(addressed_session(hash), null);
});

test('an address can say which session of that name it means', () => {
    const address = session_address('index.html', 'vc-1', LINEAGE);
    assert.equal(address, `index.html#session=vc-1&lineage=${LINEAGE}`);
    assert.deepEqual(addressed_session(address.slice('index.html'.length)), { session: 'vc-1', lineage: LINEAGE });
    for (const tail of ['', 'x', `${LINEAGE}&lineage=${LINEAGE}`]) assert.equal(addressed_session(`#session=vc-1&lineage=${tail}`), null);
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
        const known = asking(bridge_of_its_own(), { lineage: LINEAGE });
        assert.equal(await known.show('vc-1'), 'opened');
        assert.ok(known.opened[0]!.endsWith(`#session=vc-1&lineage=${LINEAGE}`));
    });

    test('opens one at once when the bridge does not answer, and says when the browser refused it', async () => {
        const fetch_impl = async () => Promise.reject(new TypeError('Failed to fetch'));
        assert.equal(await asking(bridge_of_its_own(), { fetch_impl, answer_ms: 60_000 }).show('vc-1'), 'opened');
        assert.equal(await asking(bridge_of_its_own(), { open: () => false }).show('vc-1'), 'blocked');
    });
});

describe('the rack page', () => {
    /** The page around the transport: a document that is shown, its own storage, and one event stream. */
    function rack(live: string[], hash = '', { bridge_up = true, saved_session = '', lineages = {} as Record<string, string>, before_list = (_nth: number): void => {} } = {}) {
        const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch, EventSource: globalThis.EventSource };
        const target = { addEventListener: () => {}, removeEventListener: () => {} };
        const heard = new Map<string, (event: { data: string }) => void>();
        const page_heard = new Map<string, () => void>();
        const location = { hash, pathname: '/index.html', search: '' };
        let up = bridge_up;
        let asked_lists = 0;
        const addresses: string[] = [];
        const late: { answer: Promise<void> | null } = { answer: null };
        const snapshot = () => ({
            sessions: live.map((session) => ({
                session, state: 'free', live: true,
                ...(lineages[session] ? { lineage: { id: lineages[session] } } : {}),
            })),
            profiles: [{ id: 'shell', label: 'SHELL', kind: 'shell', available: true }],
        });
        const bridge_origin = bridge_of_its_own();
        const store = new Map([[`tldrack:rack-focus:${bridge_origin}`, saved_session]]);
        const storage = { getItem: (key: string) => store.get(key) ?? null, setItem: (key: string, value: string) => store.set(key, value) };
        Object.assign(globalThis, {
            document: { ...target, hidden: false, visibilityState: 'visible' },
            window: {
                addEventListener: (name: string, listener: () => void) => page_heard.set(name, listener),
                removeEventListener: (name: string) => page_heard.delete(name),
                sessionStorage: storage,
                localStorage: storage,
                location,
                history: {
                    state: null,
                    replaceState: (_state: unknown, _title: string, address: string) => {
                        addresses.push(address);
                        location.hash = '';
                    },
                },
            },
            EventSource: class {
                addEventListener(name: string, listener: (event: { data: string }) => void) {
                    heard.set(name, listener);
                }
                close() {}
            },
            fetch: async (input: RequestInfo | URL) => {
                const { pathname } = new URL(String(input));
                if (!up) throw new TypeError('Failed to fetch');
                if (pathname === '/snapshot') before_list(++asked_lists);
                if (pathname === '/spawn') return Response.json({ ok: true });
                if (pathname !== '/snapshot') return new Response(null, { status: 404 });
                const answer = snapshot(); // what is live when it is asked, however late the page has it
                await late.answer;
                return Response.json(answer);
            },
        });
        let visible = false;
        let arrived = 0;
        const on_screen: (string | null)[] = [];
        const transport = create_http_transport({ host: 'focus.test', ttyd_origin: 'http://focus.test:7681', bridge_origin } as never, {
            visible: () => visible, reveal: () => { visible = true; }, arrive: () => { arrived += 1; },
        });
        let payload: RackPayload | null = null;
        transport.subscribe((next) => {
            payload = next;
            if (next.focused !== on_screen.at(-1)) on_screen.push(next.focused);
        });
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
            asked: () => payload?.asked,
            hash: () => location.hash,
            arrived: () => arrived,
            lists: () => asked_lists,
            /** Every session that the pane was on, in order. */
            on_screen,
            press: (session: string) => transport.send('select', session),
            refresh: () => transport.refresh(),
            bridge: (now_up: boolean) => { up = now_up; },
            go: (next: string) => { location.hash = next; page_heard.get('hashchange')!(); },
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

    const ended = (session: string) => ({ session, state: 'ended' });
    const settled = (page: ReturnType<typeof rack>, state: string) => until(() => page.asked()?.state === state);

    test('starts at the session its address names, past the saved one, and takes it out of the address', async () => {
        const page = rack(['vc-1', 'vc-2'], '#session=vc-2', { saved_session: 'vc-1' });
        await until(() => page.focused() === 'vc-2');
        assert.deepEqual(page.addresses, ['/index.html']);
        assert.equal(page.asked(), undefined);
        assert.deepEqual(page.on_screen.filter(Boolean), ['vc-2']);
    });

    test('opens nothing in the place of one that ended, however often the list comes, and a press goes on as usual', async () => {
        const page = rack(['vc-1', 'vc-3'], '#session=vc-2', { saved_session: 'vc-1' });
        await settled(page, 'ended');
        assert.deepEqual(page.asked(), ended('vc-2'));
        assert.equal(page.lists(), 2, 'one list without it is not enough');
        page.push();
        page.refresh();
        await until(() => page.lists() === 3);
        assert.deepEqual(page.on_screen, [null]);
        assert.equal(page.hash(), '#session=vc-2', 'a reload asks for it again');
        page.press('vc-3');
        assert.equal(page.focused(), 'vc-3');
        assert.equal(page.asked(), undefined);
        assert.equal(page.hash(), '');
    });

    test('says the same of a name that no session ever had, on a rack with no session', async () => {
        const page = rack([], '#session=never-was');
        await settled(page, 'ended');
        assert.deepEqual(page.on_screen, [null]);
    });

    test('one list without it is read again, and a session that is in the next one is opened', async () => {
        const live = ['vc-1'];
        const page = rack(live, '#session=vc-2', { before_list: (nth) => { if (nth === 2) live.push('vc-2'); } });
        await until(() => page.focused() === 'vc-2');
        assert.ok(!page.on_screen.includes('vc-1'));
    });

    test('a bridge that does not answer has not said that it ended', async () => {
        const page = rack(['vc-1', 'vc-2'], '#session=vc-2', { bridge_up: false });
        await settled(page, 'looking');
        for (let i = 0; i < 3; i++) {
            page.refresh();
            await new Promise((resolve) => setTimeout(resolve, 5));
        }
        assert.deepEqual(page.asked(), { session: 'vc-2', state: 'looking' });
        page.bridge(true);
        page.refresh();
        await until(() => page.focused() === 'vc-2');
    });

    test('what was said stays while the bridge is down and when it is back', async () => {
        const page = rack(['vc-1'], '#session=vc-2');
        await settled(page, 'ended');
        for (const up of [false, true]) {
            page.bridge(up);
            const lists = page.lists();
            page.refresh();
            await until(() => !up || page.lists() > lists);
            await new Promise((resolve) => setTimeout(resolve, 10));
            assert.deepEqual(page.asked(), ended('vc-2'));
        }
        assert.deepEqual(page.on_screen, [null]);
    });

    test('a name that is used again after that is offered, and opens by a press alone', async () => {
        const live = ['vc-1'];
        const page = rack(live, '#session=vc-2');
        await settled(page, 'ended');
        live.push('vc-2');
        page.push();
        await settled(page, 'later');
        assert.equal(page.focused(), null);
        page.press('vc-2');
        assert.equal(page.focused(), 'vc-2');
        assert.equal(page.asked(), undefined);
    });

    test('with a lineage, another session of that name is not taken for it, and the one meant is found by it', async () => {
        const live = ['vc-1', 'vc-2'];
        const lineages: Record<string, string> = { 'vc-2': OTHER_LINEAGE };
        const page = rack(live, `#session=vc-2&lineage=${LINEAGE}`, { lineages });
        await settled(page, 'later');
        assert.deepEqual(page.on_screen, [null]);
        live.push('renamed'); // it has come late, and under a new name
        lineages.renamed = LINEAGE;
        page.push();
        await until(() => page.focused() === 'renamed');
    });

    test('a second address in the same tab is followed: one that ended, one that is there, and one while the bridge is down', async () => {
        const page = rack(['vc-1', 'vc-3'], '#session=vc-1');
        await until(() => page.focused() === 'vc-1');
        page.go('#session=vc-2');
        assert.equal(page.focused(), null, 'the other terminal is gone at once');
        assert.equal(page.arrived(), 1);
        await settled(page, 'ended');
        page.go('#session=vc-3');
        await until(() => page.focused() === 'vc-3');
        assert.deepEqual(page.on_screen.filter(Boolean), ['vc-1', 'vc-3']);
        page.bridge(false);
        page.go('#session=vc-1');
        await new Promise((resolve) => setTimeout(resolve, 20));
        assert.deepEqual([page.focused(), page.asked()], [null, { session: 'vc-1', state: 'looking' }]);
        page.go('#elsewhere'); // no session: nothing to follow
        assert.equal(page.arrived(), 3);
        page.bridge(true);
        page.refresh();
        await until(() => page.focused() === 'vc-1');
    });

    test('a session that the operator starts ends it too', async () => {
        const page = rack(['a-first-row'], '#session=gone');
        await settled(page, 'ended');
        page.press_new();
        await until(() => page.focused() === 'vc-1');
        assert.equal(page.asked(), undefined);
    });
});
