import { mount } from '@vue/test-utils';
import { expect, test } from 'vitest';
import RepoVerbBar from '../../src/agent-office/RepoVerbBar.vue';
import type { RepoPayload } from '../../src/engine/terminal/repo-payload.ts';

const view: RepoPayload = {
    repo: null,
    repos: [],
    status: 'ready',
    error: null,
    base: 'main',
    base_behind_remote: 0,
    counts: { clean: 1, absorbed: 0, needs_you: 0, in_use: 0, prunable: 0, archived: 0 },
    islands: [],
    overflow: 0,
    verbs: [
        { id: 'fetch', count: 0, ok: true, why: null, running: false },
        { id: 'cleanup', count: 1, ok: true, why: null, running: false },
    ],
    plan: null,
    progress: null,
    archived: [],
    fetch: { running: false, step: null, at: null, error: null },
    notice: null,
};
const planned: RepoPayload = {
    ...view,
    plan: {
        verb: 'cleanup',
        total: 1,
        remove_worktrees: ['feat/demo'],
        remove_outside: [],
        delete_branches: [],
        prune: [],
        refused: [],
        truncated: false,
    },
};

async function preview() {
    const bar = mount(RepoVerbBar, { props: { view, usable: true } });
    const cleanup = bar.findAll('.repo-bar__verb').find((button) => button.text().includes('CLEANUP'));
    if (!cleanup) throw new Error('Missing CLEANUP');
    const sent = () => bar.emitted<[string]>('repo')?.map(([payload]) => JSON.parse(payload));
    await cleanup.trigger('click');
    await cleanup.trigger('click');
    expect(sent()).toEqual([{ verb: 'plan', plan: 'cleanup' }]);
    await bar.setProps({ view: planned });
    expect(bar.text()).toContain('feat/demo');
    return { bar, cleanup, sent };
}

test('cleanup waits for a visible preview and a separate confirmation', async () => {
    const { cleanup, sent } = await preview();
    await cleanup.trigger('click');
    expect(sent()).toEqual([{ verb: 'plan', plan: 'cleanup' }, { verb: 'cleanup' }]);
});

test('Escape closes the key before cancelling cleanup and clears the previous confirmation', async () => {
    const { bar, cleanup, sent } = await preview();
    await bar.get('button[title=KEY]').trigger('click');
    const root = bar.get('.repo-bar');
    await root.trigger('keydown', { key: 'Escape' });
    expect(sent()).toHaveLength(1);
    await root.trigger('keydown', { key: 'Escape' });
    expect(sent()?.at(-1)).toEqual({ verb: 'plan', plan: null });
    await bar.setProps({ view });
    await cleanup.trigger('click');
    expect(sent()?.at(-1)).toEqual({ verb: 'plan', plan: 'cleanup' });
});
