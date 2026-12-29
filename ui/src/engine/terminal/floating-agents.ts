import type { OfficeAgent, OfficeLayout } from './agent-office-logic.ts';

export type Gesture = 'read' | 'write' | 'shell' | 'tests' | 'think' | 'wave' | 'rest';

/** The bridge supplies the category. Never interpret a command, a path or the label as a tool. */
export function activity_gesture(agent: OfficeAgent): Gesture {
    if (agent.pose === 'waiting') return 'wave';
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

/** A sunflower spiral seen head-on, folded through depth on a separate period.
 * The centre has the first slot. Spacing grows with sqrt(index), so adding
 * another ring leaves room for the same arm span. Order by identity within
 * a team so a tool change, focus or a request for attention never moves it.
 * y is the bottom of the model, like a desk's floor in the seated layout. */
export function floating_layout(layout: OfficeLayout): OfficeLayout {
    const desks = layout.rooms.flatMap((room) =>
        room.desks.slice().sort((a, b) => Number(b.agent.lead) - Number(a.agent.lead) || a.agent.session.localeCompare(b.agent.session))
    );
    const positions = new Map(
        desks.map(({ agent }, i) => {
            const r = 2.66 * Math.sqrt(i),
                theta = i * Math.PI * (3 - Math.sqrt(5));
            return [
                agent.session,
                { x: r * Math.cos(theta), y: r * Math.sin(theta) * 0.88, z: i === 0 ? 0 : Math.sin(i * 1.47) * Math.min(1.95, r * 0.52) },
            ];
        })
    );
    const points = [...positions.values()];
    const span = (axis: 'x' | 'y' | 'z') => Math.max(0, ...points.map((p) => Math.abs(p[axis]))) * 2 + 4;
    return {
        ...layout,
        width: span('x'),
        depth: Math.max(span('y'), span('z')),
        geometry_key: JSON.stringify(desks.map((d) => d.agent.session)),
        rooms: layout.rooms.map((room) => ({
            ...room,
            desks: room.desks.map((d) => ({ ...d, ...positions.get(d.agent.session), facing: 1 })),
        })),
    };
}
