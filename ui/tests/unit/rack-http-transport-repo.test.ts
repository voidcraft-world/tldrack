/**
 * The REPO view costs nothing while it is closed, held at the transport the page really runs
 * (`rack-http-transport.ts`), not at the owner alone: every poller the page starts is running, on
 * a fake clock, against a fake bridge, and the test asks which of their requests and timers belong
 * to the REPO owner (`repo-owner.ts` rule 1).
 *
 * Attribution is by call stack. Every request the owner makes passes through the fetch it binds to
 * one opening (`bound_fetch` in `repo-owner.ts`), and every timer it holds is the harbor poller's
 * (`harbor-service.ts`), so a request or a timer whose stack names neither file is the rack's own.
 * The `open` half of each test proves the attribution sees the owner when it does run.
 */
import test, { mock } from 'node:test';
import assert from 'node:assert/strict';
import { create_http_transport, type RemoteRackTransport } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';
import { NOT_A_REPOSITORY, not_a_repository_document } from '../fixtures/not-a-repository.ts';

const NOW_MS = 1_788_700_000_000;
const MINUTE = 60_000;
/** Not loopback, so `local_fetch` hands every request straight to `fetch` with no access gate. */
const BRIDGE = 'http://rack.test:7682';
/** The files a REPO request or timer is made in (the header). */
const REPO_FILES = ['repo-owner.ts', 'harbor-service.ts'];
/** The routes only the REPO view reads or writes. The rack's own worktree poller reads `/state` and `/repos`. */
const REPO_ONLY_ROUTES = [
    '/plugin/worktree/branches', '/plugin/coordinator/live', '/plugin/worktree/fetch', '/plugin/worktree/delete-branch',
    '/plugin/worktree/remove', '/plugin/worktree/prune-worktrees', '/plugin/worktree/restore-archived',
];

interface Sent {
    method: string;
    path: string;
    by_repo: boolean;
}

const stack = (): string => new Error().stack ?? '';
const by_repo = (trace: string): boolean => REPO_FILES.some((file) => trace.includes(file));

/** The page around the transport: a document that is shown, no storage, no EventSource. */
function install_page(): () => void {
    const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch };
    const target = { addEventListener: () => {}, removeEventListener: () => {} };
    Object.assign(globalThis, {
        document: { ...target, hidden: false, visibilityState: 'visible' },
        window: { ...target },
    });
    return () => Object.assign(globalThis, saved);
}

/** A bridge whose worktree plugin runs in a directory that is not a git repository. */
function install_bridge(): Sent[] {
    const log: Sent[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(String(input));
        log.push({ method: init?.method ?? 'GET', path: url.pathname, by_repo: by_repo(stack()) });
        const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
        // The page asks only a plugin the snapshot lists (`plugin-poller.ts` `mounted_plugin_fetch`).
        if (url.pathname === '/snapshot') return json({ sessions: [], plugins: { worktree: {}, coordinator: {} } });
        if (url.pathname === '/plugin/worktree/branches') return json(not_a_repository_document(Date.now() / 1000));
        if (url.pathname === '/plugin/coordinator/live') return json({ agents: [] });
        if (url.pathname === '/plugin/worktree/repos') {
            return json({
                repos: [{ key: 'notes-5e6f', label: 'notes', path: '~/notes', default: true }],
                default: 'notes-5e6f',
                skipped: [{ entry: '~/notes', reason: 'not a git checkout' }],
            });
        }
        return new Response('{}', { status: 404 });
    }) as typeof fetch;
    return log;
}

/** Every live timer, with the stack that made it. Wraps the mocked timers, so the clock stays fake. */
function track_timers(): { repo_timers: () => number; restore: () => void } {
    const live = new Map<unknown, string>();
    const saved = {
        setInterval: globalThis.setInterval, clearInterval: globalThis.clearInterval,
        setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout,
    };
    Object.assign(globalThis, {
        setInterval: (fn: () => void, ms?: number) => {
            const handle = saved.setInterval(fn, ms);
            live.set(handle, stack());
            return handle;
        },
        clearInterval: (handle: unknown) => {
            live.delete(handle);
            saved.clearInterval(handle as never);
        },
        setTimeout: (fn: (...args: unknown[]) => void, ms?: number, ...args: unknown[]) => {
            const handle: unknown = saved.setTimeout(() => {
                live.delete(handle);
                fn(...args);
            }, ms);
            live.set(handle, stack());
            return handle;
        },
        clearTimeout: (handle: unknown) => {
            live.delete(handle);
            saved.clearTimeout(handle as never);
        },
    });
    return {
        repo_timers: () => [...live.values()].filter(by_repo).length,
        restore: () => Object.assign(globalThis, saved),
    };
}

/** Let every request in flight answer: `setImmediate` is not mocked. */
async function flush(): Promise<void> {
    for (let i = 0; i < 8; i++) await new Promise((resolve) => setImmediate(resolve));
}

/** `ms` of the fake clock, a second at a time, answering every request each second. */
async function run_for(ms: number): Promise<void> {
    for (let elapsed = 0; elapsed < ms; elapsed += 1000) {
        mock.timers.tick(1000);
        await flush();
    }
}

interface Rig {
    transport: RemoteRackTransport;
    log: Sent[];
    payloads: RackPayload[];
    repo_timers: () => number;
    repo_requests: (from?: number) => Sent[];
    repo_routes: (from?: number) => Sent[];
}

async function with_rack(body: (rig: Rig) => Promise<void>): Promise<void> {
    Error.stackTraceLimit = 64;
    const restore_page = install_page();
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: NOW_MS });
    const timers = track_timers();
    const log = install_bridge();
    const transport = create_http_transport({ ttyd_origin: 'http://rack.test:7681', bridge_origin: BRIDGE });
    const payloads: RackPayload[] = [];
    transport.subscribe((payload) => payloads.push(payload));
    try {
        await body({
            transport,
            log,
            payloads,
            repo_timers: timers.repo_timers,
            repo_requests: (from = 0) => log.slice(from).filter((sent) => sent.by_repo),
            repo_routes: (from = 0) => log.slice(from).filter((sent) => REPO_ONLY_ROUTES.includes(sent.path)),
        });
    } finally {
        transport.dispose();
        timers.restore();
        mock.timers.reset();
        restore_page();
    }
}

const press = (rig: Rig, verb: Record<string, unknown>) => rig.transport.send('repo', undefined, JSON.stringify(verb));

test('closed, the REPO view asks the bridge nothing and holds no timer; open polls, close stops it', async () => {
    await with_rack(async (rig) => {
        await run_for(10 * MINUTE);
        assert.ok(rig.log.some((sent) => sent.path === '/snapshot'), 'the rack itself polled: the clock ran');
        assert.deepEqual(rig.repo_requests(), [], 'not one request from the REPO owner in ten closed minutes');
        assert.deepEqual(rig.repo_routes(), [], 'not one request to a REPO route from anything');
        assert.equal(rig.repo_timers(), 0, 'not one timer of the REPO owner');

        press(rig, { verb: 'open' });
        await flush();
        assert.ok(rig.repo_requests().some((sent) => sent.path === '/plugin/worktree/branches'), 'open asks /branches');
        assert.ok(rig.repo_timers() > 0, 'open holds the harbor poller');
        const slot = rig.payloads.at(-1)?.repo;
        assert.equal(slot?.open, true);
        assert.equal(slot?.view?.status, 'error', 'the non-repository document reaches the view');
        assert.equal(slot?.view?.error, NOT_A_REPOSITORY);

        press(rig, { verb: 'close' });
        await flush();
        const mark = rig.log.length;
        await run_for(10 * MINUTE);
        assert.ok(rig.log.length > mark, 'the rack kept polling');
        assert.deepEqual(rig.repo_requests(mark), [], 'not one REPO request after close');
        assert.deepEqual(rig.repo_routes(mark), []);
        assert.equal(rig.repo_timers(), 0, 'close dropped every REPO timer');
        assert.deepEqual(rig.payloads.at(-1)?.repo, { open: false, view: null });
    });
});

test('after dispose, an open view stops for good, and a later open does nothing', async () => {
    await with_rack(async (rig) => {
        press(rig, { verb: 'open' });
        await flush();
        assert.ok(rig.repo_timers() > 0);

        rig.transport.dispose();
        const mark = rig.log.length;
        assert.equal(rig.repo_timers(), 0, 'dispose dropped every REPO timer');
        press(rig, { verb: 'open' });
        await run_for(10 * MINUTE);
        assert.deepEqual(rig.repo_requests(mark), [], 'not one REPO request after dispose');
        assert.deepEqual(rig.repo_routes(mark), []);
        assert.equal(rig.repo_timers(), 0);
    });
});
