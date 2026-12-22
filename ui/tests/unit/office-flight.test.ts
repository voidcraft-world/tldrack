import assert from 'node:assert/strict';
import test from 'node:test';
import { Vector3 } from 'three';
import { OFFICE_FLIGHT, OfficeFlight, turn_gain, type FlightView } from '../../src/agent-office/office-flight.ts';

const RAY = new Vector3(0.6, 0, -0.8);
const level = (over: Partial<FlightView> = {}): FlightView => ({
    forward: new Vector3(0, 0, -1), right: new Vector3(1, 0, 0), ray: RAY, cursor: null, gap: 20, ...over,
});
/** Fly for `ms` in frames of `frame` ms, and answer where that ended. */
function fly(flight: OfficeFlight, keys: string[], ms: number, view = level(), frame = 10): Vector3 {
    const at = new Vector3();
    const held = new Set(keys);
    for (let t = 0; t < ms; t += frame) {
        flight.step(frame, held, view);
        at.add(flight.travel);
    }
    return at;
}

test('W flies along the cursor ray, S backs out along it, and neither key alone goes where the view faces', () => {
    const cursor = { x: 0.5, y: 0 };
    const ahead = fly(new OfficeFlight(), ['KeyW'], 500, level({ cursor }));
    assert.ok(ahead.length() > 2 && ahead.clone().normalize().distanceTo(RAY) < 1e-9);
    const back = fly(new OfficeFlight(), ['KeyS'], 500, level({ cursor }));
    assert.ok(back.clone().add(ahead).length() < 1e-9);
    const uncued = fly(new OfficeFlight(), ['KeyW'], 500);
    assert.ok(uncued.normalize().distanceTo(new Vector3(0, 0, -1)) < 1e-9, 'no cursor: straight ahead');
    assert.ok(fly(new OfficeFlight(), ['KeyD'], 500, level({ cursor })).normalize().x > 1 - 1e-9);
    assert.ok(fly(new OfficeFlight(), ['Space'], 500).normalize().y > 1 - 1e-9);
    assert.ok(fly(new OfficeFlight(), ['ShiftRight'], 500).normalize().y < -1 + 1e-9);
    assert.equal(fly(new OfficeFlight(), ['KeyW', 'KeyS'], 500).length(), 0);
    const one = fly(new OfficeFlight(), ['KeyD'], 500).length();
    assert.ok(Math.abs(fly(new OfficeFlight(), ['KeyD', 'Space'], 500).length() - one) < 1e-9, 'a diagonal is no faster');
});

test('only W steers, more toward the edge, not at all in the middle', () => {
    const turn = (keys: string[], x: number, y: number) => {
        const flight = new OfficeFlight();
        flight.step(16, new Set(keys), level({ cursor: { x, y } }));
        return flight;
    };
    assert.equal(turn(['KeyW'], 0.05, 0).yaw, 0);
    assert.ok(turn(['KeyW'], 0.9, 0).yaw < 0, 'right of centre turns right');
    assert.ok(turn(['KeyW'], 0, 0.9).pitch > 0, 'above centre looks up');
    assert.ok(turn(['KeyW'], -0.9, 0).yaw > turn(['KeyW'], -0.4, 0).yaw * 2);
    for (const keys of [['KeyS'], ['KeyD'], ['Space']]) assert.equal(Math.abs(turn(keys, 0.9, 0.9).yaw), 0);
    assert.ok(Math.abs(turn_gain(1) - (1 + OFFICE_FLIGHT.edge_boost)) < 1e-9);
});

test('a released key coasts to rest, the same distance at any frame rate, and the cursor cannot bend it', () => {
    const coast = (frame: number) => {
        const flight = new OfficeFlight();
        fly(flight, ['KeyD'], 1200, level(), frame);
        const glide = fly(flight, [], 3000, level({ cursor: { x: -1, y: 1 }, ray: new Vector3(-1, 0, 0) }), frame);
        assert.equal(flight.moving, false);
        assert.ok(glide.x > 0.5 && Math.abs(glide.y) + Math.abs(glide.z) < 1e-9);
        return glide.x;
    };
    assert.ok(Math.abs(coast(8) - coast(33)) < coast(8) * 0.03);
    const flight = new OfficeFlight();
    fly(flight, ['KeyW'], 500);
    flight.stop();
    assert.equal(fly(flight, [], 100).length(), 0);
});

test('flight slows near what is ahead and a stalled frame is no leap', () => {
    const pace = (gap: number) => fly(new OfficeFlight(), ['KeyW'], 1000, level({ gap })).length();
    assert.ok(pace(40) > pace(10) * 3);
    assert.ok(Math.abs(pace(0) - pace(1)) < 1e-9 && pace(0) > 1, 'never so slow that it cannot pass');
    const stalled = new OfficeFlight();
    const steady = new OfficeFlight();
    stalled.step(5000, new Set(['KeyW']), level());
    steady.step(OFFICE_FLIGHT.max_step_ms, new Set(['KeyW']), level());
    assert.deepEqual(stalled.travel, steady.travel);
});
