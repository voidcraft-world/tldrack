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
/** What waits before `/lead/state` answers, and with what: `lead_answer` is asked when the request comes in. */
const slow: { gate: Promise<void> | null } = { gate: null };
let lead_answer: () => Response;
const snapshot = (changes: unknown = bridge.changes) => ({ sessions: [], plugins: { worktree: {} }, ...(changes ? { changes } : {}) });

beforeEach(async () => {
    page = Object.assign(new EventTarget(), { hidden: false, visibilityState: 'visible' });
    bridge.changes = { epoch: ONE, revs: {} };
    most = 0;
    slow.gate = null;
    lead_answer = () => Response.json({ runs: [] });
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
            const lead = path === '/lead/state' ? lead_answer() : null;
            await new Promise((resolve) => setImmediate(resolve));
            if (lead && slow.gate) await slow.gate;
            if (READ.includes(path)) open.set(path, open.get(path)! - 1);
            if (lead) return lead;
            if (path === '/decision-secret') return Response.json({ secret: 's' });
            if (path === '/inbox/answer') return Response.json({ ok: true, reopened: [] });
            const body = { '/snapshot': snapshot(), '/plans': { plans: [] },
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

test('a hint about the playbooks is handed to the board at once, and nothing is read for it here', async () => {
    const heard: unknown[] = [];
    transport.subscribe((payload) => heard.push(payload.playbooks_heard));
    await flush();
    took();
    heard.length = 0;
    FakeStream.last.frame('changed', { domain: 'playbooks', epoch: ONE, rev: 1 });
    assert.deepEqual(heard, [1]);
    FakeStream.last.frame('changed', { domain: 'plans', epoch: ONE, rev: 1 });
    await flush();
    assert.ok(heard.every((count) => count === 1), 'another domain is no news to the board');
    FakeStream.last.onerror?.();
    FakeStream.last.frame('snapshot', snapshot());
    assert.equal(heard.at(-1), 2, 'what a broken stream did not bring is found when it is back');
    await flush();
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

const decision = (key: string) => ({
    key, source: 'lead', session: 'lead-1', run_id: 'R7', title: key, detail: '', options: null, opened_at: 1, defer_until: null,
    deferred: false, blocking: true, assumption: null, state: 'open', steps: [],
});
const run_with = (...keys: string[]) => ({
    id: 'R7', title: 'Seven', state: 'open', lead_session: 'lead-1', lead_live: true, profile: null, plan_path: null, created_at: 1,
    steps: [], decisions: keys.map(decision),
});

/** What the page has drawn of the run's decisions, one entry for each time it moved. */
function drawn(): (string[] | null)[] {
    const seen: (string[] | null)[] = [];
    transport.subscribe(({ lead }) => {
        const now = lead?.runs[0]?.decisions.map(({ key }) => key) ?? null;
        if (JSON.stringify(now) !== JSON.stringify(seen.at(-1))) seen.push(now);
    });
    return seen;
}
const hint_lead = (rev: number, epoch = ONE): void => FakeStream.last.frame('changed', { domain: 'lead', epoch, rev });

test('a hint of a decision, its answer and a withdrawal each draw at once, and an answer the bridge gave before is never drawn over them', async () => {
    const seen = drawn();
    let rev = 0;
    for (const keys of [['D-1'], ['D-1', 'D-2'], ['D-2'], []]) {
        lead_answer = () => Response.json({ runs: [run_with(...keys)] });
        hint_lead(rev += 1);
        await flush();
    }
    assert.deepEqual(seen, [null, ['D-1'], ['D-1', 'D-2'], ['D-2'], []]);

    // The answer from before the change is still on its way when the change is told of.
    let open_gate = (): void => {};
    slow.gate = new Promise((resolve) => (open_gate = resolve));
    lead_answer = () => Response.json({ runs: [run_with('D-old')] });
    mock.timers.tick(4000);
    await flush();
    lead_answer = () => Response.json({ runs: [run_with('D-new')] });
    hint_lead(rev += 1);
    open_gate();
    await flush();
    assert.deepEqual(seen.at(-1), ['D-new']);
    assert.ok(!seen.some((keys) => keys?.includes('D-old')));
});

test('a restart, a refusal and a lost read keep the card, and only a bridge without the route takes it away', async () => {
    lead_answer = () => Response.json({ runs: [run_with('D-1')] });
    hint_lead(1);
    await flush();
    const seen = drawn();
    lead_answer = () => new Response(null, { status: 503 });
    hint_lead(1, TWO);
    await flush();
    lead_answer = () => { throw new TypeError('connection refused'); };
    hint_lead(2, TWO);
    await flush();
    assert.deepEqual(seen, [['D-1']]);
    lead_answer = () => new Response(null, { status: 404 });
    hint_lead(3, TWO);
    await flush();
    assert.deepEqual(seen, [['D-1'], null]);
});

test('a press is read back after it, also when the timer had just asked', async () => {
    let open_gate = (): void => {};
    slow.gate = new Promise((resolve) => (open_gate = resolve));
    lead_answer = () => Response.json({ runs: [run_with('D-1')] });
    mock.timers.tick(4000);
    await flush();
    const seen = drawn();
    lead_answer = () => Response.json({ runs: [run_with()] });
    transport.send('lead_decision', undefined, JSON.stringify({ verb: 'answer', key: 'D-1', kind: 'text', answer: 'This' }));
    await flush();
    open_gate();
    await flush();
    assert.deepEqual(seen, [null, []], 'the answer from before the press is not drawn after it');
});

test('a hint costs one read beside the timer, which goes on at its own pace', async () => {
    for (let second = 1; second <= 120; second += 1) {
        mock.timers.tick(1000);
        await flush();
        if (second % 30 === 1) hint_lead(second);
        await flush();
    }
    assert.equal(took().filter((path) => path === '/lead/state').length, 120 / 4 + 4);
});
