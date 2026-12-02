import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import {
    RACK_DEAD,
    repo_button,
    repo_notice,
    repo_states,
    repo_tip,
} from '../../src/agent-office/repo-mode.ts';
import type { OfficeRack } from '../../src/engine/terminal/agent-office-link.ts';
import type { RackSession } from '../../src/engine/terminal/multi-terminal-layout.ts';
import { parse_repo_payload, type RepoIsland, type RepoPayload } from '../../src/engine/terminal/repo-payload.ts';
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

describe('repo_button', () => {
    test('no button without a slot: the host cannot do it', () => {
        assert.equal(repo_button(null, 'office', true), null);
        const { repo: _slot, ...no_slot } = rack();
        assert.equal(repo_button(no_slot, 'office', true), null);
    });

    test('the label flips with the mode', () => {
        assert.equal(repo_button(rack(), 'office', true)?.label, 'REPO');
        assert.equal(repo_button(rack(), 'repo', true)?.label, 'OFFICE');
    });

    test('REPO is dead while the rack cannot take a click, and says why', () => {
        const button = repo_button(rack(), 'office', false);
        assert.equal(button?.dead, true);
        assert.equal(button?.title, RACK_DEAD);
        assert.equal(repo_button(rack(), 'office', true)?.dead, false);
    });

    test('OFFICE is never dead: leaving the repository needs no rack', () => {
        assert.equal(repo_button(rack(), 'repo', false)?.dead, false);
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
