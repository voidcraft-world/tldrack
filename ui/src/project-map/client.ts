import type { ZodType } from 'zod';
import {
    MAP_OPS,
    MAP_REFUSALS,
    MAP_ROUTE,
    map_error_reply_schema,
    map_reply_schemas,
    parse_map_request,
    type MapErrorReply,
    type MapRequestInput,
} from '@tldrack/schemas/project-map.ts';
import type { IdeaPress } from './idea-drafts.ts';
import { decision_secret_cache, decision_secret_headers, with_decision_secret } from '../agent-rack/decision-secret.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';

type Request =
    | Extract<
          MapRequestInput,
          {
              op:
                  | 'search'
                  | 'history'
                  | 'projects'
                  | 'runs'
                  | 'select'
                  | 'tree'
                  | 'source'
                  | 'enrolled'
                  | 'enroll'
                  | 'configure'
                  | 'reconcile';
          }
      >
    | IdeaPress;
type Reply<Op extends Request['op']> = ReturnType<(typeof map_reply_schemas)[Op]['parse']>;
const on_bridge = (path: string) => bridge_origin() + path;

// Keep only the fixed erase refusal. Never carry arbitrary server text or the current value of a refused write into an error.
export class MapFailure extends Error {
    readonly code: MapErrorReply['code'] | 'fault';
    readonly erased?: string;
    constructor(code: MapFailure['code'], reason?: MapErrorReply['reason'], error?: string) {
        super(reason ?? code);
        this.code = code;
        if (
            code === 'invalid' &&
            error &&
            /^a text in this was erased on \d{4}-\d\d-\d\d \d\d:\d\d UTC, so the map does not take it: say it without that$/.test(error)
        )
            this.erased = error;
    }
}

export function map_call<R extends Request>(request: R, signal: AbortSignal): Promise<Reply<R['op']>>;
export async function map_call(request: Request, signal: AbortSignal) {
    if (!parse_map_request(JSON.stringify(request)).success) throw new MapFailure('invalid');
    const parsed = map_reply_schemas[request.op].safeParse(await send_map(request, MAP_OPS[request.op] === 'operator', signal));
    if (!parsed.success) throw new MapFailure('fault');
    return parsed.data;
}

/** One checked request to /map. Returns the unchecked body of a 200, and throws on every refusal. `refusals`: a part whose stale revisions
 * come with something of its own reads them with its own schema. */
export async function send_map(
    request: object,
    operator: boolean,
    signal: AbortSignal,
    refusals: ZodType<Pick<MapErrorReply, 'code' | 'reason' | 'error'>> = map_error_reply_schema
): Promise<unknown> {
    const body = JSON.stringify(request);
    const send = (secret?: string) => {
        signal.throwIfAborted();
        return local_fetch(on_bridge(MAP_ROUTE), {
            method: 'POST',
            body,
            headers: { 'Content-Type': 'application/json', ...(secret && decision_secret_headers(secret)) },
            signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
            cache: 'no-store',
            redirect: 'error',
        });
    };
    let response: Response;
    if (operator) {
        const sent = await with_decision_secret(decision_secret_cache(on_bridge), send, (reply) => reply.status === 403);
        if (!sent.ok) {
            if (!sent.status) throw new Error('offline');
            throw new MapFailure(sent.status === 403 ? 'not_operator' : 'fault');
        }
        response = sent.result;
    } else response = await send();

    signal.throwIfAborted();
    if (response.status === 404 || response.status === 501) throw new MapFailure('unsupported');
    const value: unknown = await response.json().catch(() => null);
    signal.throwIfAborted();
    if (response.status !== 200) {
        const refused = refusals.safeParse(value);
        if (refused.success && MAP_REFUSALS[refused.data.code] === response.status)
            throw new MapFailure(refused.data.code, refused.data.reason, refused.data.error);
        throw new MapFailure('fault');
    }
    return value;
}
