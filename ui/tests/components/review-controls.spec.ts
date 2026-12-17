import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { relock_local_access, unlock_local_access } from '../../src/engine/terminal/local-network-gate.ts';
import LayaNameCard from '../../src/laya-review/LayaNameCard.vue';
import LayaPrompt from '../../src/laya-review/LayaPrompt.vue';
import VerifierCard from '../../src/laya-review/VerifierCard.vue';

afterEach(() => {
    relock_local_access();
    vi.unstubAllGlobals();
});

test('a pasted document folds separately from the prompt, and a new prompt starts closed', async () => {
    const text = 'Review this\n<pasted_content id="sample">\nline one\nline two\n</pasted_content id="sample">';
    const view = mount(LayaPrompt, { props: { head: 'Request', text, chars: 1200 } });
    const toggle = view.get('button');
    expect(toggle.attributes('aria-expanded')).toBe('false');
    expect(view.get('.am').attributes('id')).toBe(toggle.attributes('aria-controls'));
    expect(view.text()).not.toContain('line one');
    await toggle.trigger('click');
    expect(view.text()).toContain('of 1,200 characters');
    expect(view.get('details pre').text()).toBe('line one\nline two');
    await view.get('summary').trigger('click');
    expect(toggle.attributes('aria-expanded')).toBe('true');
    await view.setProps({ text: 'Next request', chars: null });
    expect(toggle.attributes('aria-expanded')).toBe('false');
    expect(view.find('details').exists()).toBe(false);
    await view.get('.am').trigger('click');
    expect(toggle.attributes('aria-expanded')).toBe('true');
    expect(view.text()).not.toContain('characters');
});

test('wrong name keeps the draft after a refusal and emits only the accepted correction', async () => {
    const item = {
        session: 'alpha',
        aliases: [],
        shown: 'setup',
        label: null,
        named: { session: 'alpha', name: 'setup', at: 20, model: null, request: 'Configure checks', request_chars: 25 },
    };
    const corrected = {
        ...item,
        shown: 'checks',
        label: { verdict: 'wrong', via: 'card', at: 21, better: 'checks' },
        relabeled: true,
    } as const;
    const send = vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(Response.json({ error: 'Try later' }, { status: 503 }))
        .mockResolvedValueOnce(Response.json(corrected));
    vi.stubGlobal('fetch', send);
    unlock_local_access();
    const view = mount(LayaNameCard, { props: { view: item, error: null, since: 10 } });
    const wrong = view.get('button[aria-expanded]');
    await wrong.trigger('click');
    await view.get('input').setValue('  checks  ');
    await view.get('form').trigger('submit');
    await flushPromises();
    expect(view.emitted('labelled')).toBeUndefined();
    expect(view.get('[role=status]').text()).toContain('Try later');
    expect(view.get('input').element.value).toBe('  checks  ');
    await view.get('form').trigger('submit');
    await flushPromises();
    expect(JSON.parse(String(send.mock.calls[1][1]?.body))).toEqual({ session: 'alpha', verdict: 'wrong', better: 'checks', since: 10 });
    expect(view.emitted('labelled')).toEqual([[corrected]]);
    await view.setProps({ view: corrected });
    expect(view.find('form').exists()).toBe(false);
    expect(wrong.attributes('aria-pressed')).toBe('true');
    expect(view.text()).toContain('checks');
});

test('a refreshed verifier preview requires fresh confirmation of the exact digest shown', async () => {
    const card = {
        v: 1,
        repository: 'example/rack',
        at: '2026-10-01T12:00:00Z',
        pairs: 23,
        ready: true,
        digest: 'a'.repeat(64),
        files: { 'VERIFIER.md': 'First preview', 'REPRODUCE.md': 'Run the evaluation', 'golden/agent-open-work.jsonl': '' },
    };
    const refreshed = { ...card, digest: 'b'.repeat(64), files: { ...card.files, 'VERIFIER.md': 'Updated preview' } };
    const url = 'https://github.com/example/rack/pull/3';
    const reply = { v: 1, ok: true, message: 'Ready' };
    const bridge = vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(Response.json({ ...reply, card }))
        .mockResolvedValueOnce(Response.json({ ...reply, card: refreshed }))
        .mockResolvedValueOnce(Response.json({ ...reply, url, repository: card.repository }));
    vi.stubGlobal('fetch', bridge);
    unlock_local_access();
    const view = mount(VerifierCard);
    view.get('details').element.open = true;
    await vi.waitFor(() => expect(view.text()).toContain('First preview'));
    const [publish, refresh] = view.findAll('button');
    await publish.trigger('click');
    expect(publish.text()).toContain('?');
    expect(bridge).toHaveBeenCalledTimes(1);
    await refresh.trigger('click');
    await flushPromises();
    expect(view.text()).toContain('Updated preview');
    expect(publish.text()).toBe('PUBLISH');
    await publish.trigger('click');
    expect(bridge).toHaveBeenCalledTimes(2);
    await publish.trigger('click');
    await flushPromises();
    expect(JSON.parse(String(bridge.mock.calls[2][1]?.body))).toEqual({ digest: refreshed.digest });
    expect(view.get('a[href*="/pull/"]').attributes('href')).toBe(url);
});
