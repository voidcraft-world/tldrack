import { mount, flushPromises } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import DecisionsPage from '../../src/decisions/DecisionsPage.vue';
import { fetch_lead_state, post_decision, type LeadState } from '../../src/agent-rack/lead-client.ts';

vi.mock('../../src/agent-rack/lead-client.ts', async (original) => ({
    ...(await original<typeof import('../../src/agent-rack/lead-client.ts')>()),
    fetch_lead_state: vi.fn(),
    post_decision: vi.fn(),
}));

const waiting: LeadState = {
    runs: [
        {
            id: 'run',
            title: 'Storage',
            state: 'open',
            lead_session: 'manager',
            lead_live: true,
            profile: null,
            plan_path: null,
            created_at: 1,
            steps: [],
            decisions: [
                {
                    key: 'store',
                    source: 'lead',
                    session: 'manager',
                    run_id: 'run',
                    title: 'Which storage?',
                    detail: '',
                    options: ['Files', 'Database'],
                    opened_at: 1,
                    defer_until: null,
                    deferred: false,
                    blocking: true,
                    assumption: null,
                    state: 'open',
                    steps: ['S2'],
                },
            ],
        },
    ],
};

afterEach(() => {
    vi.resetAllMocks();
    vi.unstubAllGlobals();
    document.title = '';
});

async function open_decisions() {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ sessions: [] })));
    vi.mocked(fetch_lead_state).mockResolvedValue(waiting);
    const page = mount(DecisionsPage);
    await flushPromises();
    expect(page.text()).toContain('1 blocking');
    return page;
}

test('only the twice-confirmed option is submitted and the completed decision leaves the list', async () => {
    const page = await open_decisions();
    const buttons = page.findAll('.lead__btn--option');
    await buttons[0].trigger('click');
    await buttons[1].trigger('click');
    expect(post_decision).not.toHaveBeenCalled();
    vi.mocked(post_decision).mockResolvedValue({ ok: true, reopened: ['S2'] });
    vi.mocked(fetch_lead_state).mockResolvedValue({ runs: [] });
    await buttons[1].trigger('click');
    await flushPromises();
    expect(post_decision).toHaveBeenCalledOnce();
    expect(vi.mocked(post_decision).mock.calls[0][1]).toEqual({ verb: 'answer', key: 'store', kind: 'option', answer: 'Database' });
    expect(page.get('.decisions__line').text()).toContain('reopened S2');
    expect(page.find('.lead__btn--option').exists()).toBe(false);
});

test('an interrupted poll keeps last-known decisions readable and locks actions until recovery', async () => {
    const page = await open_decisions();
    vi.mocked(fetch_lead_state).mockResolvedValueOnce(null);
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(page.get('[role=alert]').text()).toContain('last one');
    const button = page.get('.lead__btn--option');
    expect(button.attributes('disabled')).toBeDefined();
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(button.attributes('disabled')).toBeUndefined();
    expect(page.find('[role=alert]').exists()).toBe(false);
    page.unmount();
    document.dispatchEvent(new Event('visibilitychange'));
    expect(fetch_lead_state).toHaveBeenCalledTimes(3);
});
