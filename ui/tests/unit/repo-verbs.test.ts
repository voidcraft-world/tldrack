import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import {
    ARCHIVED_COLUMNS,
    ARCHIVED_HELP,
    ARCHIVED_MEANING,
    REPO_NOT_ANSWERING,
    VERB_MEANING,
    repo_archived_label,
    repo_arm_next,
    repo_arm_start,
    repo_chips,
    repo_key,
    repo_plan_sheet,
    repo_progress,
    repo_readout,
    repo_restores,
    repo_result_key,
    repo_sheet_of,
    repo_value,
    repo_verbs,
    type RepoArm,
} from '../../src/agent-office/repo-verbs.ts';
import { BAND_LABEL, BAND_MEANING } from '../../src/engine/terminal/harbor-legend.ts';
import {
    parse_repo_payload,
    parse_repo_request,
    type RepoPayload,
    type RepoPlan,
    type RepoProgress,
    type RepoVerb,
} from '../../src/engine/terminal/repo-payload.ts';

const IDS = ['fetch', 'cleanup', 'absorbed', 'prune'];

function verbs(over: Partial<Record<RepoVerb['id'], Partial<RepoVerb>>> = {}): RepoVerb[] {
    const base: RepoVerb[] = [
        { id: 'fetch', count: 0, ok: true, why: null, running: false },
        { id: 'cleanup', count: 106, ok: true, why: null, running: false },
        { id: 'absorbed', count: 2, ok: true, why: null, running: false },
        { id: 'prune', count: 3, ok: true, why: null, running: false },
    ];
    return base.map((verb) => ({ ...verb, ...over[verb.id] }));
}

function plan(over: Partial<RepoPlan> = {}): RepoPlan {
    return {
        verb: 'cleanup',
        total: 106,
        remove_worktrees: ['feat/a', 'feat/b'],
        remove_outside: [{ branch: 'feat/c', path_label: '~/elsewhere/c' }],
        delete_branches: ['old/one'],
        prune: ['gone/x', 'gone/y'],
        refused: [
            { reason: 'an agent is working here', count: 3, sample: ['wip/a', 'wip/b', 'wip/c'] },
            { reason: 'uncommitted changes', count: 7, sample: ['d/1', 'd/2', 'd/3', 'd/4', 'd/5'] },
        ],
        truncated: false,
        ...over,
    };
}

/** A payload the channel's own parser accepts, so every fixture is a real one. */
function payload(over: Partial<RepoPayload> = {}): RepoPayload {
    const raw: RepoPayload = {
        repo: null,
        repos: [],
        status: 'ready',
        error: null,
        base: 'main',
        base_behind_remote: 0,
        counts: { clean: 106, absorbed: 2, needs_you: 5, in_use: 3, prunable: 3, archived: 0 },
        islands: [],
        overflow: 0,
        verbs: verbs(),
        plan: null,
        progress: null,
        archived: [],
        fetch: { running: false, step: null, at: null, error: null },
        notice: null,
        ...over,
    };
    const parsed = parse_repo_payload(raw);
    assert.ok(parsed, 'the fixture is a valid payload');
    return parsed;
}

describe('the four big buttons', () => {
    test('always four, in order, whatever the view', () => {
        for (const view of [payload(), null, payload({ verbs: [] })]) {
            for (const usable of [true, false]) {
                assert.deepEqual(repo_verbs(view, null, usable).map((item) => item.id), IDS);
            }
        }
    });

    test('the count is inside the label', () => {
        assert.deepEqual(repo_verbs(payload(), null, true).map((item) => item.label),
            ['FETCH', 'CLEANUP 106', 'DELETE ABSORBED 2', 'PRUNE 3']);
    });

    test('CLEANUP and DELETE ABSORBED arm; FETCH and PRUNE send', () => {
        assert.deepEqual(repo_verbs(payload(), null, true).map((item) => [item.id, item.press]),
            [['fetch', 'send'], ['cleanup', 'arm'], ['absorbed', 'arm'], ['prune', 'send']]);
    });

    test('every destructive button takes two presses, whatever its count', () => {
        for (const count of [1, 2, 106]) {
            const view = payload({ verbs: verbs({ cleanup: { count }, absorbed: { count } }) });
            for (const item of repo_verbs(view, null, true).filter((entry) => entry.id === 'cleanup' || entry.id === 'absorbed')) {
                assert.equal(item.press, 'arm', `${item.id} ${count}`);
            }
        }
    });

    test('a zero count is dead, with the planner\'s reason in the title', () => {
        const view = payload({
            verbs: verbs({
                cleanup: { count: 0, ok: false, why: 'nothing to clean up' },
                absorbed: { count: 0, ok: false, why: 'nothing absorbed' },
                prune: { count: 0, ok: false, why: 'nothing to prune' },
            }),
        });
        const items = repo_verbs(view, null, true);
        assert.deepEqual(items.slice(1).map((item) => [item.label, item.press, item.title]), [
            ['CLEANUP 0', 'none', 'nothing to clean up'],
            ['DELETE ABSORBED 0', 'none', 'nothing absorbed'],
            ['PRUNE 0', 'none', 'nothing to prune'],
        ]);
        // A zero the gate somehow let through is still dead, and still says why.
        const belt = repo_verbs(payload({ verbs: verbs({ cleanup: { count: 0 } }) }), null, true)[1];
        assert.deepEqual([belt.press, belt.title], ['none', 'nothing to clean up']);
    });

    test('ok: false is dead with its why, though the count is not zero', () => {
        const why = 'bridge unreachable';
        const cleanup = repo_verbs(payload({ verbs: verbs({ cleanup: { ok: false, why } }) }), 'cleanup', true)[1];
        assert.deepEqual([cleanup.label, cleanup.press, cleanup.title, cleanup.armed], ['CLEANUP 106', 'none', why, false]);
    });

    test('usable: false kills all four', () => {
        const items = repo_verbs(payload(), 'cleanup', false);
        assert.deepEqual(items.map((item) => item.press), ['none', 'none', 'none', 'none']);
        assert.ok(items.every((item) => item.title === REPO_NOT_ANSWERING && !item.armed));
    });

    test('no view yet: four dead buttons that say they are waiting', () => {
        const items = repo_verbs(null, null, true);
        assert.deepEqual(items.map((item) => item.press), ['none', 'none', 'none', 'none']);
        assert.ok(items.every((item) => item.title === 'waiting for the repository'));
    });

    test('the armed label reads RUN …, on the armed button only', () => {
        const cleanup = repo_verbs(payload(), 'cleanup', true);
        assert.deepEqual(cleanup.map((item) => [item.label, item.armed]),
            [['FETCH', false], ['RUN CLEANUP 106', true], ['DELETE ABSORBED 2', false], ['PRUNE 3', false]]);
        const absorbed = repo_verbs(payload(), 'absorbed', true);
        assert.deepEqual(absorbed.map((item) => item.label), ['FETCH', 'CLEANUP 106', 'RUN DELETE 2', 'PRUNE 3']);
        // A one-press verb never reads armed, whatever it is handed.
        assert.ok(repo_verbs(payload(), 'prune', true).every((item) => !item.armed));
    });

    test('FETCH reads FETCHING… while it runs, and is dead then', () => {
        const view = payload({ verbs: verbs({ fetch: { running: true, ok: false, why: 'fetch running' } }) });
        const fetch = repo_verbs(view, null, true)[0];
        assert.deepEqual([fetch.label, fetch.press, fetch.running], ['FETCHING…', 'none', true]);
    });

    test('a walk in flight turns every write off with the walk\'s name', () => {
        const busy = { ok: false, why: 'CLEANUP is running' };
        const view = payload({ verbs: verbs({ fetch: busy, cleanup: { ...busy, running: true }, absorbed: busy, prune: busy }) });
        const items = repo_verbs(view, 'cleanup', true);
        assert.ok(items.every((item) => item.press === 'none' && item.title === 'CLEANUP is running'));
        assert.equal(items[1].running, true);
    });
});

describe('the arm', () => {
    test('a first press arms only a destructive verb that is live, and remembers its count', () => {
        assert.deepEqual(repo_arm_start(payload(), 'cleanup', true), { verb: 'cleanup', count: 106, seen: false });
        assert.equal(repo_arm_start(payload(), 'fetch', true), null);
        assert.equal(repo_arm_start(payload(), 'prune', true), null);
        assert.equal(repo_arm_start(payload(), 'cleanup', false), null);
        assert.equal(repo_arm_start(payload({ verbs: verbs({ cleanup: { ok: false, why: 'bridge unreachable' } }) }), 'cleanup', true), null);
    });

    test('it waits for its sheet, then holds while the sheet is open, with no clock involved', () => {
        const armed: RepoArm = { verb: 'cleanup', count: 106, seen: false };
        // The plan this press asked for has not arrived yet: wait.
        assert.deepEqual(repo_arm_next(armed, payload(), true), armed);
        // Another verb's plan still in flight from before: still wait.
        assert.deepEqual(repo_arm_next(armed, payload({ plan: plan({ verb: 'absorbed', total: 2 }) }), true), armed);
        const seen = repo_arm_next(armed, payload({ plan: plan() }), true);
        assert.deepEqual(seen, { ...armed, seen: true });
        // However many views later, the same plan holds it.
        let arm: RepoArm | null = seen;
        for (let poll = 0; poll < 50 && arm; poll++) arm = repo_arm_next(arm, payload({ plan: plan() }), true);
        assert.deepEqual(arm, seen);
    });

    test('it drops when the sheet closes or moves to the other verb', () => {
        const seen: RepoArm = { verb: 'cleanup', count: 106, seen: true };
        assert.equal(repo_arm_next(seen, payload(), true), null);
        assert.equal(repo_arm_next(seen, payload({ plan: plan({ verb: 'absorbed', total: 2 }) }), true), null);
    });

    test('it drops when the count changes, the verb goes off, the view closes or the rack stops answering', () => {
        const seen: RepoArm = { verb: 'cleanup', count: 106, seen: true };
        const open = { plan: plan() };
        assert.equal(repo_arm_next(seen, payload({ ...open, verbs: verbs({ cleanup: { count: 107 } }) }), true), null);
        assert.equal(repo_arm_next(seen, payload({ ...open, verbs: verbs({ cleanup: { count: 105 } }) }), true), null);
        assert.equal(repo_arm_next(seen, payload({ ...open, verbs: verbs({ cleanup: { ok: false, why: 'bridge unreachable' } }) }), true), null);
        assert.equal(repo_arm_next(seen, null, true), null);
        assert.equal(repo_arm_next(seen, payload(open), false), null);
        // The unseen arm obeys the same drops.
        assert.equal(repo_arm_next({ ...seen, seen: false }, payload({ verbs: verbs({ cleanup: { count: 1 } }) }), true), null);
    });
});

describe('the readout line', () => {
    test('every band with its count, in order', () => {
        assert.equal(repo_readout(payload()).map((part) => part.text).join(' · '), 'CLEAN 106 · ABSORBED 2 · NEED YOU 5 · IN USE 3');
    });

    test('a band at 0 is left out', () => {
        const view = payload({ counts: { clean: 0, absorbed: 2, needs_you: 0, in_use: 3, prunable: 0, archived: 0 } });
        assert.deepEqual(repo_readout(view).map((part) => part.text), ['ABSORBED 2', 'IN USE 3']);
        assert.deepEqual(repo_readout(null), []);
    });

    test('each band figure titles itself with the legend\'s own sentence, never a copy', () => {
        for (const part of repo_readout(payload())) {
            assert.equal(part.title, BAND_MEANING[part.band], part.band);
            assert.ok(part.text.startsWith(BAND_LABEL[part.band]), part.text);
        }
    });
});

describe('the button edges', () => {
    test('a live verb wears the hue of the band it empties, an armed one amber, a dead one none', () => {
        const items = repo_verbs(payload({ verbs: verbs({ prune: { count: 0, ok: false, why: 'nothing to prune' } }) }), 'cleanup', true);
        const edge = Object.fromEntries(items.map((item) => [item.id, item.edge]));
        assert.equal(edge.cleanup, 'var(--fui-warn)', 'armed');
        assert.equal(edge.prune, null, 'dead');
        assert.ok(edge.fetch && edge.absorbed);
        const resting = repo_verbs(payload(), null, true).find((item) => item.id === 'cleanup');
        assert.ok(resting?.edge && resting.edge !== 'var(--fui-warn)');
    });
});

describe('the button sentences', () => {
    test('a live button says what a press does, then how many presses it takes', () => {
        const items = repo_verbs(payload(), null, true);
        assert.deepEqual(items.map((item) => item.title), [
            `${VERB_MEANING.fetch.meaning} One press.`,
            `${VERB_MEANING.cleanup.meaning} Two presses: the first shows the plan, the second runs it.`,
            `${VERB_MEANING.absorbed.meaning} Two presses: the first shows the plan, the second runs it.`,
            `${VERB_MEANING.prune.meaning} One press.`,
        ]);
        assert.deepEqual(['fetch', 'cleanup', 'absorbed', 'prune'].map((id) => VERB_MEANING[id as RepoVerb['id']].presses), [1, 2, 2, 1]);
    });

    test('a dim button keeps the planner\'s why, not the sentence', () => {
        const view = payload({ verbs: verbs({ cleanup: { ok: false, why: 'git error' } }) });
        assert.equal(repo_verbs(view, null, true)[1].title, 'git error');
    });
});

describe('the KEY', () => {
    test('four bands with hue and live count, four buttons with their presses, then ARCHIVED: ten short lines at most', () => {
        const key = repo_key(payload({ counts: { clean: 106, absorbed: 0, needs_you: 5, in_use: 3, prunable: 3, archived: 57 } }));
        assert.deepEqual(key.bands.map((row) => [row.label, row.count]), [['NEED YOU', 5], ['IN USE', 3], ['ABSORBED', 0], ['CLEAN', 106]],
            'every band, a band at 0 included, in the plots\' order');
        for (const row of key.bands) {
            assert.equal(row.meaning, BAND_MEANING[row.band]);
            assert.match(row.hue, /^(#|rgb|hsl|var)/);
        }
        assert.deepEqual(key.verbs.map((row) => [row.label, row.presses]),
            [['FETCH', '1×'], ['CLEANUP', '2×'], ['DELETE ABSORBED', '2×'], ['PRUNE', '1×']]);
        for (const row of key.verbs) assert.equal(row.meaning, VERB_MEANING[row.id].meaning);
        assert.deepEqual(key.archived, { label: 'ARCHIVED', meaning: ARCHIVED_MEANING });
        assert.ok(key.bands.length + key.verbs.length + 1 <= 10);
        assert.deepEqual(repo_key(null).bands.map((row) => row.count), [0, 0, 0, 0]);
    });

    test('ARCHIVED\'s summary counts every pin in the repository, and its sentence says what they are', () => {
        assert.equal(repo_archived_label(payload({ counts: { clean: 0, absorbed: 0, needs_you: 0, in_use: 0, prunable: 0, archived: 57 } })), 'ARCHIVED 57');
        assert.match(ARCHIVED_MEANING, /force-deleted/);
        assert.match(ARCHIVED_MEANING, /RESTORE/);
    });

    test('the `?` on ARCHIVED says what a pin is, where it lives, how to see it, and what RESTORE does', () => {
        assert.deepEqual(ARCHIVED_HELP.map((line) => line.label), ['WHAT', 'WHERE', 'SEE IT', 'RESTORE']);
        const by = Object.fromEntries(ARCHIVED_HELP.map((line) => [line.label, line]));
        assert.match(by.WHAT.text, /forced delete/);
        assert.equal(by.WHERE.code, 'refs/tldrack/archived/<branch>');
        assert.match(by.WHERE.text, /\.git/);
        assert.match(by.WHERE.after ?? '', /never pushed/);
        assert.match(by.WHERE.after ?? '', /refs\/voidcraft\/archived\//, 'the legacy namespace the plugin still reads');
        assert.match(by['SEE IT'].code ?? '', /^git for-each-ref refs\/tldrack\/archived refs\/voidcraft\/archived$/);
        assert.match(by.RESTORE.text, /drops its pin/);
        assert.match(by.RESTORE.text, /count includes old ones/);
    });
});

describe('the plan sheet', () => {
    test('what goes, by section in walk order, then NOT TOUCHED by reason with a count each', () => {
        const sheet = repo_plan_sheet(plan());
        assert.equal(sheet.title, 'CLEANUP 106');
        assert.deepEqual(sheet.sections.map((section) => [section.key, section.title, section.count]), [
            ['remove', 'REMOVE WORKTREE, THEN DELETE ITS BRANCH', 3],
            ['delete', 'DELETE BRANCH', 1],
            ['prune', 'PRUNE RECORDS', 2],
        ]);
        assert.deepEqual(sheet.sections[0].lines, ['feat/a', 'feat/b', 'feat/c · ~/elsewhere/c']);
        assert.deepEqual(sheet.not_touched.map((group) => [group.reason, group.count, group.more]),
            [['an agent is working here', 3, 0], ['uncommitted changes', 7, 2]]);
    });

    test('an empty section is left out; an absorbed delete says its tip is archived first', () => {
        const sheet = repo_plan_sheet(plan({
            verb: 'absorbed', total: 2, remove_worktrees: [], remove_outside: [], delete_branches: ['x', 'y'], prune: [], refused: [],
        }));
        assert.equal(sheet.title, 'DELETE ABSORBED 2');
        assert.deepEqual(sheet.sections.map((section) => section.title), ['DELETE BRANCH · TIP ARCHIVED FIRST']);
        assert.deepEqual(sheet.not_touched, []);
    });

    test('the sheet is drawn while a plan is published, and gives way to a walk', () => {
        assert.equal(repo_sheet_of(payload()), null);
        assert.equal(repo_sheet_of(null), null);
        assert.equal(repo_sheet_of(payload({ plan: plan() }))?.verb, 'cleanup');
        const walking = payload({ plan: plan(), verbs: verbs({ cleanup: { running: true, ok: false, why: 'CLEANUP is running' } }) });
        assert.equal(repo_sheet_of(walking), null);
    });
});

describe('the progress line', () => {
    const running = (progress: RepoProgress) => payload({
        verbs: verbs({ [progress.verb]: { running: true, ok: false, why: 'x is running' } }),
        progress,
    });
    const line_of = (progress: RepoProgress) => {
        const line = repo_progress(payload({ progress }));
        assert.ok(line);
        return `${line.verb} ${line.text}${line.failed === null ? '' : ` · ${line.failed}`}`;
    };
    const did = (over: Partial<NonNullable<RepoProgress['did']>> = {}) => ({ worktrees: 0, branches: 0, records: 0, archived: 0, ...over });

    test('41 / 212 and a meter while the walk runs, failures held back', () => {
        const view = running({ verb: 'cleanup', done: 41, total: 212, failures: [{ label: 'feat/a', error: 'dirty' }] });
        const line = repo_progress(view);
        assert.deepEqual(line && [line.verb, line.text, line.running, line.failed, line.failures], ['CLEANUP', '41 / 212', true, null, []]);
        assert.ok(line && Math.abs(line.ratio - 41 / 212) < 1e-9);
        assert.equal(repo_result_key(view), null, 'a running walk has no result to dismiss');
    });

    test('a finished walk says DONE with what it did, by kind; no N / N outlives its walk', () => {
        assert.equal(line_of({ verb: 'cleanup', done: 44, total: 44, failures: [], did: did({ worktrees: 21, branches: 23 }) }),
            'CLEANUP DONE · 21 WORKTREES · 23 BRANCHES');
        assert.equal(line_of({ verb: 'cleanup', done: 45, total: 45, failures: [], did: did({ worktrees: 21, branches: 23, records: 3 }) }),
            'CLEANUP DONE · 21 WORKTREES · 23 BRANCHES · 3 RECORDS');
        assert.equal(line_of({ verb: 'absorbed', done: 2, total: 2, failures: [], did: did({ branches: 2, archived: 2 }) }),
            'DELETE ABSORBED DONE · 2 BRANCHES · 2 ARCHIVED');
        assert.equal(line_of({ verb: 'prune', done: 1, total: 1, failures: [], did: did({ records: 3 }) }), 'PRUNE DONE · 3 RECORDS');
        assert.equal(line_of({ verb: 'cleanup', done: 2, total: 2, failures: [], did: did({ worktrees: 1, branches: 1 }) }),
            'CLEANUP DONE · 1 WORKTREE · 1 BRANCH', 'one of a kind is singular');
        const finished = repo_progress(payload({ progress: { verb: 'cleanup', done: 44, total: 44, failures: [], did: did({ branches: 44 }) } }));
        assert.ok(finished && !finished.running && !/\d+ \/ \d+/.test(finished.text));
    });

    test('a kind at 0 is left out; a walk that changed nothing says so', () => {
        assert.equal(line_of({ verb: 'cleanup', done: 3, total: 3, failures: [], did: did({ branches: 3 }) }), 'CLEANUP DONE · 3 BRANCHES');
        assert.equal(line_of({ verb: 'cleanup', done: 1, total: 1, failures: [{ label: 'delete a', error: 'refused' }], did: did() }),
            'CLEANUP DONE · NOTHING CHANGED · 1 FAILED');
    });

    test('an older host with no `did` reads as the steps it walked', () => {
        assert.equal(line_of({ verb: 'cleanup', done: 44, total: 44, failures: [] }), 'CLEANUP DONE · 44 OF 44 STEPS');
    });

    test('after it, the failures in amber and each as a label: error line', () => {
        const view = payload({
            progress: {
                verb: 'absorbed', done: 3, total: 3, did: did({ branches: 1, archived: 1 }),
                failures: [{ label: 'delete old/x', error: 'not fully merged' }, { label: 'delete old/y', error: 'gone' }],
            },
        });
        const line = repo_progress(view);
        assert.deepEqual(line && [line.verb, line.text, line.failed, line.running, line.failures], [
            'DELETE ABSORBED', 'DONE · 1 BRANCH · 1 ARCHIVED', '2 FAILED', false,
            ['delete old/x: not fully merged', 'delete old/y: gone'],
        ]);
        assert.equal(repo_progress(payload()), null);
    });

    test('a finished result keeps one key while it stands, so the ✕ holds until a new walk', () => {
        const progress: RepoProgress = { verb: 'cleanup', done: 4, total: 4, failures: [], did: did({ branches: 4 }) };
        const key = repo_result_key(payload({ progress }));
        assert.ok(key);
        assert.equal(repo_result_key(payload({ progress, notice: 'something else changed' })), key);
        assert.notEqual(repo_result_key(payload({ progress: { ...progress, verb: 'prune', did: did({ records: 1 }) } })), key);
        assert.equal(repo_result_key(payload()), null);
    });
});

describe('the undo and the repositories', () => {
    const archived = [{ branch: 'old/x', sha: 'a1b2c3d4e5f6', subject: 'the fix', age_days: 3 }];

    test('ARCHIVED is a table: BRANCH, LAST COMMIT, AGE, then RESTORE', () => {
        assert.deepEqual(ARCHIVED_COLUMNS.map((column) => column.label), ['BRANCH', 'LAST COMMIT', 'AGE']);
        const items = repo_restores(payload({ archived }), true);
        assert.deepEqual(items.map((item) => [item.branch, item.commit, item.age, item.press]), [['old/x', 'a1b2c3d4 · the fix', '3d', 'send']]);
    });

    test('newest commit first, an unknown age last', () => {
        const tips = [
            { branch: 'old', sha: 'a'.repeat(12), subject: 'old', age_days: 90 },
            { branch: 'unknown', sha: 'b'.repeat(12), subject: '', age_days: null },
            { branch: 'new', sha: 'c'.repeat(12), subject: 'new', age_days: 1 },
        ];
        const items = repo_restores(payload({ archived: tips }), true);
        assert.deepEqual(items.map((item) => [item.branch, item.age]), [['new', '1d'], ['old', '90d'], ['unknown', '']]);
        assert.equal(items[2].commit, 'bbbbbbbb', 'no subject, no dangling separator');
    });

    test('what the automatic cleanup pinned is counted apart and stands after the forced deletes', () => {
        const tips = [{ ...archived[0], branch: 'by/itself', age_days: 1, auto: true as const }, ...archived];
        const view = payload({ archived: tips, counts: { clean: 0, absorbed: 0, needs_you: 0, in_use: 0, prunable: 0, archived: 2 } });
        assert.equal(repo_archived_label(view), 'ARCHIVED 2 · 1 AUTO');
        const items = repo_restores(view, true);
        assert.deepEqual(items.map((item) => item.branch), ['old/x', 'by/itself']);
        assert.match(items[1].title, /^Cleaned up automatically\. Recreates by\/itself/);
    });

    test('each archived tip has a one-press RESTORE, dead while a walk runs or the rack is away', () => {
        assert.equal(repo_restores(payload({ archived }), false)[0].press, 'none');
        const walking = payload({ archived, verbs: verbs({ absorbed: { running: true, ok: false, why: 'x' } }) });
        assert.deepEqual([repo_restores(walking, true)[0].press, repo_restores(walking, true)[0].title], ['none', 'DELETE ABSORBED is running']);
    });

    test('chips only for more than one repository; the current one is not a press', () => {
        assert.deepEqual(repo_chips(payload({ repos: [{ key: 'one', label: 'one' }] }), true), []);
        const chips = repo_chips(payload({ repo: 'one', repos: [{ key: 'one', label: 'one' }, { key: 'two', label: 'two' }] }), true);
        assert.deepEqual(chips.map((chip) => [chip.key, chip.current, chip.press]), [['one', true, 'none'], ['two', false, 'send']]);
    });

    test('every value the bar sends is one the owner parses', () => {
        for (const request of [
            { verb: 'fetch' }, { verb: 'plan', plan: 'cleanup' }, { verb: 'plan', plan: null }, { verb: 'cleanup' },
            { verb: 'absorbed' }, { verb: 'prune' }, { verb: 'restore', branch: 'old/x' }, { verb: 'repo', repo: 'two' },
        ] as const) {
            assert.deepEqual(parse_repo_request(repo_value(request)), request);
        }
    });
});
