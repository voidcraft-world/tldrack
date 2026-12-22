import assert from 'node:assert/strict';
import test from 'node:test';
import { camera_history } from '../../src/agent-office/office-history.ts';

const at = (x: number) => ({ position: { x, y: 5, z: 5 }, target: { x, y: 0, z: 0 } });

test('back returns through the stops, forward to where exploring ended', () => {
    const history = camera_history();
    assert.equal(history.step('back', at(0)), null);
    assert.equal(history.depart(at(0), at(1)), true);
    history.depart(at(1), at(2));
    // Flown on from 2 to 2.5 by hand.
    assert.deepEqual(history.step('back', at(2.5)), at(1));
    assert.deepEqual(history.step('back', at(1)), at(0));
    assert.equal(history.available('back'), false);
    assert.deepEqual(history.step('forward', at(0)), at(1));
    assert.deepEqual(history.step('forward', at(1)), at(2.5));
});

test('a new jump drops the way forward, one that goes nowhere is no stop, and the list has an end', () => {
    const history = camera_history();
    assert.equal(history.depart(at(0), at(0)), false);
    assert.equal(history.available('back'), false);
    history.depart(at(0), at(1));
    history.step('back', at(1));
    history.depart(at(0), at(7));
    assert.equal(history.available('forward'), false);
    for (let i = 10; i < 60; i++) history.depart(at(i), at(i + 1));
    let count = 0;
    while (history.step('back', at(100 + count))) count++;
    assert.equal(count, 32);
    history.clear();
    assert.equal(history.available('forward'), false);
});

test('a stop is a copy: moving the camera afterwards leaves it alone', () => {
    const history = camera_history();
    const live = at(0);
    history.depart(live, at(1));
    live.position.x = 99;
    assert.deepEqual(history.step('back', at(1)), at(0));
});
