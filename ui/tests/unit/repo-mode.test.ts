import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import {
    RACK_DEAD,
    MODE_HUE,
    mode_switch,
    repo_notice,
    repo_states,
    repo_tip,
} from '../../src/agent-office/repo-mode.ts';
import type { OfficeRack } from '../../src/engine/terminal/agent-office-link.ts';
import type { RackSession } from '../../src/engine/terminal/multi-terminal-layout.ts';
import { build_repo_payload, parse_repo_payload, type RepoIsland, type RepoPayload } from '../../src/engine/terminal/repo-payload.ts';
import { build_harbor_view } from '../../src/engine/terminal/harbor-logic.ts';
import { HARBOR_FLAGS } from '../../src/config/harbor-flags.ts';
import { repo_verbs } from '../../src/agent-office/repo-verbs.ts';
import { NOT_A_REPOSITORY, not_a_repository_document } from '../fixtures/not-a-repository.ts';
import { repo_island_tone } from '../../src/engine/terminal/repo-scene-logic.ts';
import type { WorktreeButtonRow } from '../../src/engine/terminal/rack-view.ts';

// ── fixtures ────────────────────────────────────────────────────────────────

function island(branch: string, band: RepoIsland['band'], over: Partial<RepoIsland> = {}): RepoIsland {
    return {
        key: `branch:${branch}`,
        branch,
        band,
        verdict: `${band} verdict`,
        agents: 0,
        pr_number: null,
        pr_state: null,
        has_worktree: band === 'in_use',
        ...over,
    };
}

/** Built, then parsed, so a fixture is never one the view refuses. */
function payload(over: Partial<RepoPayload> = {}): RepoPayload {
    const raw: RepoPayload = {
        repo: null,
        repos: [],
        status: 'ready',
        error: null,
        base: 'main',
        base_behind_remote: 0,
        counts: { clean: 1, absorbed: 0, needs_you: 0, in_use: 1, prunable: 0, archived: 0 },
        islands: [island('main', 'main'), island('feat/a', 'in_use', { agents: 2 }), island('feat/done', 'clean')],
        overflow: 0,
        verbs: [],
        plan: null,
        progress: null,
        archived: [],
        fetch: { running: false, step: null, at: null, error: null },
        notice: null,
        ...over,
    };
    const parsed = parse_repo_payload(raw);
    assert.ok(parsed, 'the fixture is a payload the view accepts');
    return parsed;
}

function session(name: string, state: RackSession['state'], live = true): RackSession {
    return { session: name, state, live };
}

function worktree(branch: string): WorktreeButtonRow {
    return { branch, dirty: false, ahead: 1, pr_status: null, pr_url: null, pr_error: null, landed: false } as WorktreeButtonRow;
}

function rack(over: Partial<OfficeRack> = {}): OfficeRack {
    return { sessions: [], focused: null, reachable: true, frozen: false, repo: { open: false, view: null }, ...over };
}

// ── the switch ──────────────────────────────────────────────────────────────

describe('mode_switch', () => {
    test('no switch without a slot: the host cannot do it', () => {
        assert.equal(mode_switch(null, 'office', true), null);
        const { repo: _slot, ...no_slot } = rack();
        assert.equal(mode_switch(no_slot, 'office', true), null);
    });

    test('two words, OFFICE | REPO, the current one on; checked and edged by the view', () => {
        const office = mode_switch(rack(), 'office', true)!;
        assert.deepEqual(office.words.map((word) => [word.label, word.on]), [['OFFICE', true], ['REPO', false]]);
        assert.deepEqual([office.checked, office.edge], [false, MODE_HUE.office]);
        const repo = mode_switch(rack(), 'repo', true)!;
        assert.deepEqual(repo.words.map((word) => [word.label, word.on]), [['OFFICE', false], ['REPO', true]]);
        assert.deepEqual([repo.checked, repo.edge], [true, MODE_HUE.repo]);
        assert.notEqual(MODE_HUE.office, MODE_HUE.repo, 'the state reads without reading the word');
    });

    test('going to REPO is dead while the rack cannot take a click, and says why', () => {
        const dead = mode_switch(rack(), 'office', false);
        assert.equal(dead?.dead, true);
        assert.equal(dead?.title, RACK_DEAD);
        assert.equal(mode_switch(rack(), 'office', true)?.dead, false);
    });

    test('going back to OFFICE is never dead: leaving the repository needs no rack', () => {
        assert.equal(mode_switch(rack(), 'repo', false)?.dead, false);
    });
});

// ── the tip ─────────────────────────────────────────────────────────────────

describe('repo_tip', () => {
    test('the tip carries the branch, the band and the verdict', () => {
        const tip = repo_tip(island('feat/old', 'absorbed', { verdict: 'IN MAIN · squash-merged as #57' }));
        assert.equal(tip.branch, 'feat/old');
        assert.equal(tip.band, 'ABSORBED');
        assert.equal(tip.verdict, 'IN MAIN · squash-merged as #57');
        assert.equal(tip.tone, repo_island_tone('absorbed'));
    });

    test('the base branch reads BASE; IN USE wears its session state hue', () => {
        assert.equal(repo_tip(island('main', 'main')).band, 'BASE');
        assert.equal(repo_tip(island('feat/a', 'in_use'), 'attention').tone, repo_island_tone('in_use', 'attention'));
        assert.equal(repo_tip(island('feat/b', 'needs_you')).band, 'NEED YOU');
    });
});

// ── the notice ──────────────────────────────────────────────────────────────

describe('repo_notice', () => {
    test('waits while there is no view, and while it warms', () => {
        assert.equal(repo_notice(null)?.head, 'WAITING FOR THE REPOSITORY');
        assert.equal(repo_notice(payload({ status: 'warming' }))?.head, 'WAITING FOR THE REPOSITORY');
    });

    test('prints the error on error and on unreachable', () => {
        const error = repo_notice(payload({ status: 'error', error: 'git: not a repository' }));
        assert.deepEqual(error, { head: 'REPOSITORY ERROR', body: 'git: not a repository' });
        const away = repo_notice(payload({ status: 'unreachable', error: 'connection refused' }));
        assert.deepEqual(away, { head: 'REPOSITORY UNREACHABLE', body: 'connection refused' });
        assert.ok(repo_notice(payload({ status: 'unreachable', error: null }))?.body, 'never an empty panel');
    });

    test('a directory that is not a repository: its sentence as is, and all four buttons off', () => {
        const now_s = 1_788_700_000;
        const harbor = build_harbor_view(not_a_repository_document(now_s), true, [], null, now_s * 1000, HARBOR_FLAGS.max_islands);
        const built = build_repo_payload(harbor, {
            repo: 'notes-1a2b', repos: [{ key: 'notes-1a2b', label: 'notes' }], plan_verb: null, progress: null,
            walking: null, fetch_posting: false, notice: null, now_s,
        });
        // Across the wire as the office receives it.
        const view = parse_repo_payload(JSON.parse(JSON.stringify(built)));
        assert.ok(view);
        assert.deepEqual(repo_notice(view), { head: 'REPOSITORY ERROR', body: NOT_A_REPOSITORY });
        const buttons = repo_verbs(view, null, true);
        assert.equal(buttons.length, 4);
        for (const button of buttons) assert.equal(button.press, 'none', button.id);
    });

    test('a ready view draws islands, no panel', () => {
        assert.equal(repo_notice(payload()), null);
    });
});

// ── the states map ──────────────────────────────────────────────────────────

describe('repo_states', () => {
    test('keys by the payload\'s island key; the state that wants the operator most wins', () => {
        const states = repo_states(rack({
            sessions: [session('wt-a', 'busy'), session('wt-a2', 'attention'), session('wt-done', 'free')],
            worktrees: { 'wt-a': worktree('feat/a'), 'wt-a2': worktree('feat/a'), 'wt-done': worktree('feat/done') },
        }), payload());
        assert.deepEqual([...states], [['branch:feat/a', 'attention'], ['branch:feat/done', 'free']]);
    });

    test('a dead session, a session with no worktree row and a branch with no island lend nothing', () => {
        const states = repo_states(rack({
            sessions: [session('wt-a', 'busy', false), session('plain', 'busy'), session('wt-x', 'busy')],
            worktrees: { 'wt-a': worktree('feat/a'), 'wt-x': worktree('feat/elsewhere') },
        }), payload());
        assert.equal(states.size, 0);
    });

    test('no view, no map', () => {
        assert.equal(repo_states(rack({ sessions: [session('wt-a', 'busy')], worktrees: { 'wt-a': worktree('feat/a') } }), null).size, 0);
    });
});
