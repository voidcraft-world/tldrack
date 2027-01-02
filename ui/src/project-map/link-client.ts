import { new_press } from '../utils/new-press.ts';
import {
    map_correction_reply_schema,
    map_correction_schema,
    map_links_reply_schema,
    map_links_request_schema,
    type MapCorrection,
    type MapLink,
} from '@tldrack/schemas/map-links.ts';
import { MapFailure, send_map } from './client.ts';

export async function inspect_links(project: string, record: string, dismissed: boolean, signal: AbortSignal) {
    const request = map_links_request_schema.safeParse({ op: 'links', project, record, dismissed });
    if (!request.success) throw new MapFailure('invalid');
    const reply = map_links_reply_schema.safeParse(await send_map(request.data, true, signal));
    if (!reply.success || reply.data.project !== project || reply.data.record !== record) throw new MapFailure('fault');
    if (reply.data.links.some(({ standing }) => dismissed !== (standing === 'hidden' || standing === 'rejected')))
        throw new MapFailure('fault');
    return reply.data;
}

export async function correct_link(
    project: string,
    record: string,
    row: Pick<MapLink, 'link' | 'event'>,
    action: MapCorrection['action'],
    signal: AbortSignal
) {
    const request = map_correction_schema.safeParse({
        op: 'correct_link',
        project,
        record,
        link: row.link,
        action,
        if_event: row.event,
        press: new_press(),
    });
    if (!request.success) throw new MapFailure('invalid');
    const reply = map_correction_reply_schema.safeParse(await send_map(request.data, true, signal));
    if (!reply.success || reply.data.event <= row.event) throw new MapFailure('fault');
    return reply.data.event;
}
