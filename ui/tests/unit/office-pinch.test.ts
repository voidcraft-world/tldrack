import assert from 'node:assert/strict';
import test from 'node:test';
import { OFFICE_PINCH, office_pinch, pinch_potential } from '../../src/agent-office/office-pinch.ts';

const finger = (pointerId: number, clientX: number, clientY = 100, pointerType = 'touch') => ({ pointerId, pointerType, clientX, clientY });
/** Spread or close a level pinch round x = 200, moving each finger in turn. */
function pinch(from: number, to: number, steps: number, width = 400): number {
    const pinching = office_pinch();
    pinching.down(finger(1, 200 - from / 2));
    pinching.down(finger(2, 200 + from / 2));
    let notches = 0;
    for (let i = 1; i <= steps; i++) {
        const half = (from + ((to - from) * i) / steps) / 2;
        notches += pinching.move(finger(1, 200 - half), width, 800)?.notches ?? 0;
        notches += pinching.move(finger(2, 200 + half), width, 800)?.notches ?? 0;
    }
    return notches;
}

test('spreading travels in, closing out, and the total does not depend on how it was sliced', () => {
    const spent = pinch(60, 300, 100);
    assert.ok(spent < 0);
    assert.ok(Math.abs(spent - pinch(60, 300, 12)) < 1e-6);
    assert.ok(Math.abs(spent + pinch(300, 60, 40)) < 1e-6);
    assert.ok(Math.abs(spent - (pinch_potential(60, 400) - pinch_potential(300, 400))) < 1e-6);
    assert.ok(Math.abs(pinch(40, 78, 10) + OFFICE_PINCH.notches_per_doubling * Math.log2(78 / 40)) < 1e-6, 'a small one is the plain ratio');
    assert.ok(pinch(220, 300, 10) < pinch(80, 160, 10), 'the end of a spread is the fastest part');
});

test('tremor adds up rather than being lost, a jump is capped, and fingers can meet', () => {
    const pinching = office_pinch();
    pinching.down(finger(1, 100));
    pinching.down(finger(2, 200));
    assert.equal(pinching.move(finger(2, 201), 400, 800), null);
    assert.ok(pinching.move(finger(2, 202), 400, 800)!.notches < 0);
    const jump = pinching.move(finger(2, 390), 400, 800)!;
    assert.ok(Math.abs(jump.notches - (pinch_potential(102, 400) - pinch_potential(102 + OFFICE_PINCH.max_step_px, 400))) < 1e-9);
    assert.equal(jump.x, 245);
    assert.ok(Number.isFinite(pinching.move(finger(2, 100), 400, 800)!.notches));
});

test('one finger, three, a mouse and a lifted finger are no pinch', () => {
    const pinching = office_pinch();
    pinching.down(finger(1, 100));
    pinching.down(finger(9, 300, 100, 'mouse'));
    assert.equal(pinching.move(finger(1, 150), 400, 800), null);
    pinching.down(finger(2, 300));
    pinching.down(finger(3, 350));
    assert.equal(pinching.move(finger(2, 200), 400, 800), null);
    pinching.up(3);
    assert.equal(pinching.move(finger(2, 201), 400, 800), null, 'the span starts again');
    pinching.up(2);
    assert.equal(pinching.move(finger(1, 20), 400, 800), null);
});
