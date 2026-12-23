/**
 * A scripted bridge under one of the rack's switched sections (`findings-client.ts`, `lessons-client.ts`): every request
 * waits until the test answers it, so a reply can land after a fold, another filter, a hidden page or the switch going off.
 */
import { afterEach } from 'node:test';
import assert from 'node:assert/strict';

import { FEATURE_SWITCH_POLL_MS } from '../src/agent-rack/feature-switch.ts';
import type { SectionOwner, SectionOwnerDeps } from '../src/agent-rack/switched-section.ts';
import type { FetchImpl } from '../src/agent-rack/worktree-client.ts';

export interface Request {
    path: string;
    query: Record<string, string>;
    init: RequestInit | undefined;
    release: (response: Response | Promise<Response>) => void;
}

export async function settle(): Promise<void> {
    for (let i = 0; i < 8; i++) await new Promise((resolve) => setImmediate(resolve));
}

const cleanups: Array<() => void> = [];
afterEach(() => {
    for (const cleanup of cleanups.splice(0)) cleanup();
});

let bridges = 0;

/** The owner over a scripted bridge, its switch (`feature`) still unread. */
export function section_rack<View>(feature: string, create_owner: (deps: SectionOwnerDeps) => SectionOwner<View>) {
    const saved = { document: globalThis.document, window: globalThis.window };
    let shown: (() => void) | null = null;
    const page_state = {
        hidden: false,
        addEventListener: (_: string, listener: () => void) => {
            shown = listener;
        },
        removeEventListener: () => {
            shown = null;
        },
    };
    Object.assign(globalThis, { document: page_state, window: { addEventListener: () => {}, removeEventListener: () => {} } });

    // The decision secret is cached per bridge per document, so each test has a bridge of its own.
    const bridge = `http://rack-${++bridges}.test:7682`;
    const log: Request[] = [];
    const waiting: Request[] = [];
    const timers = new Map<number, { fn: () => void; ms: number }>();
    const state = { changes: 0, timer: 0 };
    const fetch_impl: FetchImpl = (input, init) =>
        new Promise((release) => {
            const url = new URL(String(input));
            const request = { path: url.pathname, query: Object.fromEntries(url.searchParams), init, release };
            log.push(request);
            waiting.push(request);
        });
    const owner = create_owner({
        base_url: (path) => `${bridge}${path}`,
        fetch_impl,
        on_change: () => {
            state.changes += 1;
        },
        set_interval: (fn, ms) => {
            timers.set(++state.timer, { fn, ms });
            return state.timer as unknown as ReturnType<typeof setInterval>;
        },
        clear_interval: (handle) => {
            timers.delete(handle as unknown as number);
        },
    });
    cleanups.push(() => {
        owner.dispose();
        Object.assign(globalThis, saved);
    });

    function take(path: string, match: Record<string, string> = {}): Request {
        const at = waiting.findIndex((one) => one.path === path && Object.entries(match).every(([name, value]) => one.query[name] === value));
        assert.notEqual(at, -1, `${path} ${JSON.stringify(match)} is waiting among ${waiting.map((one) => one.path).join(' ')}`);
        return waiting.splice(at, 1)[0]!;
    }
    const json = (body: unknown, status: number) => new Response(JSON.stringify(body), { status });
    async function answer(path: string, body: unknown, status = 200, match?: Record<string, string>): Promise<Request> {
        const request = take(path, match);
        request.release(json(body, status));
        await settle();
        return request;
    }
    async function fail(path: string): Promise<void> {
        take(path).release(Promise.reject(new TypeError('Failed to fetch')));
        await settle();
    }
    const switch_reply = (on: boolean) => ({ features: [{ key: feature, on }], error: null });
    return {
        owner,
        log,
        waiting,
        state,
        answer,
        fail,
        page: page_state,
        view: (): View => {
            const view = owner.view();
            assert.ok(view, 'the switch is on');
            return view;
        },
        act: async (command: object) => {
            owner.act(JSON.stringify(command));
            await settle();
        },
        /** One tick of the section's timer. */
        poll: async () => {
            for (const { fn, ms } of Array.from(timers.values())) if (ms !== FEATURE_SWITCH_POLL_MS) fn();
            await settle();
        },
        paces: () => [...timers.values()].map(({ ms }) => ms).filter((ms) => ms !== FEATURE_SWITCH_POLL_MS),
        turn: async (on: boolean) => {
            if (!waiting.some((one) => one.path === '/features')) for (const { fn, ms } of Array.from(timers.values())) if (ms === FEATURE_SWITCH_POLL_MS) fn();
            await answer('/features', switch_reply(on));
        },
        come_back: async () => {
            page_state.hidden = false;
            shown?.();
            await settle();
        },
        paths: (from = 0) => log.slice(from).map((one) => one.path),
    };
}
