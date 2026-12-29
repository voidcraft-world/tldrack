import { test } from 'node:test';
import assert from 'node:assert/strict';
import { sample_rack, type Histories } from '../../src/agent-rack/activity-history.ts';
import { build_office } from '../../src/engine/terminal/agent-office-logic.ts';
import type { OfficeRack } from '../../src/engine/terminal/agent-office-link.ts';
import { dependency_vision, thermal_vision, SHADE } from '../../src/engine/terminal/office-vision.ts';

const rack: OfficeRack = {
    focused: null,
    reachable: true,
    frozen: false,
    sessions: [
        { session: 'lead', state: 'busy', live: true, context_left: 25, lineage: { id: 'a' } },
        { session: 'worker', state: 'busy', live: true, lineage: { id: 'b', parent_id: 'a' } },
        { session: 'review', state: 'attention', live: true, lineage: { id: 'c', parent_id: 'b' } },
        { session: 'solo', state: 'free', live: true, waiting_decisions: 1 },
    ],
};

test('dependency paths follow nested live parents and leave independent sessions alone', () => {
    const layout = build_office(rack.sessions);
    const vision = dependency_vision(layout, 'lead')!;
    assert.deepEqual(vision.links, [
        { parent: 'worker', child: 'review', returning: true },
        { parent: 'lead', child: 'worker', returning: false },
    ]);
    assert.equal(vision.shades.get('review'), SHADE.linked);
    assert.equal(vision.shades.get('solo'), SHADE.dim);
    assert.equal(dependency_vision(layout, 'solo'), null);
    assert.equal(dependency_vision(build_office(rack.sessions.slice(2)), 'review'), null);
});

test('team links cross directory boundaries and ignore unrelated neighbours', () => {
    const sessions = rack.sessions.map(row => ({ ...row, cwd: row.session === 'worker' ? '/code/ui' : '/code/api' }));
    const layout = build_office(sessions, 'worker', 'directory');
    const vision = dependency_vision(layout, 'worker')!;
    assert.equal(layout.rooms.length, 2);
    assert.deepEqual(vision.links, [
        { parent: 'worker', child: 'review', returning: true },
        { parent: 'lead', child: 'worker', returning: false },
    ]);
    assert.equal(vision.shades.get('solo'), SHADE.dim);
    assert.equal(dependency_vision(layout, 'solo'), null);
});

test('heat follows actual samples, caps CPU, and stripes both ways a session can need the operator', () => {
    const context = thermal_vision('context', rack, new Map(), 0);
    assert.equal(context.shades.get('lead'), 0.75);
    assert.equal(context.shades.get('review'), SHADE.waiting);
    assert.equal(context.shades.get('solo'), SHADE.waiting);
    assert.equal(context.shades.get('worker'), SHADE.normal);
    const resources = { stale: false, sessions: [{ session: 'worker', cpu_pct: 152, rss: 42 }] };
    const cpu = thermal_vision('cpu', { ...rack, resources }, new Map(), 0);
    assert.equal(cpu.shades.get('worker'), 1);
    assert.equal(cpu.readings.get('worker'), '152% CPU');
    resources.stale = true;
    assert.equal(thermal_vision('cpu', { ...rack, resources }, new Map(), 0).readings.get('worker'), 'No sample');
});

test('observations age out and identical snapshots do not raise the temperature', () => {
    const histories: Histories = new Map();
    sample_rack(histories, rack.sessions, 1);
    sample_rack(histories, rack.sessions, 1000);
    assert.equal(thermal_vision('activity', rack, histories, 60000).shades.get('lead'), 1 / 12);
    assert.equal(thermal_vision('activity', rack, histories, 60001).shades.get('lead'), 0);
});
