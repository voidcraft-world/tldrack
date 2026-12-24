import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PLAYBOOK_POSITION_MAX, PLAYBOOK_STEPS_MAX, playbook_body_schema } from '@tldrack/schemas/playbooks';
import {
    add_step,
    change_step,
    connect,
    open_book,
    remove,
    to_board,
    to_body,
    undo,
    type Editor,
} from '../../src/playbooks/board-model.ts';
import { books, directories } from '../../src/playbooks/sample-playbooks.ts';

function accepted(result: Editor | string) {
    if (typeof result === 'string') assert.fail(result);
    playbook_body_schema.parse(result.body);
    return result;
}

test('the whole wire survives Vue Flow, including order, learned lines and the fields of the playbook', () => {
    for (const { body } of books) {
        const original = structuredClone(body);
        original.summary = 'Two lines\nof text';
        original.learn = 'auto';
        for (const step of original.steps) {
            step.after.reverse();
            if (step.kind === 'agent') {
                step.caveats = ['Read the changelog'];
                step.usual = ['Review the lockfile'];
            }
        }
        const board = to_board(original);
        assert.deepEqual(to_body(board), original);
        board.nodes[0].position.x = -12.6;
        assert.equal(to_body(board).steps[0].position.x, -13);
        assert.equal(original.steps[0].position.x, 0);
    }
});

test('connections refuse duplicate, missing and cyclic lines in words without modifying the playbook', () => {
    const original = open_book(books[0]);
    const connected = accepted(connect(original, 'fern', 'moss'));
    assert.deepEqual(connected.body.steps[1].after, ['fern']);
    assert.match(String(connect(connected, 'fern', 'moss')), /already/);
    assert.match(String(connect(connected, 'missing', 'moss')), /two steps/);
    assert.match(String(connect(connected, 'review', 'fern')), /loop/);
    assert.match(String(connect(connected, 'fern', 'fern')), /loop/);
    assert.deepEqual(undo(connected).body, original.body);
});

test('delete a line or a step with both incoming and outgoing lines, then undo once', () => {
    const editor = accepted(connect(open_book(books[0]), 'fern', 'moss'));
    const cut = remove(editor, 'fern/moss');
    assert.deepEqual(cut.body.steps[1].after, []);
    assert.equal(cut.body.steps.length, 3);
    const deleted = remove(editor, 'moss');
    assert.deepEqual(
        to_board(deleted.body).edges.map((edge) => edge.id),
        ['fern/review']
    );
    for (const change of [deleted, cut]) {
        const restored = undo(change);
        assert.deepEqual(restored.body, editor.body);
        assert.equal(undo(restored), restored);
    }
});

test('tray clicks find space, drops and moves use bounded whole coordinates, and undo never recycles an id', () => {
    const editor = open_book(books[0]);
    const added = accepted(add_step(editor, directories[1]));
    const agent = added.body.steps.at(-1)!;
    assert.equal(agent.kind, 'agent');
    assert.equal(agent.directory, directories[1]);
    assert.ok(!editor.body.steps.some((step) => step.position.x === agent.position.x && step.position.y === agent.position.y));
    const moved = change_step(added, { ...agent, position: { x: 1.6, y: -1e7 } });
    assert.deepEqual(moved.body.steps.at(-1)?.position, { x: 2, y: -PLAYBOOK_POSITION_MAX });
    const you = accepted(add_step(undo(added), null, { x: -5.1, y: 3.2 })).body.steps.at(-1)!;
    assert.equal(you.kind, 'you');
    assert.deepEqual(you.position, { x: -5, y: 3 });
    assert.notEqual(you.id, agent.id);
    let full = added;
    while (full.body.steps.length < PLAYBOOK_STEPS_MAX) full = accepted(add_step(full, null));
    assert.match(String(add_step(full, null)), /at most/);
});
