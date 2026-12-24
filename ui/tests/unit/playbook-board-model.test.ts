import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PLAYBOOK_POSITION_MAX, PLAYBOOK_STEPS_MAX, PLAYBOOK_STEP_RE, playbook_body_schema } from '@tldrack/schemas/playbooks';
import {
    add_step,
    change_step,
    connect,
    going_for,
    needs_text,
    new_step_id,
    open_book,
    remove,
    rename,
    to_board,
    to_body,
    undo,
    type Editor,
} from '../../src/playbooks/board-model.ts';
import { SYNC, UPDATE, directories } from '../playbooks-bridge.ts';

function accepted(result: Editor | string) {
    if (typeof result === 'string') assert.fail(result);
    playbook_body_schema.parse(result.body);
    return result;
}

test('the whole wire survives Vue Flow, including order, learned lines and the fields of the playbook', () => {
    for (const body of [UPDATE, SYNC]) {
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
    const original = open_book(UPDATE);
    const connected = accepted(connect(original, 'fern', 'moss'));
    assert.deepEqual(connected.body.steps[1].after, ['fern']);
    assert.match(String(connect(connected, 'fern', 'moss')), /already/);
    assert.match(String(connect(connected, 'missing', 'moss')), /two steps/);
    assert.match(String(connect(connected, 'review', 'fern')), /loop/);
    assert.match(String(connect(connected, 'fern', 'fern')), /loop/);
    assert.deepEqual(undo(connected).body, original.body);
});

test('delete a line or a step with both incoming and outgoing lines, then undo once', () => {
    const editor = accepted(connect(open_book(UPDATE), 'fern', 'moss'));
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

test('tray clicks find space, drops and moves use bounded whole coordinates, and undo gives no id away', () => {
    const editor = open_book(UPDATE);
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

test('a new step never gets an id that was there before, also not after a reload', () => {
    const ids = Array.from({ length: 200 }, new_step_id);
    assert.equal(new Set(ids).size, ids.length);
    assert.ok(ids.every((id) => PLAYBOOK_STEP_RE.test(id)));
    const added = accepted(add_step(open_book(UPDATE), null));
    const { id, title } = added.body.steps.at(-1)!;
    // Deleted and saved: a page that is opened after that knows nothing of the step.
    const again = accepted(add_step(open_book(remove(added, id).body), null)).body.steps.at(-1)!;
    assert.notEqual(again.id, id);
    assert.equal(again.title, title);
    const twice = accepted(add_step(remove(added, 'fern'), null));
    assert.equal(new Set(twice.body.steps.map((step) => step.title)).size, twice.body.steps.length);
});

test('one undo takes back a whole typed text, and nothing before it', () => {
    const [step] = UPDATE.steps;
    let editor = rename(open_book(UPDATE), 'Before');
    for (const title of ['N', 'Ne', 'New']) editor = change_step(editor, { ...step, title }, 'title');
    assert.equal(editor.body.steps[0].title, 'New');
    assert.equal(undo(editor).body.steps[0].title, step.title);
    assert.equal(undo(editor).body.title, 'Before');
    editor = change_step(editor, { ...editor.body.steps[1], title: 'Other' }, 'title');
    assert.equal(undo(editor).body.steps[0].title, 'New');
});

test('a step says what it waits for in its own line, else in words, and how long it has been going', () => {
    assert.equal(needs_text({ needs: null, line: null }), null);
    assert.equal(needs_text({ needs: 'held', line: 'Busy' }), 'Busy');
    assert.match(needs_text({ needs: 'asks', line: null })!, /your answer/);
    assert.match(needs_text({ needs: 'stopped', line: null })!, /did not say/);
    assert.match(needs_text({ needs: 'gone', line: null })!, /gone/);
    assert.match(needs_text({ needs: 'you', line: null })!, /Your turn/);
    assert.equal(going_for({ started_at: null, ended_at: null }, 100), null);
    assert.equal(going_for({ started_at: 40, ended_at: null }, 100), '1m');
    assert.equal(going_for({ started_at: 40, ended_at: 52 }, 100), '12s');
    assert.equal(going_for({ started_at: 140, ended_at: null }, 100), '0s');
});
