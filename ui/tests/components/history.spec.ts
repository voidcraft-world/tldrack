import { mount, flushPromises } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import AgentHistoryPane from '../../src/agent-rack/AgentHistoryPane.vue';

const session = { file_id: 7, session_id: 'alpha', source: 'local', profile: null, kind: 'shell', title: 'Notes', cwd: '/work' };
const message = { seq: 3, ts: 500, role: 'user', text: 'Find <b>this</b>' };
const hit = { ...session, ...message, snippet: message.text };
const page = { hits: [hit], next_offset: 1, indexed_at: 100 };
const conversation = { session, messages: [message], before: 1, after: 5, indexed_at: 100 };
const request = vi.fn<typeof fetch>();
const reply = (body: unknown, status = 200) => request.mockResolvedValueOnce(Response.json(body, { status }));
const mount_history = () => mount(AgentHistoryPane, { props: { bridge_origin: location.origin, initial_query: 'find' } });

beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    vi.stubGlobal('fetch', request);
    HTMLElement.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
    request.mockReset();
});

test('search paginates, highlights text safely and opens messages around the selected hit', async () => {
    reply(page);
    const view = mount_history();
    await flushPromises();
    expect(view.get('.history__snippet mark').text()).toBe('Find');
    expect(view.find('b').exists()).toBe(false);
    reply({ ...page, next_offset: null, hits: [{ ...hit, seq: 9 }] });
    await view.get('.history__results .history__button').trigger('click');
    await flushPromises();
    expect(request.mock.calls[1][0]).toContain('offset=1');
    expect(view.findAll('.history__hit')).toHaveLength(2);
    reply(conversation);
    await view.get('.history__hit').trigger('click');
    await flushPromises();
    expect(request.mock.calls[2][0]).toContain('around=3');
    expect(view.get('.history__message--selected .history__text').text()).toBe(message.text);
    expect(view.find('b').exists()).toBe(false);
    reply({ ...conversation, before: null, messages: [{ ...message, seq: 1 }] });
    await view.get('.history__messages button').trigger('click');
    await flushPromises();
    expect(request.mock.calls[3][0]).toContain('before=1');
    expect(view.find('[data-seq="1"]').exists()).toBe(true);
    reply({ error: 'Unavailable' }, 503);
    await view.get('.history__messages button').trigger('click');
    await flushPromises();
    expect(request.mock.calls[4][0]).toContain('after=5');
    expect(view.get('[role=alert]').text()).toBe('Unavailable');
    await view.get('[aria-label="Close history"]').trigger('click');
    expect(view.emitted('close')).toEqual([[]]);
});

test('typing aborts the previous search, debounces and recovers from bridge errors', async () => {
    reply({ error: 'Busy' }, 503);
    const view = mount_history();
    await flushPromises();
    expect(view.get('[role=alert]').text()).toBe('Busy');
    const input = view.get('.history__search');
    await input.setValue('bo');
    await input.setValue('book');
    expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
    expect(request).toHaveBeenCalledTimes(1);
    reply({ ...page, hits: [], next_offset: null });
    await vi.advanceTimersByTimeAsync(250);
    await flushPromises();
    expect(request.mock.calls[1][0]).toContain('q=book');
    expect(view.text()).toContain('No matching messages');
    reply(page);
    await view.get('form').trigger('submit');
    await flushPromises();
    expect(view.findAll('.history__hit')).toHaveLength(1);
});

test('refresh re-queries after the index finishes and stops polling on unmount', async () => {
    reply(page);
    const view = mount_history();
    await flushPromises();
    const status = (start: number, running: boolean) => ({ scheduler: { child_running: running, last: { started_at: start, exit: 0 } } });
    reply(status(1, false));
    reply({ queued: true });
    reply(status(1, true));
    reply(status(2, false));
    reply({ ...page, hits: [], next_offset: null });
    await view.get('.history__meta button').trigger('click');
    await flushPromises();
    expect(request.mock.calls[2][1]?.method).toBe('POST');
    await vi.advanceTimersByTimeAsync(1000);
    await flushPromises();
    expect(view.get('.history__meta button').attributes('disabled')).toBeDefined();
    await vi.advanceTimersByTimeAsync(3000);
    await flushPromises();
    expect(view.get('[role=status]').text()).toBe('Index refreshed');
    expect(view.text()).toContain('No matching messages');
    view.unmount();
    expect(request.mock.calls.at(-1)?.[1]?.signal?.aborted).toBe(true);
});
