import type { z } from 'zod';
import { map_trial_any_request_schema, map_trial_reply_schemas, type MapTrialRequest } from '@tldrack/schemas/map-trial.ts';
import { MapFailure, send_map } from './client.ts';

type Reply<R extends MapTrialRequest> = z.output<(typeof map_trial_reply_schemas)[R['op']]>;

export async function pilot_call<R extends MapTrialRequest>(request: R, signal: AbortSignal): Promise<Reply<R>> {
    if (!map_trial_any_request_schema.safeParse(request).success) throw new MapFailure('invalid');
    const parsed = map_trial_reply_schemas[request.op].safeParse(await send_map(request, true, signal));
    if (!parsed.success) throw new MapFailure('fault');
    const value = parsed.data;
    if ('project' in value && value.project.id !== request.project) throw new MapFailure('fault');
    if ('begun' in value && 'begun' in request && request.op !== 'begin_trial' && value.begun !== request.begun)
        throw new MapFailure('fault');
    if ('case' in value && (request.op !== 'record_exposure' || value.case !== request.case)) throw new MapFailure('fault');
    if ('record' in value && (request.op !== 'rate_result' || value.record !== request.record)) throw new MapFailure('fault');
    return value as Reply<R>;
}
