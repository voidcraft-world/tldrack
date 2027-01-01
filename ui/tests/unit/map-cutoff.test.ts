import assert from 'node:assert/strict';
import { test } from 'node:test';
import { map_timeline_reply_schema, map_timeline_request_schema, type Moment, type TimelineReply } from '@tldrack/schemas/map-timeline.ts';
import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { end_of_day, local_day, stops, timeline_reader } from '../../src/project-map/cutoff.ts';
import { timeline_selection } from '../../src/project-map/selection.ts';

const selection = timeline_selection('prj-000000000001', null);
const empty: TimelineReply = { selection, events: [], features: [], version: 0, read_at: 100, gaps: [], tree: null, excerpt: null };

function moment(at: number | null, kind: 'merge' | 'report' = 'merge'): Moment {
    return {
        source: {
            kind,
            at,
            proof: true,
            ref: 'source-000000000001',
            locator: { step: 'S1' },
            title: 'Redraw',
            coverage: { state: 'covered', reason: null },
            standing: 'current',
            state: kind,
            link: null,
        },
        recorded: true,
        observed_at: 90,
        revision: null,
        detail: null,
        record: 'result-000000000001',
        files: [],
        more: 0,
    };
}

test('merge stops are inclusive instants with a fallback for reports and no invented dates', () => {
    assert.deepEqual(stops([moment(70), moment(30), moment(70), moment(null), moment(50, 'report')]), [30, 70]);
    assert.deepEqual(stops([moment(null), moment(60, 'report'), moment(50, 'report')]), [50, 60]);
    assert.deepEqual(stops([moment(null)]), []);
    const second = new Date(2025, 2, 9, 23, 59, 59).getTime() / 1000;
    assert.equal(end_of_day(local_day(second), second + 1), second);
    assert.equal(end_of_day(local_day(second), second - 10), second - 10);
    assert.equal(end_of_day('', second), null);
    assert.throws(() => end_of_day('2025-02-30', second));
});

test('event time may precede knowledge, and only ids travel from the file list', () => {
    const file = { id: 'file-000000000001', path: 'tests/redraw.ts', symbol: 'redraw' };
    const row = { ...moment(50), files: [file] };
    const cut = { ...selection, cutoff: 50, ref: row.record, file: file.id };
    const snapshot = { ...empty, selection: cut, events: [row] };
    assert.deepEqual(map_timeline_reply_schema.parse(snapshot), snapshot);
    for (const change of [{ cutoff: 49 }, { known_at: 89 }, { file: 'file-000000000002' }, { feature: 'feature-000000000001' }]) {
        assert.equal(map_timeline_reply_schema.safeParse({ ...snapshot, selection: { ...cut, ...change } }).success, false);
    }
    assert.equal(map_timeline_request_schema.safeParse({ ...cut, path: 'other' }).success, false);
    assert.equal(map_timeline_request_schema.safeParse({ ...cut, file: '../other' }).success, false);
    assert.equal(map_timeline_reply_schema.safeParse({ ...snapshot, events: [moment(null)] }).success, false);
});

test('redraw, later confirmation and back discard both stale success and stale failure', async () => {
    let fail!: (why: Error) => void;
    let finish!: (reply: TimelineReply) => void;
    const first = new Promise<TimelineReply>((_, reject) => {
        fail = reject;
    });
    const later = new Promise<TimelineReply>((resolve) => {
        finish = resolve;
    });
    const early = { ...empty, selection: { ...selection, cutoff: 30 }, events: [moment(30)] };
    const queue = [first, later, Promise.resolve(early)];
    const reader = timeline_reader(() => queue.shift()!);
    const old = reader.load(early.selection);
    const confirmation = reader.load({ ...selection, cutoff: 70 });
    assert.equal(await reader.load(early.selection), early);
    finish({ ...empty, events: [moment(70)] });
    fail(new Error('stale'));
    assert.equal(await old, undefined);
    assert.equal(await confirmation, undefined);
    const cancelled = timeline_reader(async () => empty);
    const pending = cancelled.load(selection);
    cancelled.cancel();
    assert.equal(await pending, undefined);
    await assert.rejects(
        timeline_reader(async () => {
            throw new Error('offline');
        }).load(selection),
        /offline/
    );
});

test('the reply must echo the requested project, reference and cutoff before it reaches the view', async (t) => {
    set_bridge_origin('https://bridge.test');
    const answers = [
        { secret: 'a'.repeat(32) },
        empty,
        { ...empty, selection: { ...selection, project: 'prj-000000000002' } },
        { ...empty, selection: { ...selection, cutoff: 50 } },
        { ...empty, events: [{ ...moment(20), observed_at: -1 }] },
    ];
    t.mock.method(globalThis, 'fetch', async () => Response.json(answers.shift()));
    const reader = timeline_reader();
    await assert.rejects(reader.load({ ...selection, file: 'unknown' }), { code: 'invalid' });
    assert.deepEqual(await reader.load(selection), empty);
    for (let n = 0; n < 3; n++) await assert.rejects(reader.load(selection), { code: 'fault' });
});
