import { MAP_FEATURE_ID_RE, MAP_PROJECT_ID_RE, MAP_RECORD_ID_RE } from '@tldrack/schemas/project-map-ids.ts';
import type { MapSelection } from '@tldrack/schemas/project-map.ts';
import type { Column } from './direction.ts';
import { open_map_window, RUN_ID, RUN_KEY } from '../agent-rack/map-open.ts';

export interface MapCell {
    id: string | null;
    column: Column;
    days: number;
}

/** No project means the picker. A source locator or run name never travels in a link. */
export type MapAddress = (MapSelection | { project: null; ref: null; known_at: null }) & {
    reading?: boolean;
    pilot?: boolean;
    feature?: string;
};
export const PICK_PROJECT = { project: null, ref: null, known_at: null } as const;

function valid_address({ project, ref, known_at, reading, pilot, feature }: MapAddress): boolean {
    if (feature !== undefined && (!project || ref !== null || known_at !== null || pilot || reading || !MAP_FEATURE_ID_RE.test(feature)))
        return false;
    if (pilot && (project === null || ref !== null || known_at !== null)) return false;
    if (reading && (typeof ref !== 'string' || !ref.startsWith('result-') || known_at !== null)) return false;
    if (project === null) return ref === null && known_at === null;
    return (
        typeof project === 'string' &&
        MAP_PROJECT_ID_RE.test(project) &&
        (ref === null || (typeof ref === 'string' && MAP_RECORD_ID_RE.test(ref))) &&
        (known_at === null || (Number.isSafeInteger(known_at) && known_at >= 0))
    );
}

/** Null refuses the whole link. Never turn a bad selection into a broader read. */
export function parse_map_address(hash: string): MapAddress | null {
    if (!hash || hash === '#') return PICK_PROJECT;
    if (hash.length > 100 || !/^#[a-z0-9=&-]+$/.test(hash)) return null;
    const fields = new URLSearchParams(hash.slice(1));
    if (fields.size !== new Set(fields.keys()).size || fields.toString() !== hash.slice(1)) return null;
    for (const key of fields.keys()) {
        if (!['project', 'record', 'at', 'reading', 'pilot', 'feature'].includes(key)) return null;
    }
    const project = fields.get('project');
    const at = fields.get('at');
    if (project === null || (at !== null && !/^(0|[1-9][0-9]*)$/.test(at))) return null;
    const feature = fields.get('feature');
    const reading = fields.get('reading');
    const pilot = fields.get('pilot');
    if ((reading !== null && reading !== '1') || (pilot !== null && pilot !== '1')) return null;
    const address = {
        project,
        ref: fields.get('record'),
        known_at: at === null ? null : Number(at),
        ...(feature !== null && { feature }),
        ...(reading && { reading: true }),
        ...(pilot && { pilot: true }),
    };
    return valid_address(address) ? address : null;
}

export function map_hash(address: MapAddress): string {
    if (!valid_address(address)) throw new TypeError('Invalid project map selection');
    if (address.project === null) return '';
    const fields = new URLSearchParams({ project: address.project });
    if (address.ref !== null) fields.set('record', address.ref);
    if (address.known_at !== null) fields.set('at', String(address.known_at));
    if (address.feature) fields.set('feature', address.feature);
    if (address.reading) fields.set('reading', '1');
    if (address.pilot) fields.set('pilot', '1');
    return '#' + fields.toString();
}

export function open_map(address: MapAddress = PICK_PROJECT): boolean {
    return open_map_window(() => map_hash(address));
}

export function idea_hash(project: string, id?: string): string {
    return '#ideas/' + project + (id ? '/' + id : '');
}

/** A malformed scoped link stays in IDEAS and never widens to a project or the fix queue. */
export function idea_in_hash(hash: string) {
    const [prefix, project, id, ...extra] = hash.split('/');
    if (prefix !== '#ideas' || !MAP_PROJECT_ID_RE.test(project) || extra.length) return null;
    if (id !== undefined && (!id.startsWith('idea-') || !MAP_RECORD_ID_RE.test(id))) return null;
    return { project, id: id ?? null };
}

export function take_map_run(): string | null {
    try {
        const run = sessionStorage.getItem(RUN_KEY);
        sessionStorage.removeItem(RUN_KEY);
        return run && RUN_ID.test(run) ? run : null;
    } catch {
        return null;
    }
}
