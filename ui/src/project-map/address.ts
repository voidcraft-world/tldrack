import { MAP_PROJECT_ID_RE, MAP_RECORD_ID_RE } from '@tldrack/schemas/project-map-ids.ts';
import type { MapSelection } from '@tldrack/schemas/project-map.ts';
import { MAP_PAGE } from '../config/pages.ts';

/** No project means the picker. A source locator or run name never travels in a link. */
export type MapAddress = MapSelection | { project: null; ref: null; known_at: null };
export const PICK_PROJECT = { project: null, ref: null, known_at: null } as const;

function valid_address({ project, ref, known_at }: MapAddress): boolean {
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
        if (!['project', 'record', 'at'].includes(key)) return null;
    }
    const project = fields.get('project');
    const at = fields.get('at');
    if (project === null || (at !== null && !/^(0|[1-9][0-9]*)$/.test(at))) return null;
    const address = { project, ref: fields.get('record'), known_at: at === null ? null : Number(at) };
    return valid_address(address) ? address : null;
}

export function map_hash(address: MapAddress): string {
    if (!valid_address(address)) throw new TypeError('Invalid project map selection');
    if (address.project === null) return '';
    const fields = new URLSearchParams({ project: address.project });
    if (address.ref !== null) fields.set('record', address.ref);
    if (address.known_at !== null) fields.set('at', String(address.known_at));
    return '#' + fields.toString();
}

/** Call during the press. On failure the launcher keeps focus and can offer a retry. */
export function open_map(address: MapAddress = PICK_PROJECT): boolean {
    try {
        const url = new URL(MAP_PAGE, window.location.href);
        url.hash = map_hash(address);
        const target = window.open(url.href, 'tldrack-project-map');
        if (!target || target.closed) return false;
        // A reused window may have left this origin. Reading its location then throws.
        if (target.location.href !== 'about:blank' && target.location.origin !== url.origin) return false;
        target.focus();
        return true;
    } catch {
        return false;
    }
}
