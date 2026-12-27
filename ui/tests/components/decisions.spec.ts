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

async function open_decisions(state: LeadState = waiting) {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ sessions: [] })));
    vi.mocked(fetch_lead_state).mockResolvedValue(state);
    const page = mount(DecisionsPage, { attachTo: document.body });
    await flushPromises();
    expect(page.text()).toContain('1 blocking');
    return page;
}

test('only the explicitly confirmed option is submitted and the completed decision leaves the list', async () => {
    const page = await open_decisions();
    const buttons = page.findAll('.lead__btn--option');
    await buttons[0].trigger('click');
    await buttons[1].trigger('click');
    expect(post_decision).not.toHaveBeenCalled();
    vi.mocked(post_decision).mockResolvedValue({ ok: true, reopened: ['S2'] });
    vi.mocked(fetch_lead_state).mockResolvedValue({ runs: [] });
    await page.get('.lead__confirm').trigger('click');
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

test('Blocking only preserves drafts, held runs and the total while the last blocker clears', async () => {
    const run = waiting.runs[0];
    const note = { ...run.decisions[0], key: 'name', title: 'File name?', options: null, blocking: false };
    const hold = { at: 1, by: 'manager', reason: 'Pause', waiting: { events: 0, questions: 0, blocking: 0, decisions: 0 } };
    const held = { ...run, id: 'paused', hold, decisions: [] };
    const page = await open_decisions({ runs: [{ ...run, decisions: [...run.decisions, note] }, held] });
    const filter = page.get('input[type=checkbox]');
    await page.get('[title="Answer in your own words"]').trigger('click');
    await page.get('.lead__answer input').setValue('Draft');
    await filter.setValue(true);
    expect(page.findAll('.lead__title').map((title) => title.text())).toEqual(['Which storage?']);
    expect(page.get('[aria-label="Run paused"]').isVisible()).toBe(true);
    expect(document.title).toBe('Decisions · 2 waiting · 1 blocking · 1 held');

    vi.mocked(fetch_lead_state).mockResolvedValue({ runs: [{ ...run, decisions: [note] }, held] });
    document.dispatchEvent(new Event('visibilitychange'));
    await flushPromises();
    expect(page.get('.decisions__empty').text()).toContain('No blocking decisions');
    expect(page.get('[aria-label="Run run"]').isVisible()).toBe(false);
    expect(page.get('[aria-label="Run paused"]').isVisible()).toBe(true);
    await filter.setValue(false);
    expect(page.get<HTMLInputElement>('.lead__answer input').element.value).toBe('Draft');
    expect(post_decision).not.toHaveBeenCalled();
});

test('showing a file leaves the pending choice intact, including when Finder refuses', async () => {
    const run = waiting.runs[0];
    const question = { ...run.decisions[0], detail: 'Inspect docs/store.md.' };
    const page = await open_decisions({ runs: [{ ...run, decisions: [question] }] });
    await page.get('.lead__btn--option').trigger('click');
    vi.mocked(post_decision).mockResolvedValue({ ok: false, error: 'File unavailable', reopened: [] });
    await page.get('.decision-path').trigger('click');
    await flushPromises();
    expect(vi.mocked(post_decision).mock.calls[0][1]).toEqual({ verb: 'reveal', key: 'store', path: 'docs/store.md' });
    expect(page.get('[role=alert]').text()).toContain('Could not show in Finder');
    expect(page.get('.lead__btn--option').attributes('aria-pressed')).toBe('true');
    page.unmount();
});
