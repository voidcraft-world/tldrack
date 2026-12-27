/**
 * The per-launch decision secret, on the page's side: what every verb that is the operator's carries.
 *
 * The bridge mints it at start and hands it only to a browser fetch (an allowed `Origin` plus `Sec-Fetch-Site`), so it is
 * fetched once per document and held in memory, never stored. A restarted bridge holds a new one: a 403 refetches it once
 * and retries once. Which verbs need it, and why it is friction and not a wall: owned by
 * `bridge/tldrack/decision_secret.py` — see the note there.
 *
 * Its own module, so a page that only presses a switch (`settings/bridge-call.ts`) does not load the coordinator's client.
 */
import { DECISION_SECRET_HEADER, decision_secret_response_schema } from '@tldrack/schemas/decision-secret.ts';

import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import type { BaseUrl, FetchImpl } from './worktree-client.ts';

const SECRET_TIMEOUT_MS = 2500;
/** 404 has one meaning here: the running bridge predates the route. */
const RESTART_BRIDGE = 'Restart the bridge: it hands out no decision secret';

/** `status` is the bridge's, 0 when no answer came: a caller that tells a dead bridge from a refusal reads it. */
export type SecretFailure = { ok: false; error: string; status?: number };
export type SecretResult = { ok: true; secret: string } | SecretFailure;

export interface DecisionSecretCache {
    get: () => Promise<SecretResult>;
    invalidate: () => void;
}

/** A failure is not cached: the next press asks again, so a bridge restarted meanwhile just works. */
export function create_decision_secret_cache(fetch_secret: () => Promise<SecretResult>): DecisionSecretCache {
    let pending: Promise<SecretResult> | null = null;
    return {
        get: () => {
            if (!pending) {
                const attempt = fetch_secret().then((result) => {
                    if (!result.ok && pending === attempt) pending = null;
                    return result;
                });
                pending = attempt;
            }
            return pending;
        },
        invalidate: () => {
            pending = null;
        },
    };
}

export async function fetch_decision_secret(
    base_url: BaseUrl,
    fetch_impl: FetchImpl = (...args) => local_fetch(...args)
): Promise<SecretResult> {
    try {
        const response = await fetch_impl(base_url('/decision-secret'), { signal: AbortSignal.timeout(SECRET_TIMEOUT_MS) });
        const { status } = response;
        if (status === 404) return { ok: false, error: RESTART_BRIDGE, status };
        if (status === 403) return { ok: false, error: 'the bridge would not hand this page the decision secret', status };
        if (!response.ok) return { ok: false, error: `decision secret: bridge responded ${status}`, status };
        const parsed = decision_secret_response_schema.safeParse(await response.json());
        return parsed.success
            ? { ok: true, secret: parsed.data.secret }
            : { ok: false, error: 'decision secret: malformed answer', status };
    } catch {
        return { ok: false, error: 'Bridge not reachable', status: 0 };
    }
}

/** One cache per bridge per document — module state IS "per document". */
const secret_caches = new Map<string, DecisionSecretCache>();

export function decision_secret_cache(base_url: BaseUrl, fetch_impl?: FetchImpl): DecisionSecretCache {
    const key = base_url('/decision-secret');
    let cache = secret_caches.get(key);
    if (!cache) {
        cache = create_decision_secret_cache(() => fetch_decision_secret(base_url, fetch_impl));
        secret_caches.set(key, cache);
    }
    return cache;
}

/** `send` with the secret; on a refusal (`refused`), refetch the secret once and send once more. */
export async function with_decision_secret<T>(
    cache: DecisionSecretCache,
    send: (secret: string) => Promise<T>,
    refused: (result: T) => boolean
): Promise<{ ok: true; result: T } | SecretFailure> {
    for (let attempt = 0; ; attempt += 1) {
        const secret = await cache.get();
        if (!secret.ok) return secret;
        const result = await send(secret.secret);
        if (attempt > 0 || !refused(result)) return { ok: true, result };
        cache.invalidate();
    }
}

export function decision_secret_headers(secret: string): Record<string, string> {
    return { [DECISION_SECRET_HEADER]: secret };
}
