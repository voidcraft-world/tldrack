import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { lead_run_schema, session_lead_schema } from '../src/lead.ts';

/** An overdue wake on the wire (`bridge/tldrack/lead/stall.py`): additive, so an older bridge still reads. */
describe('an overdue LEAD wake', () => {
    const stalled = {
        since: 1764300000, opened_at: 1764300300, events: 3, reason: 'a draft is in the input box',
        paged: 'sent', page_error: null,
    };
    const wake = {
        event: 41, kind: 'ready', step_id: 'S2', events: 3, since: 1764300000, age: 420,
        reason: 'queued, not tried yet', tried: false,
    };
    const run = {
        id: 'R1128-a592', title: 'Wave 2', state: 'open', lead_session: 'lead-one', lead_live: true, profile: null,
        plan_path: null, created_at: 1764300000, steps: [], decisions: [],
    };

    it('rides the lead row and the run', () => {
        assert.deepEqual(session_lead_schema.parse({ run: 'R1128-a592', open_decisions: 0, stalled }).stalled, stalled);
        const parsed = lead_run_schema.parse({ ...run, wake, stalled });
        assert.equal(parsed.wake?.reason, 'queued, not tried yet');
        assert.equal(parsed.stalled?.paged, 'sent');
        const held = session_lead_schema.parse({ run: null, open_decisions: 0, stalled: { ...stalled, paged: 'held', page_error: 'budget' } });
        assert.equal(held.stalled?.paged, 'held', "a spent day's budget holds the page, it does not fail it");
    });

    it('reads an older bridge, which sends neither, as never stalled', () => {
        assert.equal(session_lead_schema.parse({ run: null, open_decisions: 0 }).stalled, undefined);
        assert.equal(session_lead_schema.parse({ run: null, open_decisions: 0 }).last_run, undefined);
        assert.equal(lead_run_schema.parse(run).stalled, undefined);
        assert.equal(session_lead_schema.parse({ run: null, open_decisions: 0, stalled: null }).stalled, null);
    });

    it('keeps the lead row when its stall cannot be read', () => {
        const row = session_lead_schema.parse({ run: 'R1', open_decisions: 2, stalled: { since: 'soon' } });
        assert.equal(row.open_decisions, 2);
        assert.equal(row.stalled, null);
    });

    it('reads a page state it does not know as one still owed', () => {
        const later = session_lead_schema.parse({ run: 'R1', open_decisions: 0, stalled: { ...stalled, paged: 'queued' } });
        assert.equal(later.stalled?.paged, 'due');
    });
});

/** The operator's hold on the wire (`bridge/tldrack/lead/runs.py` § A HELD RUN): additive, like the stall. */
describe('a held LEAD run', () => {
    it('only trusts a literal true for the wait and keeps the lead on malformed input', () => {
        const row = { run: 'R1', open_decisions: 0 };
        assert.equal(session_lead_schema.parse({ ...row, wait_only: true }).wait_only, true);
        assert.equal(session_lead_schema.parse({ ...row, wait_only: 'yes' }).wait_only, undefined);
        assert.equal(session_lead_schema.parse(row).wait_only, undefined);
    });

    const hold = {
        at: 1764300000, by: 'lead-one', reason: 'operator: stop after S3',
        waiting: { events: 2, questions: 1, blocking: 1, decisions: 0 },
    };
    const run = {
        id: 'R1128-a592', title: 'Wave 2', state: 'open', lead_session: 'lead-one', lead_live: true, profile: null,
        plan_path: null, created_at: 1764300000, steps: [], decisions: [],
    };

    it('rides the lead row and the run, with what waits behind it', () => {
        assert.deepEqual(session_lead_schema.parse({ run: 'R1', open_decisions: 0, hold }).hold, hold);
        assert.equal(lead_run_schema.parse({ ...run, hold }).hold?.waiting.blocking, 1);
    });

    it('reads a reason the bridge cut at 400 code points, astral ones included', () => {
        const emoji = '\u{1F6D1}'.repeat(400); // 400 code points, 800 UTF-16 units
        assert.equal(session_lead_schema.parse({ run: 'R1', open_decisions: 0, hold: { ...hold, reason: emoji } }).hold?.reason, emoji);
        const over = '\u{1F6D1}'.repeat(401);
        assert.equal(session_lead_schema.parse({ run: 'R1', open_decisions: 0, hold: { ...hold, reason: over } }).hold, null);
    });

    it('reads an older bridge as never held, and keeps the row when a hold cannot be read', () => {
        assert.equal(session_lead_schema.parse({ run: null, open_decisions: 0 }).hold, undefined);
        assert.equal(lead_run_schema.parse(run).hold, undefined);
        const row = session_lead_schema.parse({ run: 'R1', open_decisions: 3, hold: { at: 'yesterday' } });
        assert.equal(row.open_decisions, 3);
        assert.equal(row.hold, null);
    });
});
