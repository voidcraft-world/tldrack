import test from 'node:test';
import assert from 'node:assert/strict';

import { LEVEL_MARKS } from '../../src/settings/doctor-client.ts';
import { parse_features, type Feature } from '../../src/settings/features-client.ts';
import { RESTART_KEEPS } from '../../src/settings/restart-words.ts';
import { NOTE_MARKS, said_aloud } from '../../src/settings/status-notes.ts';
import {
    AUTO_UPDATE_KEY,
    NO_SWITCHES,
    UPDATE_CHECK_KEY,
    check_held,
    plan_line,
    switches_match,
    tag_tone,
    update_notes,
    update_readouts,
    update_switches,
    update_tip,
} from '../../src/settings/update-card-model.ts';
import { parse_update, type UpdateReply, type UpdateView } from '../../src/update/update-client.ts';
import { after_press, after_reply, initial_update_state, update_headline, type UpdateState } from '../../src/update/update-status.ts';

const T0 = 1_790_000_600_000; // ms; ten minutes after the default view's check
const CHECKED = 1_790_000_000;

/** An up-to-date, idle view; `over` is what a case is about. */
function view(over: Record<string, unknown> = {}): UpdateView {
    const parsed = parse_update({
        supported: true,
        branch: 'main',
        upstream: 'origin/main',
        head: '1c169f8',
        page: { id: 'page-1', source: 'current' },
        code: 'current',
        checked_at: CHECKED,
        boot_id: 'boot-1',
        ...over,
    });
    assert.ok(parsed);
    return parsed;
}
const got = (data: UpdateView): UpdateReply => ({ kind: 'view', view: data });
const seen = (data: UpdateView): UpdateState => after_reply(initial_update_state(true), got(data), T0);
const texts = (state: UpdateState): string[] => update_readouts(state, T0).map((readout) => readout.text);

test('an up-to-date checkout reads as where it is and when it was checked', () => {
    assert.deepEqual(texts(seen(view())), ['main @ 1c169f8', 'checked 10 min ago']);
    assert.deepEqual(update_notes(seen(view())), []);
});

test('behind, ahead and uncommitted counts each get a readout, with the sentence in its title', () => {
    const readouts = update_readouts(seen(view({ behind: 3, ahead: 1, dirty: 2, available: true })), T0);
    assert.deepEqual(readouts.map((readout) => readout.text), ['main @ 1c169f8', '↓ 3', '↑ 1', '± 2', 'checked 10 min ago']);
    assert.equal(readouts[1]?.tip, '3 commits behind origin/main');
    assert.equal(readouts[1]?.tone, 'warn');
    assert.equal(readouts[3]?.tip, '2 tracked files with an uncommitted change');
});

test('a stale page or bridge is a readout, and a checkout nothing checks on a timer says so in the title', () => {
    const state = seen(view({ page: { id: 'page-1', source: 'stale' }, code: 'stale', available: true, checks: false, checked_at: null }));
    assert.deepEqual(texts(state), ['main @ 1c169f8', 'PAGE STALE', 'BRIDGE STALE', 'never checked']);
    assert.match(update_readouts(state, T0).at(-1)?.tip ?? '', /Nothing asks the remote on a timer\.$/);
});

test('a newer served build of the page is a readout', () => {
    const state = after_reply(seen(view()), got(view({ page: { id: 'page-2', source: 'current' } })), T0);
    assert.ok(texts(state).includes('NEW PAGE BUILD'));
});

test('a checkout never checked says so once: the NOT CHECKED tag, and no readout beside it', () => {
    const never = seen(view({ checked_at: null }));
    assert.equal(update_headline(never, T0)?.tag, 'NOT CHECKED');
    assert.deepEqual(texts(never), ['main @ 1c169f8']);
    // Under any other tag the readout is the only thing that says it.
    assert.deepEqual(texts(seen(view({ checked_at: null, behind: 2, available: true }))), ['main @ 1c169f8', '↓ 2', 'never checked']);
});

test('a check has no readout (the tag and the button say it); a run’s step is the one readout', () => {
    const checking = after_press(seen(view()), 'check', T0);
    assert.equal(update_headline(checking, T0)?.tag, 'CHECKING');
    assert.deepEqual(texts(checking), []);
    const pulling = after_reply(after_press(seen(view({ behind: 2, available: true })), 'apply', T0), got(view({ behind: 2, phase: 'pulling' })), T0, 'press');
    assert.deepEqual(texts(pulling), ['pulling 2 commits…']);
});

test('a bridge with no self-update has no readouts', () => {
    assert.deepEqual(update_readouts(seen(view({ supported: false, reason: 'not a git checkout' })), T0), []);
    assert.deepEqual(update_readouts(initial_update_state(true), T0), []);
});

test('the plan is one line, and the button’s title keeps what survives a run', () => {
    const behind = view({ behind: 3, available: true });
    assert.equal(plan_line(behind), 'pull 3 commits → rebuild the page, if its source changed → restart the bridge, if its code changed');
    assert.match(update_tip(behind), /^UPDATE will pull 3 commits, then .*Sessions keep running: they live in tmux, not in the bridge\. Press twice\.$/);
    assert.ok(update_tip(behind).includes(RESTART_KEEPS));
    assert.equal(update_tip(view({ behind: 3, blocked: 'the checkout is on `feature`, not main' })), 'Held: the checkout is on feature, not main');
    assert.equal(update_tip(view()), 'Nothing to update');
    assert.equal(update_tip(null), '');
});

test('every failure, hold and result is one note, worst first', () => {
    const held = seen(view({ behind: 2, blocked: '3 uncommitted changes in the checkout', check_error: 'no route to the remote' }));
    assert.deepEqual(
        update_notes(held).map((note) => [note.tone, note.label]),
        [
            ['warn', 'PULL HELD'],
            ['warn', 'REMOTE NOT REACHED'],
        ],
    );
    // Nothing to pull yet: the same reason is a warning about the next pull.
    assert.equal(update_notes(seen(view({ blocked: '3 uncommitted changes in the checkout' })))[0]?.label, 'A PULL WOULD BE HELD');

    const failed = seen(view({ error: 'the build failed', waiting: 'a session is mid-turn' }));
    assert.deepEqual(update_notes(failed).map((note) => note.label), ['UPDATE FAILED', 'UPDATE WAITING']);
    // A pressed restart wrote them: the card names the restart, as the rack's line does.
    const restart = seen(view({ error: 'settings.json does not parse', waiting: 'the restart waits for: x', last_run: 'restart' }));
    assert.deepEqual(update_notes(restart).map((note) => note.label), ['RESTART FAILED', 'RESTART WAITING']);
    assert.equal(update_notes(failed)[0]?.tone, 'bad');
    assert.equal(tag_tone(update_headline(failed, T0)!), 'bad');
    assert.equal(tag_tone(update_headline(held, T0)!), 'warn');
    assert.equal(tag_tone(update_headline(seen(view()), T0)!), 'ok');
});

test('a refused press and a finished run each leave a note', () => {
    const refused = after_reply(after_press(seen(view()), 'apply', T0), { kind: 'refused', status: 409, error: 'a run is already going' }, T0, 'press');
    assert.deepEqual(update_notes(refused).map((note) => [note.tone, note.label, note.text]), [['bad', 'NOT STARTED', 'a run is already going']]);

    const checked = after_reply(after_press(seen(view()), 'check', T0), got(view({ checked_at: CHECKED + 600 })), T0 + 1_000);
    assert.deepEqual(update_notes(checked).map((note) => [note.tone, note.label, note.text]), [['ok', 'DONE', 'Checked: nothing new.']]);
});

test('a read the bridge refused is a note even before any view', () => {
    const state = after_reply(initial_update_state(true), { kind: 'refused', status: 500, error: 'the update module raised' }, T0);
    assert.deepEqual(update_notes(state).map((note) => note.label), ['READ FAILED']);
});

test('a note wears the doctor’s marks, so a failed note and a failed check are one sign', () => {
    assert.deepEqual(NOTE_MARKS, { ok: LEVEL_MARKS.ok, warn: LEVEL_MARKS.warn, bad: LEVEL_MARKS.fail });
});

test('a failed note and an urgent one are said aloud and read whole; any other is a polite status', () => {
    const note = { key: 'k', label: 'L', text: 't' };
    assert.equal(said_aloud({ ...note, tone: 'bad' }), true);
    assert.equal(said_aloud({ ...note, tone: 'warn', urgent: true }), true);
    assert.equal(said_aloud({ ...note, tone: 'warn' }), false);
    assert.equal(said_aloud({ ...note, tone: 'ok' }), false);
});

/** The feature list as `GET /features` sends it, with the two update switches set as a case needs. */
function listed(auto: boolean, check: boolean): Feature[] {
    const row = (key: string, title: string, on: boolean): Record<string, unknown> => ({
        key,
        group: 'bridge',
        title,
        does: `${title} does.`,
        cost: 'One `git fetch` every 5 minutes.',
        without: `${title} without.`,
        on,
        applies: 'now',
        pending: false,
        lite: false,
        default: false,
    });
    const parsed = parse_features({ features: [row('code_watch', 'Code watch', true), row(UPDATE_CHECK_KEY, 'Update check', check), row(AUTO_UPDATE_KEY, 'Auto-update', auto)] });
    assert.ok(parsed);
    return parsed.features;
}

test('the card’s two switches are the stored ones, picked out of the whole feature list', () => {
    const switches = update_switches(listed(true, false));
    assert.deepEqual([switches.auto?.title, switches.auto?.on, switches.check?.title, switches.check?.on], ['Auto-update', true, 'Update check', false]);
    // A list without them (an older bridge, an unreadable row) gives none, and never another switch.
    assert.deepEqual(update_switches(listed(true, true).slice(0, 1)), NO_SWITCHES);
    assert.deepEqual(update_switches([]), NO_SWITCHES);
});

test('the update check is held only while auto-update runs over a stored off', () => {
    assert.equal(check_held(update_switches(listed(true, false))), true);
    assert.equal(check_held(update_switches(listed(true, true))), false);
    assert.equal(check_held(update_switches(listed(false, false))), false);
    assert.equal(check_held(NO_SWITCHES), false);
});

test('the view’s two facts follow the stored switches: `checks` is either one', () => {
    // What the bridge sends for each stored pair (`update.py` `timed`): checks = check OR auto.
    for (const [auto, check] of [[false, false], [false, true], [true, false], [true, true]] as const) {
        assert.equal(switches_match(update_switches(listed(auto, check)), view({ auto, checks: auto || check })), true, `${auto}/${check}`);
    }
    // Auto-update switched off elsewhere: the view no longer says what the stored pair implies.
    assert.equal(switches_match(update_switches(listed(true, false)), view({ auto: false, checks: false })), false);
    assert.equal(switches_match(update_switches(listed(false, false)), view({ auto: false, checks: true })), false);
    // Nothing stored yet: nothing to compare, so no re-read is asked for.
    assert.equal(switches_match(NO_SWITCHES, view({ auto: true, checks: true })), true);
});
