/**
 * The `changed` hints at the transport the page really runs (`rack-http-transport.ts`): which reads they start, against a
 * fake bridge on a fake clock. What a hint promises: owned by `bridge/tldrack/events.py` `ChangeHints` — see the note there.
 */
import { afterEach, beforeEach, mock, test } from 'node:test';
import assert from 'node:assert/strict';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';

/** Not loopback, so `local_fetch` hands every request straight to `fetch` with no access gate. */
const BRIDGE = 'http://rack.test:7682';
const ONE = '0123456789abcdef';
const TWO = 'fedcba9876543210';
const STATE = '/plugin/worktree/state';
const READ = ['/lead/state', '/plans', STATE];

class FakeStream {
    static last: FakeStream;
    onopen: (() => void) | null = null;
    onerror: (() => void) | null = null;
    readyState = 1;
    private readonly heard = new Map<string, (event: { data: string }) => void>();
    constructor() {
        FakeStream.last = this;
    }
    addEventListener(name: string, listener: (event: { data: string }) => void): void {
        this.heard.set(name, listener);
    }
    close(): void {}
    frame(event: string, data: unknown): void {
        this.heard.get(event)?.({ data: JSON.stringify(data) });
    }
}

const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch, EventSource: globalThis.EventSource };
const bridge = { changes: undefined as unknown };
const sent: string[] = [];
const open = new Map<string, number>();
let most = 0;
let page: EventTarget & { hidden: boolean };
let transport: ReturnType<typeof create_http_transport>;

async function flush(): Promise<void> {
    for (let i = 0; i < 8; i++) await new Promise((resolve) => setImmediate(resolve));
}

/** Which of the hinted routes were read since the last look. */
const took = (): string[] => sent.splice(0).filter((path) => READ.includes(path)).sort();
const snapshot = (changes: unknown = bridge.changes) => ({ sessions: [], plugins: { worktree: {} }, ...(changes ? { changes } : {}) });

beforeEach(async () => {
    page = Object.assign(new EventTarget(), { hidden: false, visibilityState: 'visible' });
    bridge.changes = { epoch: ONE, revs: {} };
    most = 0;
    Object.assign(globalThis, {
        document: page,
        window: new EventTarget(),
        EventSource: FakeStream,
        fetch: async (input: RequestInfo | URL) => {
            const path = new URL(String(input)).pathname;
            sent.push(path);
            if (READ.includes(path)) {
                open.set(path, (open.get(path) ?? 0) + 1);
                most = Math.max(most, open.get(path)!);
            }
            await new Promise((resolve) => setImmediate(resolve));
            if (READ.includes(path)) open.set(path, open.get(path)! - 1);
            const body = { '/snapshot': snapshot(), '/plans': { plans: [] }, '/lead/state': { runs: [] },
                [STATE]: { worktrees: [], root: '/w', base: 'main' } }[path];
            return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404 });
        },
    });
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: 1_788_700_000_000 });
    transport = create_http_transport({ ttyd_origin: 'http://rack.test:7681', bridge_origin: BRIDGE });
    await flush();
    FakeStream.last.onopen?.();
    FakeStream.last.frame('snapshot', snapshot());
    await flush();
    took();
});

afterEach(() => {
    transport.dispose();
    mock.timers.reset();
    Object.assign(globalThis, saved);
});

test('a hint reads its own route at once, and one that nobody reads for starts nothing', async () => {
    FakeStream.last.frame('changed', { domain: 'plans', epoch: ONE, rev: 1 });
    await flush();
    assert.deepEqual(took(), ['/plans']);
    FakeStream.last.frame('changed', { domain: 'worktree', epoch: ONE, rev: 1 });
    await flush();
    assert.deepEqual(took(), [STATE]);
    FakeStream.last.frame('changed', { domain: 'playbooks', epoch: ONE, rev: 1 });
    FakeStream.last.frame('changed', { domain: 'plans', epoch: ONE, rev: 1 });
    FakeStream.last.frame('changed', { domain: 'worktree', epoch: ONE, rev: 1 });
    await flush();
    assert.deepEqual(took(), []);
});

test('fifty hints are two reads of a domain, one after the other', async () => {
    for (let rev = 1; rev <= 50; rev += 1) FakeStream.last.frame('changed', { domain: 'lead', epoch: ONE, rev });
    await flush();
    assert.deepEqual(took(), ['/lead/state', '/lead/state']);
    assert.equal(most, 1);
});

test('a bridge that restarted under the page is read again with the first frame of its stream', async () => {
    FakeStream.last.onerror?.();
    FakeStream.last.onopen?.();
    FakeStream.last.frame('snapshot', snapshot({ epoch: TWO, revs: {} }));
    await flush();
    assert.deepEqual(took(), READ);
});

test('so is an older bridge, which sends no counts', async () => {
    bridge.changes = undefined;
    FakeStream.last.frame('snapshot', snapshot(undefined));
    await flush();
    took();
    FakeStream.last.onerror?.();
    FakeStream.last.onopen?.();
    FakeStream.last.frame('snapshot', snapshot(undefined));
    await flush();
    assert.deepEqual(took(), READ);
});

test('a hidden page reads nothing for a hint, and everything the moment it is looked at', async () => {
    page.hidden = true;
    FakeStream.last.frame('changed', { domain: 'plans', epoch: ONE, rev: 1 });
    await flush();
    assert.deepEqual(took(), []);
    page.hidden = false;
    page.dispatchEvent(new Event('visibilitychange'));
    await flush();
    assert.deepEqual(took(), READ);
});

test('without one hint each route is polled at the pace it had', async () => {
    for (let second = 0; second < 40; second += 1) {
        mock.timers.tick(1000);
        await flush();
    }
    const reads = took();
    for (const path of READ) {
        const each = path === STATE ? 5 : 4;
        assert.equal(reads.filter((one) => one === path).length, 40 / each, `${path} each ${each} s`);
    }
    assert.equal(most, 1);
});

test('while the bridge counts the plans they are asked for once a minute, and a lost hint costs one poll of the rack', async () => {
    bridge.changes = { epoch: ONE, revs: { plans: 0 } };
    FakeStream.last.frame('snapshot', snapshot());
    await flush();
    took();
    const pass = async (seconds: number) => {
        for (let second = 0; second < seconds; second += 1) {
            mock.timers.tick(1000);
            await flush();
        }
        const reads = took();
        return [reads.filter((path) => path === '/plans').length, reads.filter((path) => path === '/lead/state').length];
    };
    const [plans, lead] = await pass(120);
    assert.equal(lead, 30, 'a domain that is not counted keeps its pace');
    assert.equal(plans, 2);
    bridge.changes = { epoch: ONE, revs: { plans: 1 } };
    assert.equal((await pass(3))[0], 1, 'the next `/snapshot` finds it');
    bridge.changes = { epoch: ONE, revs: {} };
    assert.ok((await pass(40))[0]! >= 9, 'and a bridge that stops counting is polled again');
});
