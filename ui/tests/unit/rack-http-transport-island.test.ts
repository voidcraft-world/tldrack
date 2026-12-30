/**
 * A new worktree's launch, from the press to the pane on its session, at the transport the page really runs
 * (`rack-http-transport.ts`): a fake bridge on a fake clock, whose create a test walks step by step and whose answers it
 * can hold. When a launch may land: owned by `worktree-client.ts` `create_island_focus` — see the note there.
 */
import { afterEach, beforeEach, mock, test } from 'node:test';
import assert from 'node:assert/strict';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import { pane_arg } from '../../src/engine/terminal/rack-view.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';

/** Not loopback, so `local_fetch` hands every request straight to `fetch` with no access gate. */
const BRIDGE = 'http://rack.test:7682';
const [SNAPSHOT, STATE, CREATE] = ['/snapshot', '/plugin/worktree/state', '/plugin/worktree/create'];
const EPOCH = '0123456789abcdef';
const NEW = 'wt-new';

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

type Step = 'worktree' | 'bootstrap' | 'session' | 'prompt' | 'done' | 'error' | null;
const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch, EventSource: globalThis.EventSource };
/** `step`: where the create is. `up`: tmux has its session. */
let world: { step: Step; up: boolean };
/** The routes whose answers wait, each with those that do. What an answer says is what was so when it was ASKED. */
let held: Map<string, (() => void)[]>;
let asked: string[];
let rev: number;
let page: EventTarget & { hidden: boolean };
let transport: ReturnType<typeof create_http_transport>;
let seen: RackPayload[];

async function flush(): Promise<void> {
    for (let i = 0; i < 12; i++) await new Promise((resolve) => setImmediate(resolve));
}

function answer_of(path: string): unknown {
    const row = (session: string) => ({ session, state: 'free', live: true });
    if (path === SNAPSHOT) return { sessions: ['a-home', 'b-other', ...(world.up ? [NEW] : [])].map(row), plugins: { worktree: {} }, changes: { epoch: EPOCH, revs: {} } };
    if (path === CREATE) return { status: 'creating', session: NEW, branch: 'new' };
    if (path !== STATE) return null;
    const job = world.step === 'error' ? { create_status: 'error', create_step: 'session', create_error: 'no server running' }
        : world.step === 'done' ? {} : { create_status: 'creating', create_step: world.step };
    return { worktrees: world.step ? [{ branch: 'new', path: '/w/new', session: NEW, ...job }] : [], root: '/w', base: 'main' };
}

const hold = (path: string): void => void held.set(path, []);
async function release(path: string): Promise<void> {
    const waiting = held.get(path) ?? [];
    held.delete(path);
    for (const go of waiting) go();
    await flush();
}
/** The create moves on. The real one hints at `prompt`, `done` and `error` alone. */
async function advance(step: Step, hinted = step === 'prompt' || step === 'done' || step === 'error'): Promise<void> {
    world = { step, up: world.up || step === 'prompt' || step === 'done' };
    if (hinted) hint();
    await flush();
}
const hint = (): void => FakeStream.last.frame('changed', { domain: 'worktree', epoch: EPOCH, rev: (rev += 1) });
async function seconds(count: number): Promise<void> {
    for (let second = 0; second < count; second += 1) {
        mock.timers.tick(1000);
        await flush();
    }
}
async function press(): Promise<void> {
    world.step = 'worktree'; // the claim is taken before `/create` answers
    transport.send('worktree', undefined, JSON.stringify({ branch: 'new' }));
    await flush();
}
const focused = (): string | null => seen.at(-1)!.focused;
/** Every pane the page was pointed at, in order, as the address the terminal's frame gets. */
const panes = (): string[] => seen.map((one) => (one.focused ? pane_arg(one.focused, one.worktrees, new Set(one.attach_only)) : ''))
    .filter((arg, index, all) => arg !== all[index - 1]);

beforeEach(async () => {
    page = Object.assign(new EventTarget(), { hidden: false, visibilityState: 'visible' });
    [world, held, asked, rev, seen] = [{ step: null, up: false }, new Map(), [], 0, []];
    Object.assign(globalThis, {
        document: page,
        window: new EventTarget(),
        EventSource: FakeStream,
        fetch: async (input: RequestInfo | URL) => {
            const path = new URL(String(input)).pathname;
            asked.push(path);
            const body = JSON.stringify(answer_of(path));
            if (held.has(path)) await new Promise<void>((go) => held.get(path)!.push(go));
            return new Response(body, { status: body === 'null' ? 404 : path === CREATE ? 202 : 200 });
        },
    });
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: 1_788_700_000_000 });
    transport = create_http_transport({ ttyd_origin: 'http://rack.test:7681', bridge_origin: BRIDGE });
    transport.subscribe((payload) => seen.push(payload));
    await flush();
    FakeStream.last.onopen?.();
    await flush();
    assert.equal(focused(), 'a-home');
    [seen, asked] = [[], []];
});

afterEach(() => {
    transport.dispose();
    mock.timers.reset();
    Object.assign(globalThis, saved);
});

for (const slow of ['worktree', 'bootstrap', 'session'] as const) {
    test(`a slow ${slow} step: the pane waits for it, and turns with the hint, not with a poll`, async () => {
        await press();
        await advance(slow);
        await seconds(7);
        assert.equal(focused(), 'a-home');
        assert.ok(seen.at(-1)!.sessions.some(({ session }) => session === NEW), 'the row is drawn while it builds');
        await advance('done');
        assert.deepEqual(panes(), ['a-home', `attach:${NEW}`], 'no second passed since the hint');
    });
}

for (const [slow, quick] of [[SNAPSHOT, STATE], [STATE, SNAPSHOT]] as const) {
    test(`a slow ${slow}: both were asked at the hint, and the pane turns with the later answer`, async () => {
        await press();
        asked = [];
        hold(slow);
        await advance('done');
        assert.deepEqual([slow, quick].map((path) => asked.filter((one) => one === path).length), [1, 1]);
        assert.equal(focused(), 'a-home');
        await release(slow);
        assert.deepEqual(panes(), ['a-home', `attach:${NEW}`]);
    });
}

test('a rack answer from before the session never costs the new pane its focus', async () => {
    await press();
    hold(SNAPSHOT);
    transport.refresh(); // asked now, so without the session
    await flush();
    await advance('done');
    assert.equal(focused(), 'a-home', 'the optimistic row is no proof');
    await release(SNAPSHOT);
    assert.deepEqual(panes(), ['a-home', `attach:${NEW}`], 'one more was asked, and nothing turned the pane back');
});

test('with a first task the pane turns before the typing, and the later hints change nothing', async () => {
    await press();
    await advance('prompt');
    assert.equal(focused(), NEW);
    transport.send('select', 'b-other');
    await flush();
    hint();
    await advance('done');
    await seconds(6);
    assert.deepEqual(panes(), ['a-home', `attach:${NEW}`, 'b-other']);
});

test('a row picked while the tree builds keeps the pane', async () => {
    await press();
    transport.send('select', 'b-other');
    await advance('done');
    await seconds(6);
    assert.equal(focused(), 'b-other');
});

test('so does a row picked before /create answered', async () => {
    hold(CREATE);
    await press();
    transport.send('select', 'b-other');
    await release(CREATE);
    await advance('done');
    await seconds(6);
    assert.equal(focused(), 'b-other');
});

test('a create that ended before the page heard its 202 still lands at once', async () => {
    hold(CREATE);
    await press();
    await advance('done');
    await release(CREATE);
    assert.deepEqual(panes(), ['a-home', `attach:${NEW}`]);
});

test('a failed create shows why at once, and the pane never moves, also when the name comes up later', async () => {
    await press();
    await advance('error');
    assert.equal(seen.at(-1)!.worktrees?.[0]?.create_error, 'no server running');
    world = { step: 'done', up: true };
    hint();
    await seconds(6);
    assert.deepEqual(panes(), ['a-home']);
});

test('an older bridge, which hints nothing, lands on the next one-second poll', async () => {
    await press();
    await advance('session');
    await seconds(1);
    await advance('done', false);
    assert.equal(focused(), 'a-home');
    await seconds(1);
    assert.deepEqual(panes(), ['a-home', `attach:${NEW}`]);
});

test('a page nobody looks at still lands its launch', async () => {
    await press();
    page.hidden = true;
    await advance('done');
    assert.equal(focused(), NEW);
});

test('without a waiting launch a hint asks for no /snapshot', async () => {
    hint();
    await flush();
    assert.deepEqual(asked, [STATE]);
});
