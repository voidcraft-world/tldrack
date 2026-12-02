/**
 * `GET /plugin/worktree/branches` from a bridge that started in a directory that is not a git
 * repository, with no entry in `plugins.worktree.repos` that is one: the document the plugin
 * answers once its one sweep has run (`plugins/worktree/tests/test_harbor.py`
 * `TestADirectoryThatIsNotARepository` reads the same document off a real temporary directory).
 *
 * Shared by `repo-payload.test.ts`, `repo-owner.test.ts` and `rack-http-transport-repo.test.ts`.
 */
import type { HarborState } from '../../src/agent-rack/worktree-client.ts';

/** The plugin's `branches.NOT_A_REPOSITORY`, word for word. */
export const NOT_A_REPOSITORY = 'this directory is not a git repository, so it has no branches to show';

export function not_a_repository_document(now_s: number): HarborState {
    return {
        status: 'ready',
        generated_at: now_s - 1,
        age_seconds: 1,
        error: null,
        git_ok: false,
        git_error: NOT_A_REPOSITORY,
        base: 'main',
        pr_remote: 'origin',
        capabilities: { ahead_behind: true },
        repo: '~/notes',
        stash_count: 0,
        fetch: { status: 'idle', step: null, error: null, at: null },
        pr_index: { fetched_at: null, count: 0, error: null, stale: true, refreshing: false, truncated: false },
        brief: { status: 'idle', step: null, done: 0, total: 0, cost_usd: 0, note: null, error: null, at: null, count: 0, model: 'haiku' },
        branches: [],
        remote_branches: [],
        remote_error: null,
        worktrees: [],
        archived: [],
    };
}
