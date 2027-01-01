import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PLAYBOOK_POSITION_MAX, PLAYBOOK_STEPS_MAX, PLAYBOOK_STEP_RE, playbook_body_schema, playbook_loops, type PlaybookBody } from '@tldrack/schemas/playbooks';
import {
    loop_arrows,
    loop_curve,
    loop_id,
    loop_of,
    loop_readout,
    loop_text,
    repeat_choices,
    repeat_from,
    step_rounds,
    add_step,
    board_axis,
    step_width,
    can_redo,
    change_step,
    duplicate,
    for_directory,
    move_steps,
    paste,
    parallel_runs,
    after_run,
    redo,
    tidy,
    wrap_board,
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
import { LOOPED, LOOP_RUNS, SYNC, UPDATE, directories } from '../playbooks-bridge.ts';

test('wider rows share horizontal space and map drops back to saved positions', () => {
    const steps = structuredClone(UPDATE.steps);
    steps[0].position.x = -40;
    const axis = board_axis(steps, new Map([['fern', 480], ['moss', 360], ['review', 600]]));
    assert.equal(axis.display(-40), -40);
    assert.equal(axis.display(360), 620);
    for (const x of [-70, -40, -10, 0, 20, 200, 240, 350, 360, 560, 640, 900]) {
        assert.ok(Math.abs(axis.saved(axis.display(x)) - x) < 0.001);
    }
    assert.equal(step_width(NaN), 240);
    assert.equal(step_width(-1), 240);
    assert.equal(step_width(1200), 960);
});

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
    const cut = accepted(remove(editor, 'fern/moss'));
    assert.deepEqual(cut.body.steps[1].after, []);
    assert.equal(cut.body.steps.length, 3);
    const deleted = accepted(remove(editor, 'moss'));
    assert.deepEqual(
        to_board(deleted.body).edges.map((edge) => edge.id),
        ['fern/review']
    );
    for (const change of [deleted, cut]) {
        const restored = undo(change);
        assert.deepEqual(restored.body, editor.body);
        assert.deepEqual(undo(restored).body, UPDATE);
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
    const again = accepted(add_step(open_book(accepted(remove(added, id)).body), null)).body.steps.at(-1)!;
    assert.notEqual(again.id, id);
    assert.equal(again.title, title);
    const twice = accepted(add_step(accepted(remove(added, 'fern')), null));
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

test('a directory gets a parallel step with the same work, including the lines before and after it', () => {
    const base = accepted(connect(open_book(UPDATE), 'moss', 'fern'));
    const original = base.body.steps[0];
    assert.equal(original.kind, 'agent');
    const source = { ...original, caveats: ['Watch the gate'], usual: ['Check the lock'] };
    const editor = change_step(base, source);
    const next = accepted(for_directory(editor, 'fern', directories[2]));
    const [, , review, added] = next.body.steps;
    assert.notEqual(added.id, source.id);
    assert.notEqual(added.title, source.title);
    assert.deepEqual(added, { ...source, id: added.id, title: added.title, directory: directories[2], position: { x: 320, y: 320 } });
    assert.deepEqual(review.after, ['fern', 'moss', added.id]);
    assert.match(String(for_directory(next, 'review', directories[2])), /agent step/);
    assert.equal(typeof for_directory(next, 'fern', 'bad'), 'string');
    assert.deepEqual(undo(next).body, editor.body);
});

test('paste remaps only internal lines, moves as one group at the boundary, and never inserts a partial selection', () => {
    const editor = open_book(UPDATE);
    const pasted = accepted(paste(editor, [UPDATE.steps[0], UPDATE.steps[2]]));
    const [, , , agent, review] = pasted.body.steps;
    assert.deepEqual(review.after, [agent.id]);
    assert.deepEqual(pasted.body.steps.slice(0, 3), UPDATE.steps);
    assert.ok(agent.position.y > UPDATE.steps[1].position.y);
    const ids = [agent.id, review.id];
    const moved = accepted(move_steps(pasted, ids, { x: 1e7, y: -1e7 }));
    assert.deepEqual(moved.body.steps[3].position, { x: PLAYBOOK_POSITION_MAX - 360, y: -PLAYBOOK_POSITION_MAX });
    assert.deepEqual(moved.body.steps[4].position, { x: PLAYBOOK_POSITION_MAX, y: -PLAYBOOK_POSITION_MAX + 80 });
    assert.deepEqual(accepted(remove(moved, ids)).body, UPDATE);
    let almost = editor;
    while (almost.body.steps.length < PLAYBOOK_STEPS_MAX - 1) almost = accepted(add_step(almost, null));
    assert.match(String(paste(almost, UPDATE.steps)), /at most/);
    assert.match(String(for_directory(accepted(add_step(almost, null)), 'fern', directories[2])), /at most/);
});

test('duplicate has its own ids, valid bounded title, settings, positions, lines and empty history', () => {
    const body = { ...UPDATE, summary: 'The whole garden', title: '🌲'.repeat(120), learn: 'auto' as const };
    const first = accepted(duplicate(body, []));
    const second = accepted(duplicate(body, [first.body.title]));
    assert.notEqual(first.body.title, second.body.title);
    assert.equal(second.previous, undefined);
    const [one, two, review] = second.body.steps;
    assert.deepEqual(review.after, [one.id, two.id]);
    assert.deepEqual(second.body, { ...body, title: second.body.title, steps: body.steps.map((step, index) => ({
        ...step, id: second.body.steps[index].id, after: index === 2 ? [one.id, two.id] : [],
    })) });
    assert.ok(body.steps.every(step => !second.body.steps.some(copy => copy.id === step.id)));
});

test('changing how the playbook learns after a run is an undoable edit', () => {
    const start = open_book(UPDATE);
    const auto = after_run(start, 'auto');
    assert.deepEqual(auto.body, { ...UPDATE, learn: 'auto' });
    assert.deepEqual(undo(auto).body, UPDATE);
});

test('parallel runs are opt-in and undo restores the original body', () => {
    const start = open_book(UPDATE);
    const parallel = parallel_runs(start, true);
    assert.equal(parallel.body.parallel, true);
    assert.equal(parallel_runs(parallel, false).body.parallel, false);
    assert.deepEqual(undo(parallel).body, UPDATE);
});

test('wrapping follows the dependency chain around the corners and responds to the available rectangle', () => {
    const steps = Array.from({ length: 10 }, (_, i) => ({
        ...UPDATE.steps[0]!, id: 's' + i, after: i ? ['s' + (i - 1)] : [], position: { x: i * 320, y: 0 },
    }));
    const saved = structuredClone(steps);
    const wrap = (width: number, height: number) => wrap_board(steps.toReversed(), new Map(), new Map(), { width, height });
    const square = wrap(620, 620);
    const wide = wrap(1500, 250);
    const rows = (places: typeof square) => new Set([...places.values()].map(({ position }) => position.y)).size;
    assert.equal(rows(square), 5);
    assert.equal(rows(wide), 2);
    assert.equal(square.get('s1')!.position.x, square.get('s2')!.position.x);
    assert.ok(square.get('s2')!.reverse);
    assert.ok(square.get('s3')!.position.x < square.get('s2')!.position.x);
    assert.deepEqual(steps, saved);
});

test('wrap keeps parallel dependencies together and leaves room for resized cards and long questions', () => {
    const positions = wrap_board(UPDATE.steps, new Map([['fern', 400]]), new Map([['fern', 210]]), { width: 1000, height: 320 });
    const fern = positions.get('fern')!.position;
    const moss = positions.get('moss')!.position;
    const review = positions.get('review')!.position;
    assert.equal(fern.x, moss.x);
    assert.ok(moss.y > fern.y + 210);
    assert.ok(review.x > fern.x + 400);
    assert.ok(review.y > fern.y && review.y < moss.y);
});

test('tidy wraps long chains, keeps a fork together and preserves the wire order and edges', () => {
    const steps = Array.from({ length: 9 }, (_, i) => ({
        ...UPDATE.steps[2]!, id: 's' + i, after: i ? ['s' + (i - 1)] : [],
    }));
    steps[4]!.after = ['s2'];
    steps[5]!.after = ['s3', 's4'];
    const start = open_book({ ...UPDATE, steps });
    const next = tidy(start);
    const places = next.body.steps.map(({ position }) => position);
    assert.equal(new Set(places.map((p) => JSON.stringify(p))).size, steps.length);
    assert.equal(places[3]!.x, places[4]!.x);
    assert.equal(places[4]!.y - places[3]!.y, 160);
    assert.ok(places.at(-1)!.y > places[0]!.y);
    assert.ok(Math.max(...places.map(({ x }) => x)) <= 4 * 320);
    assert.deepEqual(to_board(next.body).edges, to_board(start.body).edges);
    assert.deepEqual(undo(next).body, start.body);
    assert.equal(tidy(next), next);
});

test('tidy follows the longest chain and the whole edit can be undone and redone byte for byte', () => {
    const start = open_book(UPDATE);
    const linked = accepted(connect(start, 'moss', 'fern'));
    const arranged = accepted(tidy(linked));
    assert.deepEqual(arranged.body.steps.map(step => step.position), [{ x: 320, y: 0 }, { x: 0, y: 0 }, { x: 640, y: 0 }]);
    const repeated = accepted(for_directory(arranged, 'fern', directories[2]));
    const pasted = accepted(paste(repeated, repeated.body.steps));
    const typed = rename(rename(pasted, 'T'), 'Title');
    const edits = [start, linked, arranged, repeated, pasted, typed, accepted(remove(typed, 'moss'))];
    let current = edits.at(-1)!;
    for (const before of edits.slice(0, -1).reverse()) {
        current = undo(current);
        assert.equal(JSON.stringify(current.body), JSON.stringify(before.body));
    }
    assert.equal(undo(current), current);
    assert.equal(can_redo(rename(current, 'Another path')), false);
    for (const after of edits.slice(1)) {
        assert.ok(can_redo(current));
        current = redo(current);
        assert.equal(JSON.stringify(current.body), JSON.stringify(after.body));
    }
    assert.equal(redo(current), current);
});

const again_of = (body: PlaybookBody, id: string) => {
    const step = body.steps.find((one) => one.id === id)!;
    return step.kind === 'agent' ? step.again : undefined;
};
const without_loop = () => accepted(repeat_from(open_book(LOOPED), 'taste')).body;

test('a loop is drawn, changed, taken off and undone, and a step that ends none has no field for it', () => {
    const plain = without_loop();
    assert.ok(!('again' in plain.steps.find(({ id }) => id === 'taste')!));
    assert.deepEqual(loop_arrows(plain.steps), []);
    const start = open_book(plain);
    const looped = accepted(repeat_from(start, 'taste', { from: 'fix', rounds: 4 }));
    assert.deepEqual(looped.body, LOOPED);
    const [arrow, ...more] = loop_arrows(looped.body.steps);
    assert.deepEqual([arrow!.id, arrow!.source, arrow!.target, arrow!.loop.steps], [loop_id('taste'), 'taste', 'fix', ['fix', 'look', 'taste']]);
    assert.equal(more.length, 0);
    // The lines forward and the round trip through the board know nothing of it.
    assert.deepEqual(to_board(looped.body).edges, to_board(plain).edges);
    assert.deepEqual(to_body(to_board(looped.body)), LOOPED);
    const longer = accepted(repeat_from(looped, 'taste', { from: 'fix', rounds: 7 }));
    assert.equal(again_of(longer.body, 'taste')?.rounds, 7);
    const off = accepted(remove(longer, loop_id('taste')));
    assert.deepEqual(off.body, plain);
    assert.equal(again_of(undo(off).body, 'taste')?.rounds, 7);
    assert.deepEqual(undo(undo(undo(off))).body, plain);
    assert.match(String(repeat_from(start, 'look', { from: 'look', rounds: 4 })), /agent step/);
});

test('REPEAT FROM offers a step itself and those before it, and never one that breaks a rule', () => {
    const ids = (body: PlaybookBody, id: string) => repeat_choices(body, id).map((step) => step.id);
    assert.deepEqual(ids(without_loop(), 'taste'), ['mix', 'fix', 'look', 'taste']);
    assert.deepEqual(ids(LOOPED, 'taste'), ['mix', 'fix', 'look', 'taste'], 'its own loop is no reason against another start');
    assert.deepEqual(ids(LOOPED, 'mix'), ['mix']);
    assert.deepEqual(ids(LOOPED, 'fix'), [], 'inside a loop');
    assert.deepEqual(ids(LOOPED, 'note'), ['note'], 'every other start would share a step');
    assert.deepEqual(ids(LOOPED, 'look'), [], 'the operator’s own step ends no loop');
    const branched = accepted(connect(open_book(without_loop()), 'look', 'note')).body;
    assert.deepEqual(ids(branched, 'taste'), ['taste'], 'the note would follow a step inside each of the others');
});

test('a change that breaks a loop is refused in the words of the contract, and changes nothing', () => {
    const editor = open_book(LOOPED);
    const inside = 'names a step inside a loop: a step outside it follows the last one';
    assert.equal(connect(editor, 'fix', 'note'), `Not applied. Runs after, in “Write down the recipe”: ${inside}.`);
    assert.equal(remove(editor, 'fix'), 'Not applied. Repeat from, in “Taste it”: names a step of this playbook.');
    for (const cut of ['fix/look', 'look']) assert.match(String(remove(editor, cut)), /names this step or one that comes before it/);
    assert.match(String(repeat_from(editor, 'note', { from: 'fix', rounds: 4 })), /shares a step with another loop/);
    assert.match(String(for_directory(editor, 'taste', '/srv/projects/garden-map')), /Not applied/);
    assert.match(String(connect(editor, 'taste', 'fix')), /REPEAT FROM/);
    assert.deepEqual(editor.body, LOOPED);
    // The whole loop at once, or the step that ends it: nothing is left that a rule is about.
    for (const gone of [['fix', 'look', 'taste'], ['taste']]) assert.deepEqual(playbook_loops(accepted(remove(editor, gone)).body.steps), []);
});

test('a copy has a loop of its own steps, and one of a part of it has none', () => {
    const copied = accepted(duplicate(LOOPED, [])).body;
    const [loop] = playbook_loops(copied.steps);
    assert.deepEqual(loop!.steps, copied.steps.slice(1, 4).map(({ id }) => id));
    assert.equal(loop!.rounds, 4);
    const pasted = accepted(paste(open_book(LOOPED), LOOPED.steps.slice(1, 4))).body;
    assert.equal(playbook_loops(pasted.steps).length, 2);
    for (const part of [LOOPED.steps.slice(3, 4), [LOOPED.steps[1]!, LOOPED.steps[3]!]]) {
        const { steps } = accepted(paste(open_book(LOOPED), part)).body;
        assert.ok(!('again' in steps.at(-1)!));
    }
    const alone = accepted(repeat_from(open_book(UPDATE), 'fern', { from: 'fern', rounds: 3 }));
    assert.deepEqual(loop_arrows(alone.body.steps), [], 'the mark on its card says it');
    const beside = accepted(for_directory(alone, 'fern', directories[2])).body.steps.at(-1)!;
    assert.deepEqual(beside.kind === 'agent' && beside.again, { from: beside.id, rounds: 3 });
});

test('the arrow of a loop runs under its lowest card, and beside the cards where one stands under the first', () => {
    const card = (x: number, y: number, height = 90) => ({ x, y, width: 240, height });
    const numbers = (path: string) => [...path.matchAll(/(-?[\d.]+),(-?[\d.]+)/g)].map(([, x, y]) => [Number(x), Number(y)] as const);
    const [first, tall, last] = [card(0, 0), card(320, 0, 200), card(640, 0)];
    const row = loop_curve(last, first, [first, tall, last]);
    assert.ok(row.label.y > 200);
    assert.deepEqual(row.tip, { x: 96, y: 91 });
    assert.deepEqual([numbers(row.path)[0], numbers(row.path).at(-1)], [[784, 90], [96, 98]]);
    const xs = numbers(row.path).map(([x]) => x);
    assert.ok(Math.min(...xs) === 96 && Math.max(...xs) === 784, 'it stays between its ends');
    // One above the other: past the lines forward, which turn beside the cards.
    const below = card(0, 160);
    const stacked = loop_curve(below, first, [first, below]);
    assert.ok(Math.min(...numbers(stacked.path).map(([x]) => x)) < -30);
    assert.deepEqual([numbers(stacked.path)[0], numbers(stacked.path).at(-1)], [[144, 250], [96, 98]]);
    // A wrapped board turns at its right edge: the nearer side is that one.
    const wrapped = loop_curve(card(0, 130), card(296, 0), [card(296, 130)]);
    assert.ok(Math.max(...numbers(wrapped.path).map(([x]) => x)) > 536 + 30);
    assert.ok(stacked.path.includes('NaN') === false && wrapped.path.includes('NaN') === false);
});

test('a loop says its most rounds, then the round it is in, then how it ended', () => {
    const [loop] = playbook_loops(LOOPED.steps);
    const said = LOOP_RUNS.map((run) => loop_readout(loop!, run));
    assert.deepEqual(said, [
        { text: 'up to 4×', tone: 'planned' },
        { text: 'ROUND 2 / 4', tone: 'live' },
        { text: 'GREEN · ROUND 3 / 4', tone: 'green' },
        { text: 'STOPPED · ROUND 2 / 4', tone: 'stopped' },
        { text: '4 rounds, not green', tone: 'spent' },
    ]);
    assert.deepEqual(loop_readout(loop!), said[0]);
    const first = structuredClone(LOOP_RUNS[0]!);
    first.steps[1]!.state = 'running';
    assert.equal(loop_readout(loop!, first).text, 'ROUND 1 / 4');
    assert.equal(loop_text(loop!, LOOPED.steps), '“Fix what is wrong” to “Taste it” can repeat, up to 4 rounds.');
    assert.equal(loop_text({ ...loop!, from: 'taste' }, LOOPED.steps), '“Taste it” can repeat, up to 4 rounds.');
});

test('a step of a loop has one row per round, the newest first', () => {
    const run = LOOP_RUNS[2]!;
    const rows = (id: string) => step_rounds(loop_of(id, run)!, run.steps.find(({ step }) => step === id)!);
    assert.deepEqual(rows('fix').map(({ round, now, stood }) => [round, now, stood.result]), [
        [3, true, 'Halved the salt.'], [2, false, 'Lowered the heat.'], [1, false, 'Baked it.'],
    ]);
    assert.deepEqual(rows('look').map(({ stood }) => stood.state), ['done', 'skipped', 'done']);
    for (const outside of ['mix', 'note']) assert.equal(loop_of(outside, run), undefined);
});
