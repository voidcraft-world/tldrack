import { pack_rooms, type OfficeAgent, type OfficeLayout, type OfficeRoom } from './agent-office-logic.ts';

export type Gesture = 'read' | 'write' | 'shell' | 'tests' | 'think' | 'alert' | 'background' | 'rest';

/** Does a face with this gesture hover and act? A parked one stands on its island, and an alert one only hops. */
export function drifts(gesture: Gesture): boolean {
    return gesture !== 'rest' && gesture !== 'alert';
}

/** The bridge supplies the category. Never interpret a command, a path or the label as a tool. */
export function activity_gesture(agent: OfficeAgent): Gesture {
    if (agent.pose === 'waiting') return 'alert';
    if (agent.state === 'background') return 'background';
    if (agent.pose === 'idle') return 'rest';
    if (agent.screen === 'TEST') return 'tests';
    switch (agent.tool) {
        case 'Read':
        case 'Grep':
        case 'Glob':
        case 'WebFetch':
        case 'WebSearch':
            return 'read';
        case 'Edit':
        case 'MultiEdit':
        case 'Write':
        case 'NotebookEdit':
        case 'apply_patch':
            return 'write';
        case 'Bash':
        case 'exec_command':
        case 'shell_command':
            return 'shell';
        default:
            return 'think';
    }
}

export const TILE_RADIUS = 2.48;
export { FACE_HEIGHT } from './office-dimensions.ts';
export const SIGN_SPACE = 2.1;

/** Point-up hexagons share edges. Centre the last row on the nearest valid half-step
 * so a partly filled island ends at its last occupant. Status changes keep every slot. */
function island(draft: OfficeRoom) {
    const desks = draft.desks
        .slice()
        .sort((a, b) => Number(b.agent.lead) - Number(a.agent.lead) || a.agent.session.localeCompare(b.agent.session));
    const columns = Math.ceil(Math.sqrt(desks.length));
    const pitch = TILE_RADIUS * Math.sqrt(3);
    const cells = desks.map(({ agent }, i) => {
        const row = Math.floor(i / columns);
        const count = Math.min(columns, desks.length - row * columns);
        const offset = Math.floor((columns - count) / 2) + (row % 2) / 2;
        return { agent, x: pitch * ((i % columns) + offset), z: 1.5 * TILE_RADIUS * row };
    });
    const across = Math.max(...cells.map((c) => c.x));
    const deep = cells[cells.length - 1].z;
    return { draft, cells, width: across + pitch, depth: deep + 2 * TILE_RADIUS + SIGN_SPACE };
}

export function floating_layout(layout: OfficeLayout): OfficeLayout {
    const { placed, total_width: width, total_depth: depth } = pack_rooms(layout.rooms.map(island));
    const rooms: OfficeRoom[] = placed.map(({ draft, cells, left, top, width: w, depth: d }) => {
        const x = left - width / 2,
            z = top - depth / 2;
        return {
            ...draft,
            x: x + w / 2,
            z: z + d / 2,
            width: w,
            depth: d,
            desks: cells.map((cell) => ({
                ...cell,
                x: x + (TILE_RADIUS * Math.sqrt(3)) / 2 + cell.x,
                z: z + TILE_RADIUS + cell.z,
                platform: true,
                facing: 1,
            })),
        };
    });
    return {
        ...layout,
        rooms,
        width,
        depth,
        geometry_key: JSON.stringify(rooms.map((room) => [room.key, room.label, room.desks.map((d) => d.agent.session)])),
    };
}
