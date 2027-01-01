/**
 * The PLAYBOOKS page's desk (`src/playbooks/playbooks-client.ts`) against a scripted bridge (`tests/playbooks-bridge.ts`): what
 * is saved and when, a conflict, RUN with its notes, how a run moves, and STOP. A failed request keeps what was typed.
 */
import assert from 'node:assert/strict';
import { afterEach, describe, test } from 'node:test';

import { add_step, move_steps, rename, undo } from '../../src/playbooks/board-model.ts';
import { EVENT_GAP_MS, POLL_MS, SAVE_AFTER_MS, create_playbooks_desk, desk_problem, type Book } from '../../src/playbooks/playbooks-client.ts';
import { proposals, touched } from '../../src/playbooks/proposals.ts';
import type { PlaybookBody } from '@tldrack/schemas/playbooks';
import { FERN, LOOPED, MOSS, SYNC, UPDATE, playbooks_bridge } from '../playbooks-bridge.ts';

async function settle(): Promise<void> {
    for (let i = 0; i < 25; i++) await new Promise((resolve) => setImmediate(resolve));
}

const cleanups: Array<() => void> = [];
afterEach(() => cleanups.splice(0).forEach((cleanup) => cleanup()));
let bridges = 0;

async function desk_on(bodies = [SYNC, UPDATE]) {
    const bridge = playbooks_bridge();
    for (const body of bodies) bridge.write(body);
    // The decision secret is cached per bridge, so each test has one of its own.
    const origin = `http://desk-${++bridges}.test:7682`;
    const timers = new Map<number, { fn: () => void; ms: number }>();
    let timer = 0;
    const page = { visible: true, clock: 1_790_001_000_000, streams: 0, event: () => {} };
    const set = (fn: () => void, ms: number) => {
        timers.set(++timer, { fn, ms });
        return timer;
    };
    const desk = create_playbooks_desk({
        base_url: (path) => origin + path,
        fetch_impl: bridge.fetch,
        on_change: () => {},
        on_failure: () => {},
        visible: () => page.visible,
        enabled: () => true,
        events: (on_event) => {
            page.streams += 1;
            page.event = on_event;
            return () => {
                page.streams -= 1;
            };
        },
        now: () => page.clock,
        set_interval: (fn, ms) => set(fn, ms) as unknown as ReturnType<typeof setInterval>,
        clear_interval: (handle) => timers.delete(handle as unknown as number),
        set_timeout: set,
        clear_timeout: (handle) => timers.delete(handle as number),
    });
    cleanups.push(desk.dispose);
    await settle();
    const fire = async (wanted: (ms: number) => boolean, once: boolean) => {
        for (const [handle, { fn, ms }] of new Map(timers)) {
            if (!wanted(ms)) continue;
            if (once) timers.delete(handle);
            fn();
        }
        await settle();
    };
    return {
        bridge,
        desk,
        page,
        timers,
        shown: (): Book => {
            const { shown } = desk.view();
            assert.ok(shown, 'a playbook is shown');
            return shown;
        },
        poll: () => fire((ms) => ms === POLL_MS, false),
        /** The moment after the last change is over. */
        rest: () => fire((ms) => ms === SAVE_AFTER_MS, true),
        type: (title: string) => {
            const { shown } = desk.view();
            desk.edit(shown!.key, rename(shown!.editor!, title));
        },
        saves: () => bridge.actions().filter(({ action }) => action === 'save'),
    };
}

describe('saving', () => {
    test('a change is saved by itself a moment after the last one, with the secret and the rev that was read', async () => {
        const d = await desk_on();
        assert.equal(d.shown().title, UPDATE.title);
        d.type('Update');
        d.type('Update all');
        assert.equal(d.shown().save.status, 'waiting');
        assert.ok(d.desk.unsaved());
        assert.deepEqual(d.saves(), []);
        await d.rest();
        assert.deepEqual(d.saves().map((save) => ({ ...save, body: undefined })), [{ action: 'save', id: d.shown().id, if_rev: 1, body: undefined }]);
        assert.equal(d.bridge.log.find(({ action }) => action)?.secret, 'a'.repeat(64));
        assert.equal(d.bridge.playbooks[0]!.body.title, 'Update all');
        assert.equal(d.shown().save.status, 'saved');
        assert.ok(!d.desk.unsaved());
        await d.rest();
        await d.poll();
        assert.equal(d.saves().length, 1);
    });

    test('what is typed while a save is out is saved after it, at the new rev', async () => {
        const d = await desk_on();
        let release = () => {};
        d.bridge.state.hold = new Promise((resolve) => (release = resolve));
        d.type('One');
        await d.rest();
        assert.equal(d.shown().save.status, 'saving');
        d.type('Two');
        await d.rest();
        assert.equal(d.saves().length, 1, 'one save at a time');
        d.bridge.state.hold = null;
        release();
        await settle();
        assert.deepEqual(d.saves().map((save) => 'if_rev' in save && save.if_rev), [1, 2]);
        assert.equal(d.bridge.playbooks[0]!.body.title, 'Two');
        assert.equal(d.shown().save.status, 'saved');
    });

    test('a new playbook gets its id with its first save, and stays the one that is shown', async () => {
        const d = await desk_on([]);
        assert.deepEqual([d.desk.view().status, d.desk.view().shown], ['ready', null]);
        d.desk.blank();
        await d.rest();
        await d.poll();
        const { key, id } = d.shown();
        assert.equal(key, 'new-1');
        assert.equal(id, d.bridge.playbooks[0]!.id);
        assert.equal(d.desk.view().books.length, 1);
        d.desk.edit(key, add_step(d.shown().editor!, FERN) as never);
        await d.rest();
        assert.equal(d.bridge.playbooks.length, 1);
        assert.equal(d.bridge.playbooks[0]!.body.steps.length, 1);
    });

    test('a lost answer to a new playbook makes no second one', async () => {
        const d = await desk_on();
        d.desk.blank();
        d.bridge.state.lose_answer = true;
        await d.rest();
        assert.equal(d.shown().save.status, 'failed');
        await d.poll();
        await settle();
        assert.equal(d.shown().save.status, 'saved');
        assert.equal(d.bridge.playbooks.length, 3);
        assert.equal(d.desk.view().books.length, 3);
        assert.equal(d.shown().id, d.bridge.playbooks[0]!.id);
    });

    test('a lost create that never reached the store retries only after checking the list', async () => {
        const d = await desk_on([]);
        d.desk.blank();
        d.bridge.state.refuse = { status: 503, body: {} };
        d.bridge.state.lose_answer = true;
        await d.rest();
        assert.equal(d.shown().save.status, 'failed');
        assert.equal(d.bridge.playbooks.length, 0);
        await d.poll();
        assert.equal(d.saves().length, 2);
        assert.equal(d.shown().save.status, 'saved');
        assert.equal(d.shown().id, d.bridge.playbooks[0]!.id);
    });

    test('with no answer it keeps what was typed, and saves it once the bridge is back', async () => {
        const d = await desk_on();
        d.bridge.state.down = true;
        d.type('Kept');
        await d.rest();
        await d.poll();
        assert.equal(d.shown().save.status, 'failed');
        assert.equal(d.shown().editor!.body.title, 'Kept');
        assert.match(desk_problem(d.desk.view())!, /out of date/);
        d.bridge.state.down = false;
        await d.poll();
        await settle();
        assert.equal(d.bridge.playbooks[0]!.body.title, 'Kept');
        assert.equal(d.shown().save.status, 'saved');
        assert.equal(desk_problem(d.desk.view()), null);
    });

    test('a refusal is said in the bridge’s words and is not sent again until something changes, or on RETRY', async () => {
        const d = await desk_on();
        d.bridge.state.refuse = { status: 507, body: { ok: false, code: 'full', error: 'the store of playbooks is full' } };
        d.type('Too much');
        await d.rest();
        assert.deepEqual(d.shown().save, { status: 'failed', error: 'the store of playbooks is full', again: false });
        await d.poll();
        assert.equal(d.saves().length, 1);
        d.desk.save_now(d.shown().key);
        await settle();
        assert.equal(d.shown().save.status, 'saved');
    });

    for (const which of ['mine', 'theirs'] as const) {
        test(`a conflict saves nothing until the operator chooses: ${which}`, async () => {
            const d = await desk_on();
            const { key, id } = d.shown();
            const theirs = d.bridge.write({ ...UPDATE, title: 'Theirs' }, id!);
            d.type('Mine');
            await d.rest();
            assert.deepEqual(d.shown().save, { status: 'conflict', theirs, mine_at: 1_790_001_000 });
            d.type('Mine, longer');
            await d.rest();
            await d.poll();
            assert.equal(d.saves().length, 1);
            assert.equal(d.bridge.playbooks[0]!.body.title, 'Theirs');
            await d.desk.start(key);
            assert.match(d.shown().problem!, /Nothing was started/);
            assert.equal(d.bridge.runs.length, 0);
            d.desk.keep(key, which);
            await settle();
            assert.equal(d.shown().title, which === 'mine' ? 'Mine, longer' : 'Theirs');
            assert.equal(d.bridge.playbooks[0]!.body.title, d.shown().title);
            assert.equal(d.shown().save.status, 'saved');
            if (which === 'theirs') assert.equal(d.shown().editor!.previous!.title, 'Mine, longer');
        });
    }

    test('a newer version is read when nothing here is unsaved', async () => {
        const d = await desk_on();
        d.bridge.write({ ...UPDATE, title: 'From elsewhere' }, d.shown().id!);
        await d.poll();
        await settle();
        assert.equal(d.shown().editor!.body.title, 'From elsewhere');
        assert.equal(d.shown().save.status, 'saved');
    });
});

describe('a run', () => {
    test('RUN saves the last change first, and sends the notes that say something', async () => {
        const d = await desk_on();
        const { key } = d.shown();
        d.type('Update now');
        d.desk.note(key, { run: 'Skip the beta', steps: { fern: 'Minor only', moss: '  ', gone: 'x' } });
        await d.desk.start(key);
        await settle();
        const [save, run, ...more] = d.bridge.actions();
        assert.equal(save!.action, 'save');
        assert.deepEqual(run, { action: 'run', id: d.shown().id, if_rev: 2, note: 'Skip the beta', notes: [{ step: 'fern', text: 'Minor only' }] });
        assert.deepEqual(more, []);
        assert.equal(d.shown().run!.body.title, 'Update now');
        assert.deepEqual(d.shown().notes, { run: '', steps: {} });
        assert.equal(d.shown().state, 'running');
    });

    test('RUN says which skills were not found, by their steps, until the run is put away', async () => {
        const d = await desk_on();
        const { key } = d.shown();
        await d.desk.start(key);
        await settle();
        assert.match(d.shown().missing!, /started.*: \/check-deps \(Update the client\)$/);
        assert.equal(d.shown().problem, null);
        await d.poll();
        assert.ok(d.shown().missing, 'a poll does not take it away');
        await d.desk.stop(key);
        d.desk.leave_run(key);
        assert.equal(d.shown().missing, null);
        d.bridge.state.skills = { [FERN]: [{ name: 'check-deps', about: null, from: 'directory', partial: false }] };
        await d.desk.start(key);
        assert.equal(d.shown().missing, null);
    });

    test('nothing can be edited while a RUN is out, and a second press sends nothing', async () => {
        const d = await desk_on();
        const { key } = d.shown();
        let release = () => {};
        d.bridge.state.hold = new Promise((resolve) => (release = resolve));
        const first = d.desk.start(key);
        const second = d.desk.start(key);
        await settle();
        assert.equal(d.shown().acting, 'run');
        d.type('Sneaked in');
        assert.equal(d.shown().title, UPDATE.title);
        release();
        await Promise.all([first, second]);
        assert.equal(d.bridge.actions().length, 1);
    });

    test('steps move on the bridge’s events, and one that asks, stopped or is held says so', async () => {
        const d = await desk_on();
        const run = d.bridge.start(d.shown().id!);
        assert.equal(d.page.streams, 0, 'no stream without an open run');
        await d.poll();
        assert.equal(d.page.streams, 1);
        const { body } = d.shown().run!;
        d.bridge.move(run, 'fern', { state: 'running', needs: 'asks', line: 'Keep the old lockfile?' });
        d.bridge.move(run, 'moss', { needs: 'held', line: 'Another session is at work in this directory' });
        const before = d.bridge.log.length;
        for (let i = 0; i < 5; i++) d.page.event();
        const waits = [...d.timers.entries()].filter(([, { ms }]) => ms <= EVENT_GAP_MS && ms !== SAVE_AFTER_MS);
        assert.equal(waits.length, 1, 'many events are one read');
        d.timers.delete(waits[0]![0]);
        waits[0]![1].fn();
        await settle();
        assert.deepEqual(d.bridge.log.slice(before).map(({ path }) => path), ['/playbooks', '/playbooks']);
        assert.deepEqual(d.shown().run!.steps.map(({ needs, line }) => [needs, line]), [
            ['asks', 'Keep the old lockfile?'],
            ['held', 'Another session is at work in this directory'],
            [null, null],
        ]);
        assert.equal(d.shown().state, 'needs you');
        assert.equal(d.shown().run!.body, body, 'the board is not drawn again');
        d.bridge.move(run, 'fern', { state: 'running', needs: 'stopped' });
        await d.poll();
        assert.equal(d.shown().run!.steps[0]!.needs, 'stopped');
    });

    /** The desk on an open run, with what a hint does: `after` is how long each read for one waits. */
    async function hinted(typed?: string) {
        const d = await desk_on();
        if (typed) d.type(typed); // before the run: its board is not edited
        const run = d.bridge.start(d.shown().id!);
        await d.poll();
        const waits = () => [...d.timers.entries()].filter(([, { ms }]) => ms <= EVENT_GAP_MS && ms !== SAVE_AFTER_MS);
        const due = async (): Promise<number[]> => {
            const now = waits();
            for (const [handle, { fn }] of now) {
                d.timers.delete(handle);
                fn();
            }
            await settle();
            return now.map(([, { ms }]) => ms);
        };
        const fern = () => d.shown().run!.steps[0]!.state;
        const reads = () => d.bridge.log.filter(({ path }) => path === '/playbooks').length;
        return { ...d, run, due, fern, reads };
    }

    test('a hint is read at once, also right after a poll, and those that follow wait for one more read', async () => {
        const d = await hinted();
        d.bridge.move(d.run, 'fern', { state: 'running' });
        d.page.event();
        assert.deepEqual([await d.due(), d.fern()], [[0], 'running']);
        d.bridge.move(d.run, 'fern', { state: 'done' });
        d.page.clock += 300;
        for (let i = 0; i < 20; i++) d.page.event();
        assert.deepEqual([await d.due(), d.fern()], [[EVENT_GAP_MS - 300], 'done']);
    });

    test('a step that is done while a read is out is shown by the read after it', async () => {
        const d = await hinted();
        let release = () => {};
        d.bridge.state.hold_run = new Promise((resolve) => (release = resolve));
        await d.poll(); // the bridge answered this one before the change
        d.bridge.move(d.run, 'fern', { state: 'done' });
        d.page.event();
        const before = d.reads();
        await d.due();
        assert.equal(d.reads(), before, 'no second read beside the one that is out');
        d.bridge.state.hold_run = null;
        release();
        await settle();
        assert.notEqual(d.fern(), 'done');
        await d.due();
        assert.equal(d.fern(), 'done');
        assert.deepEqual(await d.due(), [], 'and it is over');
    });

    test('a hint whose read is dropped by a save is read again after it, and what is typed stays', async () => {
        const d = await hinted('Typed meanwhile');
        assert.ok(d.desk.unsaved());
        let release = () => {};
        d.bridge.state.hold_run = new Promise((resolve) => (release = resolve));
        d.bridge.move(d.run, 'fern', { state: 'done' });
        d.page.event();
        await d.due();
        await d.rest(); // the save lands, and what was asked before it is too late
        assert.deepEqual([d.saves().length, d.shown().save.status], [1, 'saved']);
        d.bridge.state.hold_run = null;
        release();
        await settle();
        assert.notEqual(d.fern(), 'done');
        await d.due();
        assert.deepEqual([d.fern(), d.shown().editor!.body.title], ['done', 'Typed meanwhile']);
    });

    test('a hidden page lets the stream go, and reads what it missed when it is looked at', async () => {
        const d = await hinted();
        d.page.visible = false;
        d.desk.refresh();
        await settle();
        assert.equal(d.page.streams, 0);
        d.bridge.move(d.run, 'fern', { state: 'done' });
        d.page.event();
        const before = d.reads();
        await d.due();
        assert.equal(d.reads(), before);
        d.page.visible = true;
        d.desk.refresh();
        await settle();
        assert.deepEqual([d.page.streams, d.fern()], [1, 'done']);
    });

    test('a run that ends stays until it is put away, and then the playbook can be edited', async () => {
        const d = await desk_on([SYNC]);
        const run = d.bridge.start(d.shown().id!);
        await d.poll();
        for (const id of ['fern', 'cedar']) {
            d.bridge.move(run, id, { state: 'running' });
            d.bridge.move(run, id, { state: 'done' });
        }
        await d.poll();
        await d.poll();
        assert.equal(d.shown().run!.state, 'done');
        assert.equal(d.shown().state, null);
        assert.equal(d.page.streams, 0);
        d.desk.leave_run(d.shown().key);
        await d.poll();
        assert.equal(d.shown().run, null);
        d.type('Edited');
        assert.equal(d.shown().title, 'Edited');
    });

    test('a stopped step can close its own session, and a step action sends the step revision', async () => {
        const d = await desk_on();
        const { key, id } = d.shown();
        const run = d.bridge.start(id!);
        d.bridge.move(run, 'fern', { state: 'running', needs: 'stopped' });
        await d.poll();
        await d.desk.act(key, 'moss', 'close');
        assert.ok(!d.bridge.log.some(entry => entry.path === '/kill-session'));
        await d.desk.act(key, 'fern', 'close');
        assert.deepEqual(d.bridge.log.find(entry => entry.path === '/kill-session')?.query, { session: 'vc-fern' });
        assert.match(d.shown().notice!, /vc-fern is closed/);
        d.bridge.state.refuse = { status: 503, body: {} };
        await d.desk.act(key, 'fern', 'retry');
        assert.deepEqual(d.bridge.actions().at(-1), { action: 'retry', run: run.id, step: 'fern', if_rev: run.steps[0]!.rev });
        assert.match(d.shown().problem!, /could not read tmux/);
    });

    test('closing sessions after STOP names any left open and rejects an incomplete receipt', async () => {
        const d = await desk_on();
        const { key } = d.shown();
        await d.desk.start(key);
        await d.desk.stop(key);
        const run = d.shown().run!;
        d.bridge.state.refuse = { status: 200, body: { ok: true, closed: ['fern'], left: ['moss'] } };
        await d.desk.close_sessions(key);
        assert.deepEqual(d.bridge.actions().at(-1), { action: 'close_sessions', run: run.id, if_rev: run.rev });
        assert.equal(d.shown().notice, 'Sessions closed · 1. Left open · Update the server');
        d.bridge.state.refuse = { status: 200, body: { ok: true } };
        await d.desk.close_sessions(key);
        assert.match(d.shown().problem!, /Could not confirm which sessions closed/);
    });

    test('history restores a version, adopts a conflicting revision and explains refused or unconfirmed changes', async () => {
        const d = await desk_on();
        const { key, id } = d.shown();
        d.type('Next version');
        await d.rest();
        await d.desk.bring_back(key, 1);
        assert.deepEqual(d.bridge.actions().at(-1), { action: 'undo', id, if_rev: 2, to: 1 });
        assert.equal(d.shown().notice, 'Brought back version 1.');
        assert.equal(d.shown().title, UPDATE.title);
        d.bridge.write({ ...UPDATE, title: 'Changed elsewhere' }, id!);
        await d.desk.bring_back(key, 2);
        assert.match(d.shown().problem!, /changed elsewhere/);
        assert.equal(d.shown().title, 'Changed elsewhere');
        d.bridge.state.refuse = { status: 200, body: {} };
        await d.desk.bring_back(key, 1);
        assert.match(d.shown().problem!, /Check History/);
        d.bridge.state.refuse = { status: 422, body: { ok: false, code: 'bad_state', error: 'version unavailable' } };
        await d.desk.bring_back(key, 1);
        assert.equal(d.shown().problem, 'version unavailable');
    });

    test('KEEP sends just the learned fields after the run ends and leaves its original board alone', async () => {
        const d = await desk_on();
        const { key, id } = d.shown();
        const item = { step: 'fern', kind: 'caveat' as const, text: 'Check the lockfile.' };
        const run = d.bridge.start(id!);
        await d.poll();
        await d.desk.learn(key, [{ ...item, again: true }]);
        assert.match(d.shown().problem!, /Check the latest suggestions/);
        await d.desk.stop(key);
        const body = structuredClone(UPDATE);
        const step = body.steps[0]!;
        assert.ok(step.kind === 'agent');
        step.caveats = [item.text];
        const saved = d.bridge.write(body, id!);
        d.bridge.state.refuse = { status: 200, body: { ok: true, playbook: saved } };
        await d.desk.learn(key, [{ ...item, again: true }]);
        assert.deepEqual(d.bridge.actions().at(-1), { action: 'keep', run: run.id, if_rev: 1, items: [item] });
        assert.equal(d.shown().notice, 'Saved to the playbook.');
        assert.deepEqual(d.shown().run!.body, UPDATE);
        assert.deepEqual(d.shown().editor!.body, body);
    });

    test('STOP ends the run at the rev that was read, and a run that ended by itself is no problem', async () => {
        const d = await desk_on();
        const { key, id } = d.shown();
        await d.desk.start(key);
        d.desk.leave_run(key);
        assert.ok(d.shown().run, 'an open run cannot be put away');
        await d.desk.stop(key);
        assert.deepEqual(d.bridge.actions().at(-1), { action: 'stop', run: d.bridge.runs[0]!.id, if_rev: 1 });
        assert.equal(d.shown().run!.state, 'stopped');
        d.desk.leave_run(key);
        await d.desk.start(key);
        d.bridge.state.refuse = { status: 422, body: { ok: false, code: 'run_over', error: 'the playbook run has ended' } };
        await d.desk.stop(key);
        assert.equal(d.shown().problem, null);
        d.bridge.state.lose_answer = true;
        await d.desk.stop(key);
        assert.match(d.shown().problem!, /may have stopped/);
        await settle();
        assert.equal(d.shown().run!.state, 'stopped');
        assert.equal(d.bridge.playbooks.find((one) => one.id === id)!.open_run, null);
    });

    test('a RUN with no answer is never sent again: its notes stay until the run shows', async () => {
        const d = await desk_on();
        const { key } = d.shown();
        d.desk.note(key, { run: 'Mind the frost', steps: {} });
        d.bridge.state.down = true;
        await d.desk.start(key);
        assert.match(d.shown().problem!, /Nothing was started|may have started/);
        assert.equal(d.shown().notes.run, 'Mind the frost');
        d.bridge.state.down = false;
        d.bridge.state.lose_answer = true;
        const started = d.desk.start(key);
        await started;
        assert.equal(d.bridge.runs.length, 1);
        await settle();
        assert.equal(d.shown().run!.id, d.bridge.runs[0]!.id);
        assert.equal(d.shown().problem, null);
        assert.equal(d.shown().notes.run, '');
        await d.poll();
        assert.equal(d.bridge.actions().filter(({ action }) => action === 'run').length, 1);
    });

    test('a second parallel RUN with a lost reply is identified even beside a newer sibling', async () => {
        const d = await desk_on([{ ...SYNC, parallel: true }]);
        const { key, id } = d.shown();
        await d.desk.start(key);
        const first = d.shown().run!;
        d.bridge.state.lose_answer = true;
        await d.desk.start(key);
        const second = d.bridge.runs[0]!;
        d.bridge.start(id!);
        await settle();
        await d.poll();
        assert.notEqual(first.request_id, second.request_id);
        assert.equal(d.shown().run?.id, second.id);
        assert.equal(d.shown().open_runs.length, 3);
        await d.desk.show_run(first.id);
        await d.poll();
        await d.desk.stop(key);
        assert.equal(d.shown().run?.id, first.id);
        assert.equal(second.state, 'open');
    });

    test('a RUN of a playbook that moved on starts nothing, and shows what is there now', async () => {
        const d = await desk_on();
        const { key, id } = d.shown();
        d.bridge.write({ ...UPDATE, title: 'Changed' }, id!);
        d.desk.note(key, { run: 'Careful', steps: {} });
        await d.desk.start(key);
        assert.equal(d.bridge.runs.length, 0);
        assert.equal(d.shown().title, 'Changed');
        assert.match(d.shown().problem!, /changed somewhere else/);
        assert.equal(d.shown().notes.run, 'Careful');
    });

    test('a RUN while another page has one open shows that one', async () => {
        const d = await desk_on();
        const run = d.bridge.start(d.shown().id!);
        await d.desk.start(d.shown().key);
        assert.equal(d.shown().run!.id, run.id);
        assert.match(d.shown().problem!, /open already/);
    });

    test('a refused RUN names the steps by their titles', async () => {
        const d = await desk_on();
        d.bridge.state.refuse = { status: 422, body: { ok: false, code: 'unknown_directory', error: 'not a saved launch directory', steps: ['moss'] } };
        await d.desk.start(d.shown().key);
        assert.equal(d.shown().problem, 'Nothing was started: not a saved launch directory (Update the server)');
    });
});

test('the skills of a directory are read when asked, also while a save ends, and a failed read keeps what was there', async () => {
    const d = await desk_on();
    const tidy = { name: 'tidy', about: 'Tidy up.', from: 'directory', partial: false } as const;
    d.bridge.state.skills = { [FERN]: [tidy] };
    assert.equal(d.desk.view().skills.size, 0);
    d.type('Update now');
    d.desk.save_now();
    await Promise.all([d.desk.look_up(FERN), d.desk.look_up(MOSS), settle()]);
    assert.deepEqual([...d.desk.view().skills], [[FERN, [tidy]], [MOSS, []]]);
    d.bridge.state.down = true;
    await d.desk.look_up(FERN);
    d.bridge.state.down = false;
    await d.desk.look_up('/garden/unsaved');
    assert.deepEqual([...d.desk.view().skills.keys()], [FERN, MOSS]);
    assert.equal(d.desk.view().status, 'ready');
    d.page.visible = false;
    const asked = d.bridge.log.length;
    await d.desk.look_up(FERN);
    assert.equal(d.bridge.log.length, asked);
});

describe('a run the page is sent to', () => {
    async function two_runs() {
        const d = await desk_on([SYNC, UPDATE]);
        const id = d.desk.view().books.find(({ title }) => title === SYNC.title)!.id!;
        const old = d.bridge.start(id);
        for (const step of ['fern', 'cedar']) {
            d.bridge.move(old, step, { state: 'running' });
            d.bridge.move(old, step, { state: 'done' });
        }
        return { ...d, id, old };
    }

    test('it is shown on the board of its playbook, and goes on moving', async () => {
        const d = await two_runs();
        const run = d.bridge.start(d.id);
        assert.equal(d.shown().title, UPDATE.title);
        assert.equal(await d.desk.show_run(run.id), null);
        await settle();
        assert.deepEqual([d.shown().id, d.shown().run!.id, d.shown().state], [d.id, run.id, 'running']);
        d.bridge.move(run, 'fern', { state: 'running', needs: 'asks', line: 'Which branch?' });
        await d.poll();
        assert.equal(d.shown().run!.steps[0]!.line, 'Which branch?');
        assert.equal(d.shown().state, 'needs you');
    });

    test('one that is over stays, beside a newer one that is open, until it is put away', async () => {
        const d = await two_runs();
        const newer = d.bridge.start(d.id);
        await d.desk.show_run(d.old.id);
        await d.poll();
        await d.poll();
        assert.deepEqual([d.shown().run!.id, d.shown().run!.state], [d.old.id, 'done']);
        d.desk.leave_run(d.shown().key);
        await settle();
        assert.equal(d.shown().run!.id, newer.id);
    });

    test('one of an archived playbook is shown with its own title, and nothing of it is left once it is put away', async () => {
        const d = await two_runs();
        d.bridge.playbooks.splice(d.bridge.playbooks.findIndex(({ id }) => id === d.id), 1);
        await d.poll();
        assert.equal(d.desk.view().books.length, 1);
        await d.desk.show_run(d.old.id);
        await d.poll();
        assert.deepEqual([d.shown().title, d.shown().steps, d.shown().run!.id], [SYNC.title, SYNC.steps.length, d.old.id]);
        d.desk.leave_run(d.shown().key);
        assert.equal(d.desk.view().books.length, 1);
        assert.equal(d.shown().title, UPDATE.title);
    });

    test('one that is not there, or cannot be read, says so and moves nothing', async () => {
        const d = await two_runs();
        assert.match((await d.desk.show_run('RUN-0000dead'))!, /not on this bridge/);
        d.bridge.state.down = true;
        assert.match((await d.desk.show_run(d.old.id))!, /could not be read/);
        assert.deepEqual([d.shown().title, d.shown().run], [UPDATE.title, null]);
    });

    test('a playbook is shown by its id, one made since the last read too, and one that is not there says so', async () => {
        const d = await two_runs();
        assert.equal(await d.desk.show_playbook(d.id), null);
        assert.equal(d.shown().id, d.id);
        const newer = d.bridge.write(structuredClone(UPDATE));
        assert.equal(await d.desk.show_playbook(newer.id), null);
        assert.equal(d.shown().id, newer.id);
        assert.match((await d.desk.show_playbook('P-0000dead'))!, /not on this bridge/);
        d.bridge.state.down = true;
        assert.match((await d.desk.show_playbook('P-0000dead'))!, /could not be read/);
        assert.equal(d.shown().id, newer.id);
    });

    test('a playbook that is picked while the run is on its way wins', async () => {
        const d = await two_runs();
        const asked = d.desk.show_run(d.old.id);
        d.desk.show(d.shown().key);
        assert.equal(await asked, null);
        await settle();
        assert.deepEqual([d.shown().title, d.shown().run], [UPDATE.title, null]);
    });
});

test('a hidden page reads nothing and holds no stream', async () => {
    const d = await desk_on();
    d.bridge.start(d.shown().id!);
    await d.poll();
    assert.equal(d.page.streams, 1);
    d.page.visible = false;
    d.desk.refresh();
    const before = d.bridge.log.length;
    await d.poll();
    assert.equal(d.bridge.log.length, before);
    assert.equal(d.page.streams, 0);
});

test('a playbook with an open run is the one that is shown first, and another one can be picked', async () => {
    const bridge = await desk_on();
    const other = bridge.desk.view().books[1]!;
    bridge.desk.show(other.key);
    await settle();
    assert.equal(bridge.shown().editor!.body.title, SYNC.title);
    assert.deepEqual(bridge.desk.view().directories.slice(0, 2), [FERN, MOSS]);
});

describe('drafts', () => {
    const changed_body = { ...structuredClone(UPDATE), title: 'Update everything' };

    async function draft_on(change = true) {
        const d = await desk_on();
        const update = d.bridge.playbooks[0]!;
        const draft = d.bridge.propose(structuredClone(changed_body), change ? update.id : undefined);
        await d.poll();
        d.desk.show(draft.id);
        await settle();
        const accepts = () => d.bridge.actions().filter(({ action }) => action === 'accept');
        const edit = () => {
            d.desk.edit_draft(draft.id, true);
            d.type('My own title');
        };
        return { ...d, draft, id: update.id, accepts, edit };
    }

    test('one is listed beside the playbooks, read with the version it changes, and is never saved', async () => {
        const d = await draft_on();
        const { books, drafts } = d.desk.view();
        assert.deepEqual([books.length, drafts.length], [2, 1]);
        const { draft, editor } = d.shown();
        assert.deepEqual(draft!.of, { title: UPDATE.title, rev: 1 });
        assert.deepEqual([draft!.by, draft!.base, draft!.moved_to, draft!.editing], ['vc-9', UPDATE, null, false]);
        assert.deepEqual(editor!.body, changed_body);
        d.type('Not yet'); // before EDIT FIRST nothing can be changed
        assert.deepEqual(d.shown().editor!.body, changed_body);
        d.edit();
        await d.rest();
        d.desk.save_now(d.draft.id);
        await settle();
        assert.deepEqual(d.saves(), []);
        assert.ok(d.shown().draft!.edited && d.desk.unsaved());
    });

    test('ACCEPT with no edit sends none, and what is kept is byte for byte what was shown', async () => {
        for (const change of [true, false]) {
            const d = await draft_on(change);
            const shown = JSON.stringify(d.shown().editor!.body);
            await d.desk.accept(d.draft.id);
            await settle();
            assert.deepEqual(d.accepts(), [{ action: 'accept', draft: d.draft.id, if_rev: change ? 1 : 0 }]);
            assert.equal(JSON.stringify(d.bridge.playbooks.find(({ id }) => id === d.shown().id)!.body), shown);
            assert.equal(d.shown().draft, null);
            assert.equal(d.shown().id === d.id, change);
            assert.match(d.shown().notice!, /^Accepted/);
            assert.deepEqual(d.desk.view().drafts, []);
            assert.equal(d.desk.view().books.length, change ? 2 : 3);
        }
    });

    test('EDIT FIRST accepts what was edited, and an edit taken back is no edit', async () => {
        const d = await draft_on();
        d.edit();
        d.desk.edit(d.draft.id, undo(d.shown().editor!));
        assert.equal(d.shown().draft!.edited, false);
        d.type('My own title');
        await d.desk.accept(d.draft.id);
        assert.deepEqual(d.accepts(), [{ action: 'accept', draft: d.draft.id, if_rev: 1, body: { ...changed_body, title: 'My own title' } }]);
        assert.equal(d.bridge.playbooks[0]!.body.title, 'My own title');
    });

    test('one whose playbook changed since is refused, and stays with its edit and what it was written against', async () => {
        const d = await draft_on();
        d.edit();
        d.bridge.write({ ...UPDATE, summary: 'Weekly' }, d.id);
        await d.desk.accept(d.draft.id); // before a poll has said so
        await settle();
        const { draft, editor } = d.shown();
        assert.deepEqual([draft!.moved_to, draft!.base, draft!.base_rev, draft!.gone], [2, UPDATE, 1, false]);
        assert.equal(editor!.body.title, 'My own title');
        assert.equal(d.bridge.drafts.length, 1);
        assert.equal(d.bridge.playbooks[0]!.rev, 2);
    });

    test('a drag elsewhere keeps EDIT FIRST available until the work changes', async () => {
        const d = await draft_on();
        d.edit();
        const moved = move_steps({ body: UPDATE }, ['fern'], { x: 60, y: -50 }).body;
        d.bridge.write(moved, d.id);
        await d.poll();
        assert.equal(d.shown().draft!.moved_to, null);
        assert.equal(d.shown().editor!.body.title, 'My own title');
        d.bridge.write({ ...moved, steps: [...moved.steps].reverse() }, d.id);
        await d.poll();
        assert.equal(d.shown().draft!.moved_to, 3);
        await d.desk.accept(d.draft.id);
        assert.deepEqual(d.accepts(), []);
    });

    test('a draft first read after a move compares against its retained base', async () => {
        const d = await desk_on();
        const id = d.bridge.playbooks[1]!.id;
        const draft = d.bridge.propose(structuredClone(SYNC), id);
        d.bridge.write(move_steps({ body: SYNC }, ['cedar'], { x: 50, y: 100 }).body, id);
        await d.poll();
        d.desk.show(draft.id);
        await settle();
        assert.equal(d.shown().draft!.moved_to, null);
        assert.deepEqual(d.shown().draft!.base, SYNC);
    });

    test('a version that is not kept any more is replaced by the one there is now, and that is said', async () => {
        const d = await desk_on();
        const { id } = d.bridge.playbooks[0]!;
        const draft = d.bridge.propose(structuredClone(changed_body), id);
        const now = d.bridge.write({ ...UPDATE, summary: 'Weekly' }, id);
        d.bridge.bodies.delete(`${id}/1`);
        await d.poll();
        d.desk.show(draft.id);
        await settle();
        const { base, base_rev, moved_to } = d.shown().draft!;
        assert.deepEqual([base, base_rev, moved_to], [now.body, 2, 2]);
    });

    test('a lost answer is not sent again: the draft says that it is gone, with the edit still here', async () => {
        const d = await draft_on();
        d.edit();
        d.bridge.state.lose_answer = true;
        await d.desk.accept(d.draft.id);
        await settle();
        assert.equal(d.accepts().length, 1);
        const { draft, editor, problem } = d.shown();
        assert.deepEqual([draft!.gone, editor!.body.title, problem], [true, 'My own title', null]);
        await d.desk.accept(d.draft.id);
        assert.equal(d.accepts().length, 1);
    });

    test('one that was settled elsewhere is said to be gone, by the read or by ACCEPT', async () => {
        const d = await draft_on();
        d.bridge.drafts.splice(0);
        await d.desk.accept(d.draft.id); // before a poll has said so
        assert.deepEqual([d.shown().draft!.gone, d.shown().problem], [true, null]);

        const late = await desk_on();
        const draft = late.bridge.propose(structuredClone(changed_body));
        await late.poll();
        late.bridge.drafts.splice(0);
        late.desk.show(draft.id);
        await settle();
        assert.deepEqual([late.shown().draft!.gone, late.shown().editor], [true, null]);
    });

    test('a listed draft can disappear before its body is read', async () => {
        const d = await desk_on();
        const draft = d.bridge.propose(structuredClone(changed_body));
        await d.poll();
        d.bridge.state.draft_answer = { status: 200, body: { draft: null } };
        d.desk.show(draft.id);
        await settle();
        assert.ok(d.bridge.log.some(entry => entry.query.draft === draft.id));
        assert.deepEqual([d.shown().draft!.gone, d.shown().editor], [true, null]);
    });

    test('a draft read during an outage reports the failure and recovers when the list returns', async () => {
        const d = await desk_on();
        const draft = d.bridge.propose(structuredClone(changed_body));
        await d.poll();
        d.bridge.state.draft_answer = { status: 503, body: {} };
        d.desk.show(draft.id);
        await settle();
        assert.match(desk_problem(d.desk.view())!, /out of date/);
        d.bridge.state.draft_answer = null;
        await d.poll();
        assert.deepEqual(d.shown().editor!.body, changed_body);
        assert.equal(desk_problem(d.desk.view()), null);
    });

    test('nothing is accepted before it could be compared', async () => {
        const d = await desk_on();
        // Not the one on the board: a draft of that one is read with it.
        const { id } = d.bridge.playbooks[1]!;
        const draft = d.bridge.propose(structuredClone(changed_body), id);
        await d.poll();
        d.bridge.state.down = true;
        d.desk.show(draft.id);
        await settle();
        await d.desk.accept(draft.id);
        assert.equal(d.shown().draft!.base, undefined);
        assert.ok(!d.bridge.actions().some(({ action }) => action === 'accept'));
    });

    test('DISCARD deletes it and goes back to the playbook it was for', async () => {
        const d = await draft_on();
        await d.desk.discard(d.draft.id);
        await settle();
        assert.deepEqual([d.bridge.drafts, d.desk.view().drafts, d.shown().id], [[], [], d.id]);
        assert.equal(d.bridge.playbooks[0]!.rev, 1);
    });
});

describe('a draft of the playbook on the board', () => {
    const weed = { ...structuredClone(UPDATE.steps[0]!), id: 'weed', title: 'Weed it', after: ['fern'] };
    /** A new step that the operator's own one is to wait for, beside one that is reworded. */
    const asked: PlaybookBody = {
        ...structuredClone(UPDATE),
        steps: [UPDATE.steps[0]!, { ...UPDATE.steps[1]!, title: 'Update the server twice' }, { ...UPDATE.steps[2]!, after: ['fern', 'moss', 'weed'] }, weed],
    };
    async function proposed_on(running: boolean) {
        const d = await desk_on();
        const { id } = d.bridge.playbooks[0]!;
        const run = running ? d.bridge.start(id) : null;
        const draft = d.bridge.propose(structuredClone(asked), id);
        await d.poll();
        await d.poll();
        const list = () => proposals(d.shown(), d.desk.view().drafts);
        return { ...d, id, run, draft, list, joins: () => d.bridge.actions().filter(({ action }) => action === 'join') };
    }

    test('it is read while the playbook is shown, and its new step is a ghost with its lines', async () => {
        const { list, shown, draft, id } = await proposed_on(false);
        assert.equal(shown().id, id);
        const [one] = list();
        const ghost = `ghost/${draft.id}/weed`;
        assert.deepEqual(one!.ghosts.map(({ id: is, of }) => [is, of]), [[ghost, 'weed']]);
        assert.deepEqual(one!.edges.map(({ source, target }) => [source, target]), [[ghost, 'review'], ['fern', ghost]]);
        assert.deepEqual([...touched(list())], [['moss', 'changed'], ['review', 'changed']]);
        // No card lies under it: its place is that of the step it was copied from.
        assert.notDeepEqual(one!.ghosts[0]!.step.position, UPDATE.steps[0]!.position);
    });

    test('a proposed loop uses ghost ids only for its new cards', async () => {
        const base = structuredClone(LOOPED);
        base.steps = base.steps.slice(0, 2);
        const d = await desk_on([base]);
        const draft = d.bridge.propose(structuredClone(LOOPED), d.shown().id!);
        await d.poll();
        const [one] = proposals(d.shown(), d.desk.view().drafts);
        const ghost = `ghost/${draft.id}/`;
        assert.deepEqual(one!.loops.map(({ source, target, cards }) => [source, target, cards]), [
            [ghost + 'taste', 'fix', ['fix', ghost + 'look', ghost + 'taste']],
        ]);
    });

    test('a join conflict shows the new run and keeps the draft for another decision', async () => {
        const { desk, bridge, draft, run, shown, list } = await proposed_on(true);
        bridge.move(run!, 'fern', { state: 'running' });
        bridge.state.refuse = { status: 409, body: { ok: false, code: 'stale_rev', error: 'run changed', run } };
        await desk.join(draft.id, false);
        assert.match(list()[0]!.problem!, /run changed/);
        assert.equal(shown().run!.steps[0]!.state, 'running');
        assert.equal(bridge.drafts[0]!.id, draft.id);
    });

    test('dragging cards keeps the preview through autosave and polling', async () => {
        const { desk, bridge, id, shown, rest, poll, list, draft } = await proposed_on(false);
        desk.edit(id, move_steps(shown().editor!, ['fern', 'review'], { x: 37, y: -280 }));
        await rest();
        await poll();
        assert.equal(list()[0]!.draft.moved_to, null);
        assert.deepEqual(list()[0]!.ghosts.map(({ of }) => of), ['weed']);
        await desk.accept(draft.id);
        assert.deepEqual(bridge.actions().at(-1), { action: 'accept', draft: draft.id, if_rev: 2 });
        assert.equal(shown().editor!.body.steps.at(-1)!.id, 'weed');
    });

    test('accepting during a drag save uses the revision just saved', async () => {
        const { desk, bridge, draft, id, shown } = await proposed_on(false);
        desk.edit(id, move_steps(shown().editor!, ['fern'], { x: 80, y: 40 }));
        await desk.accept(draft.id);
        assert.deepEqual(bridge.actions().map(({ action }) => action), ['save', 'accept']);
        assert.equal(bridge.drafts.length, 0);
    });

    test('it joins the open run alone: the run grows, and the playbook and its board stay', async () => {
        const { desk, joins, bridge, draft, run, list, shown } = await proposed_on(true);
        assert.deepEqual(list()[0]!.joined!.waits, ['review']);
        await desk.join(draft.id, false);
        await settle();
        assert.deepEqual(joins(), [{ action: 'join', draft: draft.id, run: run!.id, if_rev: 1, waits: ['review'], save: false }]);
        assert.deepEqual(shown().run!.body.steps.map(({ id, title }) => [id, title]).slice(1), [
            ['moss', 'Update the server'], ['review', 'Review both changes'], ['weed', 'Weed it'],
        ]);
        assert.deepEqual([shown().run!.added, shown().notice, list()], [[{ step: 'weed', saved_as: null }], '1 step added to this run only.', []]);
        assert.equal(bridge.playbooks[0]!.rev, 1);
    });

    test('approved for both, it is the next version as well', async () => {
        const { desk, bridge, draft, shown } = await proposed_on(true);
        await desk.join(draft.id, true);
        await settle();
        assert.deepEqual([bridge.playbooks[0]!.rev, shown().run!.added], [2, [{ step: 'weed', saved_as: 'weed' }]]);
        assert.deepEqual(bridge.playbooks[0]!.body, asked);
    });

    test('a refused one stays with its reason, and one that is stale has no ghost', async () => {
        const { desk, bridge, draft, list, poll, id } = await proposed_on(true);
        bridge.state.refuse = { status: 422, body: { ok: false, code: 'bad_state', error: 'a step has begun' } };
        await desk.join(draft.id, false);
        await settle();
        assert.match(list()[0]!.problem!, /Nothing was added: a step has begun/);
        bridge.write({ ...UPDATE, summary: 'Weekly' }, id);
        await poll();
        assert.deepEqual([list()[0]!.draft.moved_to, list()[0]!.ghosts, list()[0]!.joined, touched(list()).size], [2, [], null, 0]);
    });

    test('an edit of the board goes out before the approval, which is then for the version before', async () => {
        const { desk, bridge, draft, id, type, shown, list } = await proposed_on(false);
        type('Update all');
        await desk.accept(draft.id);
        await settle();
        // Nothing is lost: the edit is saved, the draft still waits, and the board is in no conflict.
        assert.deepEqual(bridge.actions().map(({ action }) => action), ['save']);
        assert.deepEqual([bridge.playbooks[0]!.body.title, shown().save.status, shown().id], ['Update all', 'saved', id]);
        assert.match(list()[0]!.problem!, /your own edit was saved first. Ask for this again/);
        assert.equal(list()[0]!.draft.moved_to, 2);
    });

    test('nothing is approved over an edit that cannot be saved', async () => {
        const { desk, bridge, draft, type, list } = await proposed_on(false);
        type('Update all');
        bridge.state.refuse = { status: 503, body: { ok: false, code: 'unavailable', error: 'no room' } };
        await desk.accept(draft.id);
        await settle();
        assert.equal(bridge.actions().some(({ action }) => action === 'accept'), false);
        assert.match(list()[0]!.problem!, /your last edit of this playbook is not saved yet/);
    });

    test('a second request that builds on a step of the run alone shows its own step only, on a free place', async () => {
        const { desk, bridge, draft, id, list, poll } = await proposed_on(true);
        await desk.join(draft.id, false);
        const mulch = { ...structuredClone(weed), id: 'mulch', title: 'Mulch it', after: ['weed'] };
        bridge.propose({ ...structuredClone(UPDATE), steps: [...structuredClone(UPDATE.steps), structuredClone(weed), mulch] }, id);
        await poll();
        await poll();
        const [one] = list();
        assert.deepEqual(one!.ghosts.map(({ of }) => of), ['mulch']);
        assert.deepEqual(one!.edges.map(({ source }) => source), ['weed']);
        const { steps } = one!.joined!.body;
        assert.equal(new Set(steps.map(({ position: { x, y } }) => `${x} ${y}`)).size, steps.length);
    });

    test('a run that got a step somewhere else shows it', async () => {
        const { run, poll, shown } = await proposed_on(true);
        run!.body = { ...run!.body, steps: [...run!.body.steps, { ...weed, id: 'later' }] };
        run!.steps.push({ ...structuredClone(run!.steps.at(-1)!), step: 'later' });
        run!.added = [{ step: 'later', saved_as: null }];
        await poll();
        assert.equal(shown().run!.body.steps.at(-1)!.id, 'later');
    });

    test('a session that was asked keeps the page on the events, and ends when it is told to', async () => {
        const d = await desk_on();
        assert.equal(d.page.streams, 0);
        const { session } = (await d.desk.describe('Weed it once.', FERN, d.shown().key)) as { session: string };
        await d.poll();
        assert.deepEqual([d.page.streams, d.desk.view().writers[0]!.playbook], [1, d.shown().id]);
        assert.equal(await d.desk.end_chat(session), null);
        await settle();
        assert.deepEqual([d.page.streams, d.desk.view().writers], [0, []]);
    });
});

describe('ARCHIVE', () => {
    test('it saves what was typed, takes the playbook out of the list, and BRING BACK returns it whole', async () => {
        const d = await desk_on();
        d.type('Update all');
        const { key, id } = d.shown();
        await d.desk.archive(key);
        await settle();
        assert.deepEqual(d.bridge.actions().map(({ action }) => action), ['save', 'archive']);
        assert.deepEqual([d.desk.view().books.map(({ title }) => title), d.desk.view().archived, d.shown().title], [[SYNC.title], 1, SYNC.title]);
        const read = await d.desk.archived_books();
        assert.ok(read.kind === 'ok');
        assert.deepEqual(read.reply.playbooks.map((row) => [row.id, row.title, row.rev]), [[id, 'Update all', 2]]);
        assert.equal(await d.desk.unarchive(id!, 2), null);
        await settle();
        assert.deepEqual([d.shown().id, d.shown().title, d.shown().rev, d.desk.view().archived], [id, 'Update all', 3, 0]);
        assert.equal(d.desk.view().books.length, 2);
    });

    test('the last one leaves an empty list', async () => {
        const d = await desk_on([UPDATE]);
        await d.desk.archive(d.shown().key);
        await settle();
        assert.deepEqual([d.desk.view().books, d.desk.view().shown, d.desk.view().archived], [[], null, 1]);
    });

    test('one that a run was started of, or that was changed, somewhere else stays and says why', async () => {
        const d = await desk_on();
        const { key, id } = d.shown();
        d.bridge.write({ ...UPDATE, title: 'Theirs' }, id!);
        await d.desk.archive(key);
        assert.match(d.shown().problem!, /changed somewhere else/);
        assert.equal(d.shown().title, 'Theirs');
        const run = d.bridge.start(id!);
        await d.desk.archive(key);
        assert.match(d.shown().problem!, /Stop it first/);
        assert.equal(d.shown().run!.id, run.id);
        assert.equal(d.desk.view().archived, 0);
    });

    test('nothing is archived while the last change cannot be saved, or when it is refused', async () => {
        const d = await desk_on();
        d.bridge.state.refuse = { status: 422, body: { ok: false, code: 'full', error: 'no room' } };
        await d.desk.archive(d.shown().key);
        assert.match(d.shown().problem!, /Nothing was archived: no room/);
        d.type('Update all');
        d.bridge.state.down = true;
        await d.desk.archive(d.shown().key);
        assert.match(d.shown().problem!, /not saved yet/);
        assert.equal(d.shown().title, 'Update all');
        assert.ok(!d.bridge.playbooks.some(({ archived }) => archived));
    });

    test('a lost answer claims nothing, and the next press finds it archived', async () => {
        const d = await desk_on();
        const { key, id } = d.shown();
        d.bridge.state.lose_answer = true;
        await d.desk.archive(key);
        assert.match(d.shown().problem!, /may be archived/);
        await settle();
        assert.equal(d.desk.view().archived, 1);
        await d.desk.archive(key);
        await settle();
        assert.deepEqual([d.shown().title, d.desk.view().archived], [SYNC.title, 1]);
        d.bridge.state.lose_answer = true;
        assert.match((await d.desk.unarchive(id!, 1))!, /No answer/);
        await settle();
        assert.deepEqual([d.desk.view().books.length, d.desk.view().archived], [2, 0]);
        assert.match((await d.desk.unarchive(id!, 1))!, /changed somewhere else/);
    });
});

describe('DELETE', () => {
    test('it sends one request, saves nothing first, and shows the neighbour', async () => {
        const d = await desk_on();
        const { key, id } = d.shown();
        d.type('Not worth keeping');
        await d.desk.remove(key);
        await d.rest();
        assert.deepEqual(d.bridge.actions(), [{ action: 'delete', id, if_rev: 1 }]);
        assert.deepEqual([d.desk.view().books.map(({ title }) => title), d.shown().title, d.desk.unsaved()], [[SYNC.title], SYNC.title, false]);
    });

    test('a refusal keeps what was typed, says why, and saves it after all', async () => {
        const d = await desk_on();
        d.type('Update all');
        d.bridge.state.refuse = { status: 422, body: { ok: false, code: 'session_alive', error: 'a session is still at work' } };
        await d.desk.remove(d.shown().key);
        assert.match(d.shown().problem!, /Nothing was deleted: a session is still at work/);
        await settle();
        assert.deepEqual([d.shown().title, d.shown().save.status, d.bridge.playbooks[0]!.body.title], ['Update all', 'saved', 'Update all']);
    });

    test('one that moved on, or runs, somewhere else stays; what was typed becomes a conflict to settle', async () => {
        const d = await desk_on();
        const { key, id } = d.shown();
        d.bridge.write({ ...UPDATE, title: 'Theirs' }, id!);
        await d.desk.remove(key);
        assert.match(d.shown().problem!, /changed somewhere else/);
        assert.equal(d.shown().title, 'Theirs');
        d.type('Mine');
        d.bridge.write({ ...UPDATE, title: 'Theirs again' }, id!);
        await d.desk.remove(key);
        assert.deepEqual([d.shown().save.status, d.shown().title], ['conflict', 'Mine']);
        d.desk.keep(key, 'theirs');
        const run = d.bridge.start(id!);
        await d.desk.remove(key);
        assert.match(d.shown().problem!, /Stop it first/);
        assert.equal(d.shown().run!.id, run.id);
        assert.equal(d.bridge.playbooks.length, 2);
    });

    test('a lost answer claims nothing, and the next press finds it gone', async () => {
        const d = await desk_on();
        const { key } = d.shown();
        d.bridge.state.lose_answer = true;
        await d.desk.remove(key);
        assert.match(d.shown().problem!, /may be deleted/);
        await d.desk.remove(key);
        assert.equal(d.shown().title, SYNC.title);
    });

    test('with tmux unread, or an odd answer, nothing is claimed either', async () => {
        const d = await desk_on();
        d.bridge.state.refuse = { status: 503, body: { ok: false, error: 'tmux did not answer' } };
        await d.desk.remove(d.shown().key);
        assert.match(d.shown().problem!, /could not read tmux. Nothing was deleted/);
        d.bridge.state.refuse = { status: 200, body: {} };
        await d.desk.remove(d.shown().key);
        assert.match(d.shown().problem!, /may be deleted/);
    });

    test('a new one that the store never took goes with no request, and one nobody knows of stays', async () => {
        const d = await desk_on([UPDATE]);
        d.bridge.state.refuse = { status: 507, body: { ok: false, code: 'full', error: 'no room' } };
        d.desk.blank();
        await d.rest();
        assert.equal(d.shown().save.status, 'failed');
        await d.desk.remove(d.shown().key);
        assert.deepEqual([d.shown().title, d.desk.view().books.length], [UPDATE.title, 1]);
        d.desk.blank();
        d.bridge.state.lose_answer = true;
        const { key } = d.shown();
        const saving = d.rest();
        await d.desk.remove(key);
        await saving;
        assert.ok(!d.bridge.actions().some(({ action }) => action === 'delete'));
    });

    test('a save that is out ends first, and no other one follows it', async () => {
        const d = await desk_on();
        const { key, id } = d.shown();
        let go = () => {};
        d.bridge.state.hold = new Promise<void>((resolve) => (go = resolve));
        d.type('One');
        await d.rest();
        d.type('Two');
        const removing = d.desk.remove(key);
        d.bridge.state.hold = null;
        go();
        await removing;
        await d.rest();
        assert.deepEqual(d.bridge.actions().map((sent) => [sent.action, 'if_rev' in sent && sent.if_rev]), [['save', 1], ['delete', 2]]);
        assert.ok(!d.bridge.playbooks.some((one) => one.id === id));
    });

    test('an archived one is deleted from the archive, and a refusal leaves it there', async () => {
        const d = await desk_on();
        const { key, id } = d.shown();
        await d.desk.archive(key);
        assert.match((await d.desk.remove_archived(id!, 7))!, /changed somewhere else/);
        assert.equal(d.desk.view().archived, 1);
        assert.equal(await d.desk.remove_archived(id!, 1), null);
        await settle();
        assert.deepEqual([d.desk.view().archived, d.bridge.playbooks.length], [0, 1]);
    });
});

describe('DESCRIBE IT', () => {
    test('a change saves what is on the board first, and names that rev', async () => {
        const d = await desk_on();
        d.type('Update all');
        const { key, id } = d.shown();
        assert.deepEqual(await d.desk.describe('Add a step.', FERN, key), { session: 'vc-7' });
        assert.deepEqual(d.bridge.actions().at(-1), { action: 'describe', about: 'Add a step.', directory: FERN, id, if_rev: 2 });
        await d.desk.describe('Water it.', MOSS, null);
        assert.deepEqual(d.bridge.actions().at(-1), { action: 'describe', about: 'Water it.', directory: MOSS, if_rev: 0 });
    });

    test('its session is listed until its draft comes, on a page that was opened since as well', async () => {
        const d = await desk_on();
        assert.deepEqual(d.desk.view().writers, []);
        await d.desk.describe('Water it.', MOSS, null);
        await d.poll();
        assert.deepEqual(d.desk.view().writers, [{ session: 'vc-7', label: 'playbook-draft', state: 'writing', playbook: null, drafted: false }]);
        d.bridge.state.writers[0]!.state = 'asks';
        await d.poll();
        assert.equal(d.desk.view().writers[0]!.state, 'asks');
        d.bridge.state.writers = [];
        await d.poll();
        assert.deepEqual(d.desk.view().writers, []);
    });

    test('every failure says whether something may have started, and nothing is sent twice', async () => {
        const d = await desk_on();
        const sent = () => d.bridge.actions().filter(({ action }) => action === 'describe').length;
        const said = async (change: string | null = null) => {
            const answer = await d.desk.describe('Water it.', FERN, change);
            return 'error' in answer ? answer.error : '';
        };
        d.bridge.state.starts = null;
        assert.match(await said(), /^Nothing was started: refused: cannot_start/);
        d.bridge.state.starts = 'vc-7';
        d.bridge.state.lose_answer = true;
        assert.match(await said(), /may have started/);
        assert.equal(sent(), 2);
        const sync = d.bridge.playbooks[1]!;
        d.bridge.write({ ...SYNC, summary: 'Weekly' }, sync.id);
        assert.match(await said(sync.id), /^Nothing was started: that playbook was changed/);
        assert.match(await said('gone'), /^Nothing was started/);
        assert.equal(sent(), 3);
    });
});
