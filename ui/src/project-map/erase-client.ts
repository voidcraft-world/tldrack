import {
    map_erase_error_schema,
    map_erase_receipt_schema,
    map_erase_text_request_schema,
    map_preview_erase_reply_schema,
    map_preview_erase_request_schema,
    type MapEraseRequest,
} from '@tldrack/schemas/map-erase.ts';
import { MapFailure, send_map } from './client.ts';

export type ErasePress = Extract<MapEraseRequest, { op: 'erase_text' }>;
export type Target = Omit<Extract<MapEraseRequest, { op: 'preview_erase' }>, 'op'>;

export async function preview_erase(target: Target, signal: AbortSignal) {
    const request = map_preview_erase_request_schema.parse({ op: 'preview_erase', ...target });
    const reply = map_preview_erase_reply_schema.parse(await send_map(request, true, signal, map_erase_error_schema));
    const own = target.part?.startsWith('case-') ? target.part : target.ref;
    if (reply.project.id !== target.project || !reply.things.some((thing) => thing.own && thing.ref === own)) throw new MapFailure('fault');
    return reply;
}

export async function erase_text(press: ErasePress, signal: AbortSignal) {
    const request = map_erase_text_request_schema.parse(press);
    const receipt = map_erase_receipt_schema.parse(await send_map(request, true, signal, map_erase_error_schema));
    if (receipt.project !== request.project) throw new MapFailure('fault');
    return receipt;
}
