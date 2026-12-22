import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import ForYouCard from '../../src/agent-rack/ForYouCard.vue';

const rack = {
    focused: 'other', reachable: true, frozen: false,
    sessions: [
        { session: 'renamed', auto_name: 'Release checks', lineage: { id: 'a' }, state: 'free' as const, live: true },
        { session: 'b', auto_name: 'Review', lineage: { id: 'b' }, state: 'free' as const, live: true },
    ],
};
const item = { id: 1, asked: 1234, session: 'original', lineage: 'a', text: 'Pull main', context: '<b>Two things</b>', done: null };
const props = { rack, revision: 'first', origin: 'https://rack.example' };
beforeEach(() => {
    localStorage.clear();
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
});
afterEach(() => vi.unstubAllGlobals());

test('new requests update the counts without opening the list', async () => {
    const next = { ...item, id: 2, text: 'Choose a release date' };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(Response.json({ items: [item], requested: 1 }))
        .mockResolvedValueOnce(Response.json({ items: [item, next], requested: 2 })));
    const view = mount(ForYouCard, { props });
    await flushPromises();
    const heading = view.get('.heading');
    expect(heading.attributes('aria-expanded')).toBe('false');
    expect(heading.text()).toContain('1 open');
    expect(view.find('.list').exists()).toBe(false);
    await view.setProps({ revision: 'next' });
    await flushPromises();
    expect(heading.text()).toContain('2 open');
    expect(heading.text()).toContain('2 requested today');
    expect(view.find('[role=separator]').exists()).toBe(false);
    await heading.trigger('click');
    expect(heading.attributes('aria-expanded')).toBe('true');
    expect(view.text()).toContain(next.text);
});

test('the bottom grip resizes the checklist, survives folding and resets to content height', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(Response.json({ items: [item], requested: 1 })));
    const view = mount(ForYouCard, { props });
    await flushPromises();
    await view.get('.heading').trigger('click');
    const grip = view.get('[role=separator]');
    const section = view.get<HTMLElement>('.canvas-section').element;
    vi.spyOn(section, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 320, 200));
    expect(section.style.height).toBe('auto');
    await grip.trigger('keydown.up');
    expect(section.style.height).toBe('176px');
    await view.get('.heading').trigger('click');
    expect(view.find('[role=separator]').exists()).toBe(false);
    await view.get('.heading').trigger('click');
    expect(view.get<HTMLElement>('.canvas-section').element.style.height).toBe('176px');
    await view.get('[role=separator]').trigger('keydown.home');
    expect(view.find('.list--auto').exists()).toBe(true);
});

test('the pooled list follows identity, keeps order and refreshes only on a change', async () => {
    const items = [item, { ...item, id: 2, text: 'Restart server', context: '' }, { ...item, id: 3, lineage: 'b' }];
    const fetcher = vi.fn().mockResolvedValueOnce(Response.json({ items, requested: 2 }))
        .mockResolvedValueOnce(Response.json({ items: [], requested: 0 }));
    vi.stubGlobal('fetch', fetcher);
    const view = mount(ForYouCard, { props });
    await flushPromises();
    await view.get('.heading').trigger('click');
    expect(view.text()).toContain('3 open');
    expect(view.text()).toContain('2 requested today');
    expect(view.findAll('.group')).toHaveLength(2);
    expect(view.find('blockquote').exists()).toBe(false);
    const context = view.get('.context');
    expect(view.findAll('.context')).toHaveLength(2);
    await context.trigger('click');
    expect(context.attributes('aria-expanded')).toBe('true');
    expect(view.get('blockquote').text()).toBe(item.context);
    expect(view.find('blockquote b').exists()).toBe(false);
    await context.trigger('click');
    expect(view.find('blockquote').exists()).toBe(false);
    expect(view.get('.session').text()).toContain('Release checks');
    expect(view.findAll('.session')[1]!.text()).toContain('Review');
    await view.get('.session').trigger('click');
    expect(view.emitted('select')).toEqual([['renamed']]);
    await view.get('.heading').trigger('click');
    expect(view.find('.list').exists()).toBe(false);
    await view.get('.heading').trigger('click');
    await view.setProps({ rack: { ...rack, focused: 'renamed' }, stale: true });
    expect(view.get('[role=checkbox]').attributes('disabled')).toBeDefined();
    expect(fetcher).toHaveBeenCalledTimes(1);
    await view.setProps({ revision: 'next' });
    await flushPromises();
    expect(view.find('section').exists()).toBe(false);
});

test('closing hides questions and completions until the same session returns, even under another name', async () => {
    const items = [
        item,
        { ...item, id: 2, text: 'Choose a date', done: 2345 },
        { ...item, id: 3, lineage: 'b', text: 'Check the login flow', asked: 100 },
    ];
    const fetcher = vi.fn().mockResolvedValueOnce(Response.json({ items, requested: 2 }));
    vi.stubGlobal('fetch', fetcher);
    const view = mount(ForYouCard, { props });
    await flushPromises();
    await view.get('.heading').trigger('click');
    await view.get('.task').trigger('click');
    expect(view.emitted('find')).toEqual([['renamed', 'Pull main']]);
    expect(view.emitted('select')).toBeUndefined();
    expect(view.find('blockquote').exists()).toBe(false);
    const [first, second] = rack.sessions;
    await view.setProps({ rack: { ...rack, sessions: [{ ...first!, live: false }, second!] } });
    expect(view.text()).toContain('1 open');
    expect(view.text()).toContain('0 requested today');
    expect(view.text()).toContain('Check the login flow');
    expect(view.text()).not.toContain('Pull main');
    expect(view.find('.done').exists()).toBe(false);
    const replacement = { ...first!, session: item.session, lineage: { id: 'other' } };
    await view.setProps({ rack: { ...rack, sessions: [replacement] } });
    expect(view.find('section').exists()).toBe(false);
    const resumed = { ...first!, session: 'vc-7', auto_name: 'Release approval' };
    await view.setProps({ rack: { ...rack, sessions: [replacement, resumed] } });
    expect(view.text()).toContain('1 open');
    expect(view.text()).toContain('2 requested today');
    expect(view.get('.session').text()).toContain('Release approval');
    expect(view.get('.done p').text()).toContain('Release approval · Choose a date');
    await view.get('.task').trigger('click');
    expect(view.emitted('find')?.at(-1)).toEqual(['vc-7', item.text]);
    expect(fetcher).toHaveBeenCalledTimes(1);
    await view.setProps({ stale: true });
    expect(view.get('.task').attributes('disabled')).toBeDefined();
});

test('a tick sends only its id behind the decision secret and moves it to completed today', async () => {
    const secret = 's'.repeat(43);
    const fetcher = vi.fn().mockResolvedValueOnce(Response.json({ items: [item], requested: 1 }))
        .mockResolvedValueOnce(Response.json({ secret }))
        .mockResolvedValueOnce(Response.json({ ok: true, changed: true }))
        .mockResolvedValueOnce(Response.json({ items: [{ ...item, done: 2345 }], requested: 1 }));
    vi.stubGlobal('fetch', fetcher);
    const view = mount(ForYouCard, { props });
    await flushPromises();
    await view.get('.heading').trigger('click');
    await view.findAll('[role=checkbox]')[1]!.trigger('click');
    await flushPromises();
    expect(fetcher).toHaveBeenCalledWith(props.origin + '/inbox/tasks', expect.objectContaining({
        method: 'POST', body: '{"id":1,"done":true}', headers: expect.objectContaining({ 'X-VC-Decision-Secret': secret }),
    }));
    expect(view.text()).toContain('0 open');
    expect(view.text()).toContain('1 completed today');
    expect(view.get('.done p').text()).toContain('Release checks · Pull main');
    expect(view.find('[role=checkbox]').exists()).toBe(false);
});

test('a failed read offers retry and a failed write leaves the task visible', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(Response.json({ items: [{}] }))
        .mockResolvedValueOnce(Response.json({ items: [item], requested: 1 }))
        .mockRejectedValue(new Error('offline')));
    const view = mount(ForYouCard, { props: { ...props, origin: 'https://other.example' } });
    await flushPromises();
    await view.get('[role=alert] button').trigger('click');
    await flushPromises();
    await view.get('.heading').trigger('click');
    await view.findAll('[role=checkbox]')[1]!.trigger('click');
    await flushPromises();
    expect(view.get('[role=alert]').text()).toContain('Could not');
    expect(view.text()).toContain('1 open');
});

test("a session's box ticks every open task shown for it, and no other session's", async () => {
    const secret = 's'.repeat(43);
    const items = [item, { ...item, id: 2, text: 'Restart server' }, { ...item, id: 3, lineage: 'b', session: 'b' }];
    const fetcher = vi.fn().mockResolvedValueOnce(Response.json({ items, requested: 3 }))
        .mockResolvedValueOnce(Response.json({ secret }))
        .mockResolvedValueOnce(Response.json({ ok: true, changed: true }))
        .mockResolvedValueOnce(Response.json({ items: items.map((i) => i.id === 3 ? i : { ...i, done: 2345 }), requested: 3 }));
    vi.stubGlobal('fetch', fetcher);
    const view = mount(ForYouCard, { props: { ...props, origin: 'https://third.example' } });
    await flushPromises();
    await view.get('.heading').trigger('click');
    const box = view.get('[aria-label="Mark all 2 done: Release checks"]');
    await box.trigger('click');
    await flushPromises();
    expect(fetcher).toHaveBeenCalledWith('https://third.example/inbox/tasks', expect.objectContaining({
        method: 'POST', body: '{"ids":[1,2],"done":true}',
    }));
    expect(view.text()).toContain('1 open');
    expect(view.text()).toContain('2 completed today');
    expect(view.findAll('.group')).toHaveLength(1);
    expect(view.find('[aria-label="Mark all 1 done: Review"]').exists()).toBe(true);
});
