import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import type { HistoryConversation, HistoryTurn } from '@tldrack/schemas/agent-history.ts';
import { relock_local_access, unlock_local_access } from '../../src/engine/terminal/local-network-gate.ts';
import LayaConversation from '../../src/laya-review/LayaConversation.vue';

afterEach(() => {
    vi.unstubAllGlobals();
    relock_local_access();
});

const HOOK = 'Stop hook blocking error from command "checks": failed\nsrc/a.ts: error TS2322: Type \'{ x: 1 }\'\nsrc/b.ts: error TS6133';
const texts: [string, string][] = [
    ['human', 'Add a hotkey'],
    ['agent', 'Building it now.'],
    ['machine', `<task-notification>\n<summary>Workspace checks failed</summary>\n</task-notification>\n<system-reminder>\n${HOOK}\n</system-reminder>`],
    ['machine', '<task-notification>\n<task-id>t1</task-id>\n<summary>Agent "map" completed</summary>\n<result>## Found\n\n**Two** places.</result>\n</task-notification>'],
    ['machine', '<task-notification>\n<summary>Monitor event: "suite"</summary>\n<event>219 passed</event>\n</task-notification>'],
    ['machine', 'The hotkey is built; next, try it.'],
    ['agent', 'The hotkey is ready.'],
];

test('a turn shows what the harness said in one line each, with its tags gone and its output folded', async () => {
    const messages = texts.map(([role, text], seq) => ({ seq, ts: 1_790_000_000 + seq, role, text }));
    const session = { file_id: 7, session_id: 's1', source: 'claude', profile: null, kind: 'main', title: 'Hotkey', cwd: null };
    const page: HistoryConversation = { session, messages, first_user: null, before: null, after: null, indexed_at: null };
    vi.stubGlobal('fetch', async () => Response.json(page));
    unlock_local_access();
    const turn = {
        status: 'linked',
        file_id: 7,
        closing_seq: 6,
        request: { seq: 0, ts: null, role: 'human', text: 'Add a hotkey' },
        ask: { seq: 0, ts: null, role: 'human', text: 'Add a hotkey' },
        woke_by: 'human',
        closing_tail: null,
    } as unknown as HistoryTurn;
    const view = mount(LayaConversation, { props: { text: 'The hotkey is ready.', at: null, open: true, turn } });
    await flushPromises();
    await view.findAll('button').find((b) => b.text().includes('messages in this turn'))!.trigger('click');
    await vi.waitFor(() => expect(view.find('.ln-report strong').exists()).toBe(true));

    expect(view.findAll('.ln-line').map((line) => line.text())).toEqual([
        'Workspace checks failed',
        'Agent "map" completed',
        'Monitor event: "suite"',
    ]);
    const folds = view.findAll('details');
    expect(folds.map((f) => f.find('summary').text())).toEqual(['HOOK OUTPUT · 3 lines', 'REPORT · 3 lines', 'DETAILS · 1 line']);
    expect(folds.every((f) => (f.element as HTMLDetailsElement).open === false)).toBe(true);
    expect(folds[0].find('pre').element.textContent).toBe(HOOK);
    expect(folds[1].find('h2').text()).toBe('Found');
    expect(view.find('.ln-event').text()).toBe('219 passed');
    // A recap is words already, and reads as it did.
    expect(view.text()).toContain('The hotkey is built; next, try it.');
    expect(view.text()).not.toMatch(/<\/?(task-notification|system-reminder|summary|result)>/);
    view.unmount();
});
