import { activity_key, type ActivityHistory } from '../../agent-rack/activity-history.ts';
import type { OfficeRack } from './agent-office-link.ts';
import type { OfficeLayout } from './agent-office-logic.ts';

export const HOT_ACTIVITY = 12;
export type ThermalMetric = 'activity' | 'context' | 'cpu';
export type Vision = 'standard' | 'links' | ThermalMetric;
export interface TeamLink {
    parent: string;
    child: string;
    returning: boolean;
}
export interface OfficeVision {
    shades: Map<string, number>;
    links: TeamLink[];
    readings: Map<string, string>;
}

// The shader reserves [0, 1] for measured heat. Other values select a distinct material treatment.
export const SHADE = { normal: -1, dim: -2, linked: -3, waiting: 2 } as const;

export function dependency_vision(layout: OfficeLayout, session: string | null): OfficeVision | null {
    const room = layout.rooms.find(
        (candidate) => candidate.kind === 'team' && candidate.desks.some((desk) => desk.agent.session === session)
    );
    if (!room) return null;
    const links: TeamLink[] = [];
    const shades = new Map<string, number>();
    for (const { agent } of room.desks) {
        if (!agent.parent) continue;
        links.push({ parent: agent.parent, child: agent.session, returning: agent.pose === 'waiting' || agent.state === 'done' });
        shades.set(agent.parent, SHADE.linked);
        shades.set(agent.session, SHADE.linked);
    }
    if (!session || !shades.has(session)) return null;
    for (const other of layout.rooms) {
        for (const { agent } of other.desks) if (!shades.has(agent.session)) shades.set(agent.session, SHADE.dim);
    }
    return { shades, links, readings: new Map() };
}

/** History holds changed observations. Repeated snapshots add no heat, and a quiet minute cools a desk completely. */
export function thermal_vision(
    metric: ThermalMetric,
    rack: OfficeRack,
    histories: ReadonlyMap<string, ActivityHistory>,
    now: number
): OfficeVision {
    const readings = new Map<string, string>();
    const shades = new Map<string, number>();
    const cpu = new Map(
        metric !== 'cpu' || rack.resources?.stale ? [] : rack.resources?.sessions.map((sample) => [sample.session, sample.cpu_pct])
    );
    for (const row of rack.sessions) {
        if (!row.live) continue;
        let value: number | null;
        let unit: string;
        if (metric === 'activity') {
            const history = histories.get(activity_key(row));
            value = history?.trail.filter(({ at, id }) => id !== 'you' && at <= now && now - at < 60000).length ?? null;
            unit = value === 1 ? ' observation / min' : ' observations / min';
        } else if (metric === 'context') {
            value = row.context_left == null ? null : 100 - row.context_left;
            unit = '% context used';
        } else {
            value = cpu.get(row.session) ?? null;
            unit = '% CPU';
        }
        readings.set(row.session, value === null ? 'No sample' : Math.round(value) + unit);
        const waiting = row.state === 'attention' || !!row.waiting_decisions;
        const heat = value === null ? SHADE.normal : Math.min(1, value / (metric === 'activity' ? HOT_ACTIVITY : 100));
        shades.set(row.session, waiting ? SHADE.waiting : heat);
    }
    return { shades, readings, links: [] };
}
