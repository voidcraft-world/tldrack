import test from 'node:test';
import assert from 'node:assert/strict';
import { build_rack_rows, cohort_label_for, hold_row_order, rack_row_key, type RackSession } from '../../src/engine/terminal/multi-terminal-layout.ts';
import { attention_rows, is_directory_heading } from '../../src/agent-rack/attention-rows.ts';
import { row_asks, fold_asks, fold_rows } from '../../src/agent-rack/family-fold.ts';
import { search_rack_rows, starred_rack_rows } from '../../src/agent-rack/rack-search.ts';

const asks = (row: Parameters<typeof row_asks>[0]) => row_asks(row, []);
function rows_for(sessions: RackSession[]) {
    return build_rack_rows({ sessions, focused: null, max_sessions: 40 });
}
const id = (number: number) => `00000000-0000-4000-8000-${String(number).padStart(12, '0')}`;

test('an asking worker keeps its parent’s directory even across projects', () => {
    const grouped = grouped_rows([
        { session: 'working', live: true, state: 'busy', repo: 'first' },
        { session: 'lead', live: true, state: 'busy', repo: 'second', lineage: { id: id(1) } },
        { session: 'worker', live: true, state: 'attention', repo: 'third', lineage: { id: id(2), parent_id: id(1) } },
    ]);
    assert.deepEqual(grouped.map((row) => row.cohort ?? row.session), ['directory:second', 'lead', 'worker', 'directory:first', 'working']);
    assert.equal(grouped[0].cohort_count, 2);
    assert.equal(grouped.find((row) => row.session === 'worker')?.depth, 1);
    const folded = fold_rows(grouped, new Set([id(1)]), asks);
    assert.ok(folded.some((row) => row.session === 'worker'));
});

test('completed sessions stay searchable and services retain their own band', () => {
    const rows = attention_rows(rows_for([
        { session: 'done', live: true, state: 'free', work_done: { p: 0.1 } },
        { session: 'svc-web', live: true, state: 'unknown' },
        { session: 'working', live: true, state: 'busy' },
    ]), asks);
    assert.deepEqual(rows.filter((row) => row.kind === 'cohort').map((row) => row.cohort), ['directory:No directory', 'Services', 'Completed']);
    assert.ok(rows.find((row) => row.session === 'done')?.complete);
    assert.ok(search_rack_rows(rows, 'done', {}).some((row) => row.session === 'done'));
});

test('dead attention is not an ask and every row survives regrouping', () => {
    const original = rows_for([{ session: 'closed', live: false, state: 'attention' }, { session: 'reading', live: true, state: 'done' }]);
    const grouped = attention_rows(original, asks);
    assert.equal(grouped.find((row) => row.kind === 'session')?.session, 'reading');
    assert.deepEqual(grouped.filter((row) => row.kind !== 'cohort').map((row) => row.text).sort(), original.filter((row) => row.kind !== 'cohort').map((row) => row.text).sort());
    assert.deepEqual(attention_rows(rows_for([]), asks), rows_for([]));
});

test('folding services keeps their count, reveals them on demand, and never hides an ask', () => {
    const rows = rows_for([
        { session: 'svc-web', live: true, state: 'unknown' },
        { session: 'svc-failed', live: true, state: 'attention', message: 'Check server' },
        { session: 'svc-closed', live: false, state: 'unknown' },
        { session: 'working', live: true, state: 'busy' },
        { session: 'finished', live: true, state: 'free', work_done: { p: 0.1 } },
    ]);
    const folded = attention_rows(rows, asks, undefined, { services: true });
    assert.equal(folded.find((row) => row.cohort === 'Services')?.text, 'Services · 2');
    assert.ok(!folded.some((row) => row.session === 'svc-web' || row.session === 'svc-closed'));
    assert.ok(folded.some((row) => row.session === 'svc-failed'));
    assert.ok(folded.some((row) => row.session === 'working'));
    assert.ok(folded.some((row) => row.session === 'finished'));
    assert.ok(attention_rows(rows, asks).some((row) => row.session === 'svc-web'));
});


function grouped_rows(sessions: RackSession[], directories?: ReadonlyMap<string, boolean>) {
    return attention_rows(rows_for(sessions), asks, new Map(sessions.flatMap((session) => {
        const label = cohort_label_for(session);
        return label ? [[session.session, label] as const] : [];
    })), { directories });
}

test('a Laya warning rises above a quiet peer without adding a heading or moving directories', () => {
    const sessions: RackSession[] = [
        { session: 'a', live: true, state: 'free', repo: 'project' },
        { session: 'z', live: true, state: 'free', repo: 'project', open_work: { p: 0.99 } },
    ];
    const rows = grouped_rows(sessions);
    assert.deepEqual(rows.map((row) => row.cohort ?? row.session), ['directory:project', 'z', 'a']);
    assert.equal(rows[0].cohort_count, 2);
    const folded = grouped_rows(sessions, new Map([['directory:project', true]]));
    assert.deepEqual(folded.map((row) => row.cohort ?? row.session), ['directory:project']);
    assert.equal(folded[0].cohort_asks, 1);
});

test('a folded directory hides every session and says how many, and how many need you; an open one says neither', () => {
    const sessions: RackSession[] = [
        { session: 'asks', live: true, state: 'attention', repo: 'project' },
        { session: 'lead', live: true, state: 'background', repo: 'project', lineage: { id: id(1) } },
        { session: 'worker', live: true, state: 'free', repo: 'project', lineage: { id: id(2), parent_id: id(1) } },
        { session: 'set-aside', live: true, state: 'free', repo: 'project', paused: true },
    ];
    const closed = new Map([['directory:project', true]]);
    const [heading, ...rest] = grouped_rows(sessions, closed);
    assert.equal(heading.cohort_hidden, 3);
    assert.equal(heading.cohort_asks, 1);
    // The paused one is in its own band, so it is not hidden here.
    assert.deepEqual(rest.map((row) => row.cohort ?? row.session), ['Paused', 'set-aside']);
    const open = grouped_rows(sessions)[0];
    assert.ok(!('cohort_hidden' in open) && !('cohort_asks' in open));
    assert.ok(!('cohort_asks' in grouped_rows(sessions.slice(1), closed)[0]), 'nothing it hides needs you');
});

test('a folded directory hides a live coordinator and its workers, and counts a worker’s question but not its ended turn', () => {
    const family = (worker: Partial<RackSession>): RackSession[] => [
        { session: 'quiet', live: true, state: 'free', repo: 'project' },
        { session: 'lead', live: true, state: 'background', repo: 'project', lead: { run: 'R0101-abcd', open_decisions: 0 }, lineage: { id: id(1) } },
        { session: 'worker', live: true, state: 'free', repo: 'project', lineage: { id: id(2), parent_id: id(1) }, ...worker },
    ];
    const names = (sessions: RackSession[], closed: boolean) => {
        const rows = rows_for(sessions);
        return attention_rows(rows, asks, new Map(sessions.map((s) => [s.session, 'project'])),
            { directories: new Map([['directory:project', closed]]), asks: fold_asks(rows, []) });
    };
    const ended = family({ open_work: { p: 0.9 } });
    const folded = names(ended, true);
    assert.deepEqual(folded.map((row) => row.cohort ?? row.session), ['directory:project']);
    assert.equal(folded[0].cohort_hidden, 3);
    assert.ok(!('cohort_asks' in folded[0]));
    assert.deepEqual(names(ended, false).map((row) => row.cohort ?? row.session), ['directory:project', 'lead', 'worker', 'quiet'],
        'open, the family still leads its directory');
    const asked = names(family({ state: 'attention' }), true);
    assert.deepEqual(asked.map((row) => row.cohort ?? row.session), ['directory:project']);
    assert.equal(asked[0].cohort_asks, 1);
});

test('active sessions group by canonical directory and keep a worker with its parent', () => {
    const sessions: RackSession[] = [
        { session: 'lead', live: true, state: 'busy', repo: 'alpha', cwd: '/workspace/alpha', lineage: { id: id(1) } },
        { session: 'worker', live: true, state: 'busy', repo: 'beta', lineage: { id: id(2), parent_id: id(1) } },
        { session: 'other-checkout', live: true, state: 'busy', repo: 'alpha', cwd: '/worktrees/alpha/fix' },
        { session: 'second', live: true, state: 'busy', repo: 'beta' },
        { session: 'unknown-dir', live: true, state: 'busy' },
        { session: 'svc-web', live: true, state: 'unknown', repo: 'alpha' },
    ];
    const rows = grouped_rows(sessions);
    const headings = rows.filter(is_directory_heading);
    assert.deepEqual(headings.map((row) => [row.text, row.cohort_count]).sort(), [['No directory', 1], ['alpha', 3], ['beta', 1]]);
    assert.equal(rows.filter((row) => row.kind === 'cohort').length, 4);
    const closed = new Map([['directory:alpha', true]]);
    const folded = grouped_rows(sessions, closed);
    assert.deepEqual(folded.find((row) => row.text === 'alpha'), { ...headings.find((row) => row.text === 'alpha'), cohort_hidden: 3 });
    assert.ok(!folded.some((row) => ['lead', 'worker', 'other-checkout'].includes(row.session ?? '')));
    assert.ok(folded.some((row) => row.session === 'second'));
    assert.ok(folded.some((row) => row.session === 'svc-web'));
    assert.deepEqual(grouped_rows(sessions, new Map([['directory:alpha', false]])), rows);
});

test('search and stars retain the directory and family for hidden matches', () => {
    const rows = grouped_rows([
        { session: 'lead', live: true, state: 'busy', repo: 'alpha', lineage: { id: id(1) } },
        { session: 'target', live: true, state: 'busy', repo: 'alpha', starred: true, lineage: { id: id(2), parent_id: id(1) } },
        { session: 'unrelated', live: true, state: 'busy', repo: 'beta' },
    ]);
    for (const matches of [search_rack_rows(rows, 'target'), starred_rack_rows(rows), search_rack_rows(starred_rack_rows(rows), 'target')]) {
        assert.deepEqual(matches.map((row) => row.cohort ?? row.session), ['directory:alpha', 'lead', 'target']);
    }
    assert.deepEqual(search_rack_rows(rows, 'no match'), []);
});

test('folds hide directory notes but retain counts, overflow and the count of a new ask during rename', () => {
    const sessions: RackSession[] = [
        { session: 'lead', live: true, state: 'busy', repo: 'alpha', lineage: { id: id(1) } },
        { session: 'worker', live: true, state: 'busy', repo: 'alpha', lineage: { id: id(2), parent_id: id(1) } },
        { session: 'closed', live: false, state: 'unknown', repo: 'alpha' },
        { session: 'other', live: true, state: 'busy', repo: 'alpha' },
    ];
    const original = grouped_rows(sessions);
    const choices = new Map([['directory:alpha', true]]);
    const folded = attention_rows([...rows_for(sessions), { kind: 'overflow', text: '+1 MORE', dim: false, focused: false, actions: [] }],
        asks, new Map(sessions.map((s) => [s.session, 'alpha'])), { directories: choices });
    assert.ok(!folded.some((row) => row.kind === 'session' || row.kind === 'note'));
    assert.equal(folded.find(is_directory_heading)?.cohort_count, 4);
    assert.equal(folded.at(-1)?.text, '+1 MORE');
    sessions[1] = { ...sessions[1], state: 'attention' };
    const visible = grouped_rows(sessions, choices);
    const held = hold_row_order(original.map(rack_row_key), visible);
    assert.ok(!held.some((row) => row.kind === 'session'));
    assert.equal(held[0].cohort, 'directory:alpha');
    assert.equal(held[0].cohort_asks, 1);
});

test('a paused, quiet family trails Completed in its own band, folded until opened', () => {
    const original = rows_for([
        { session: 'kernel', live: true, state: 'free', paused: true },
        { session: 'working', live: true, state: 'busy' },
        { session: 'finished', live: true, state: 'free', work_done: { p: 0.1 } },
    ]);
    const rows = attention_rows(original, asks);
    assert.deepEqual(rows.filter((row) => row.kind === 'cohort').map((row) => row.text), ['No directory', 'Completed · 1', 'Paused (1)']);
    assert.equal(rows.at(-1)?.session, 'kernel');
    assert.ok(!rows.find((row) => row.session === 'kernel')?.complete);
    const folded = attention_rows(original, asks, undefined, { paused: true });
    assert.ok(folded.some((row) => row.cohort === 'Paused'), 'the header and its count stay');
    assert.ok(!folded.some((row) => row.session === 'kernel'));
    assert.ok(rows.some((row) => row.session === 'kernel'));
});

test('a pause never hides a new ask, a running turn, or a session that is gone', () => {
    const rows = attention_rows(rows_for([
        { session: 'asking', live: true, state: 'attention', paused: true },
        { session: 'running', live: true, state: 'busy', paused: true },
        { session: 'warned', live: true, state: 'done', paused: true, open_work: { p: 0.9 } },
        { session: 'gone', live: false, state: 'free', paused: true },
    ]), asks);
    assert.ok(!rows.some((row) => row.cohort === 'Paused'));
    assert.ok(is_directory_heading(rows[0]));
    assert.equal(rows[1].session, 'asking');
});

test('a paused head sets its family aside, a busy worker keeps it in progress, and a paused worker stays home', () => {
    const quiet = attention_rows(rows_for([
        { session: 'lead', live: true, state: 'free', paused: true, lineage: { id: id(1) } },
        { session: 'worker', live: true, state: 'free', lineage: { id: id(2), parent_id: id(1) } },
    ]), asks);
    assert.equal(quiet[0].cohort, 'Paused');
    assert.deepEqual(quiet.filter((row) => row.kind === 'session').map((row) => row.session), ['lead', 'worker']);
    const working = attention_rows(rows_for([
        { session: 'lead', live: true, state: 'free', paused: true, lineage: { id: id(1) } },
        { session: 'worker', live: true, state: 'busy', lineage: { id: id(2), parent_id: id(1) } },
    ]), asks);
    assert.ok(is_directory_heading(working[0]));
    const worker_only = attention_rows(rows_for([
        { session: 'lead', live: true, state: 'free', lineage: { id: id(1) } },
        { session: 'worker', live: true, state: 'free', paused: true, lineage: { id: id(2), parent_id: id(1) } },
    ]), asks);
    assert.ok(!worker_only.some((row) => row.cohort === 'Paused'));
});

test('a LEAD paused right after its turn leaves the list, with its watcher running and its worker still asking', () => {
    const family = (worker: Partial<RackSession>): RackSession[] => [
        { session: 'lead', live: true, state: 'background', background_jobs: 1, paused: true, pause_seen: true, open_work: { p: 0.72 }, lineage: { id: id(1) } },
        { session: 'worker', live: true, state: 'free', open_work: { p: 0.9 }, lineage: { id: id(2), parent_id: id(1) }, ...worker },
    ];
    const aside = attention_rows(rows_for(family({ pause_seen: true })), asks, undefined, { paused: true });
    assert.deepEqual(aside.map((row) => row.text), ['Paused (2)'], 'only the folded header is left');
    const asked_again = attention_rows(rows_for(family({})), asks);
    assert.ok(is_directory_heading(asked_again[0]), 'an ask made after the press brings the family back');
});

test('a paused family is among the first behind +N MORE, and keeps its own state', () => {
    const rows = build_rack_rows({ sessions: [
        { session: 'kernel', live: true, state: 'free', paused: true, paused_until: 1_900_000_000 },
        { session: 'gone', live: false, state: 'free' },
        { session: 'working', live: true, state: 'busy' },
    ], focused: null, max_sessions: 2 });
    assert.deepEqual(rows.filter((row) => row.kind === 'session').map((row) => row.session).sort(), ['gone', 'working']);
    const shown = build_rack_rows({ sessions: [{ session: 'kernel', live: true, state: 'free', paused: true, paused_until: 1_900_000_000 }],
        focused: null, max_sessions: 5 });
    const kernel = shown.find((row) => row.session === 'kernel');
    assert.equal(kernel?.dim, false);
    assert.equal(kernel?.paused_until, 1_900_000_000);
});

test('a playbook is paused once all its sessions are, and its head is never counted as one', () => {
    const playbook_group = { playbook: 'P-0a1b2c3d', title: 'Morning round' };
    const step = (session: string, more: Partial<RackSession>): RackSession => ({ session, live: true, state: 'free', repo: 'garden', playbook_group, ...more });
    const bands = (...sessions: RackSession[]) => attention_rows(rows_for(sessions), asks).filter((row) => row.kind === 'cohort');
    assert.deepEqual(bands(step('vc-1', { paused: true }), step('vc-2', { paused: true })).map((row) => row.text), ['Paused (2)']);
    const some = bands(step('vc-1', { paused: true }), step('vc-2', {}));
    assert.deepEqual(some.map((row) => [row.cohort, row.cohort_count]), [['directory:No directory', 2]]);
    const done = { work_done: { p: 0.1 } };
    assert.deepEqual(bands(step('vc-1', done), step('vc-2', done)).map((row) => row.text), ['Completed · 2']);
});

test('a playbook in two directories stays under one of them, whoever of its sessions is at work', () => {
    const playbook_group = { playbook: 'P-0a1b2c3d', title: 'Morning round' };
    const at = new Map([['chat', 'app'], ['vc-1', 'infra']]);
    for (const busy of ['chat', 'vc-1']) {
        const sessions = ['chat', 'vc-1'].map((session): RackSession => ({ session, live: true, state: session === busy ? 'busy' : 'free', playbook_group }));
        assert.equal(attention_rows(rows_for(sessions), asks, at)[0].cohort, 'directory:app', busy);
    }
});
