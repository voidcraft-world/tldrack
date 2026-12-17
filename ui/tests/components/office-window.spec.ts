import { mount } from '@vue/test-utils';
import { nextTick } from 'vue';
import { afterEach, expect, test, vi } from 'vitest';
import AgentOfficeWindow from '../../src/agent-office/AgentOfficeWindow.vue';
import AgentOfficeView from '../../src/agent-office/AgentOfficeView.vue';
import { OFFICE_HEARTBEAT_MS, OFFICE_STALE_MS, office_rack } from '../../src/engine/terminal/agent-office-link.ts';

vi.mock('three', async (original) => ({
    ...(await original<typeof import('three')>()),
    WebGLRenderer: class {
        constructor() {
            throw new Error('No graphics device');
        }
    },
}));

afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    document.title = '';
});

test('a disconnected office distinguishes bridge loss from stale channel data and closes its heartbeat', async () => {
    vi.useFakeTimers();
    const postMessage = vi.fn();
    const close = vi.fn();
    const channel = { postMessage, close, onmessage: vi.fn() };
    vi.stubGlobal(
        'BroadcastChannel',
        vi.fn(function () {
            return channel;
        })
    );
    const page = mount(AgentOfficeWindow);
    await nextTick();
    expect(page.get('[role=status]').text()).toContain('WebGL could not start');
    expect(postMessage).toHaveBeenCalledWith({ type: 'office:hello' });
    expect(document.title).toContain('waiting for the rack');
    const rack = office_rack({ sessions: [], focused: null, reachable: false });
    channel.onmessage({ data: { type: 'office:rack', rack } });
    await nextTick();
    expect(page.get('.office__stale').text()).toBe('BRIDGE');
    await vi.advanceTimersByTimeAsync(OFFICE_STALE_MS + 1000);
    expect(page.get('.office__stale').text()).toBe('STALE');
    channel.onmessage({ data: { type: 'office:rack', rack: { ...rack, reachable: true } } });
    await nextTick();
    expect(page.find('.office__stale').exists()).toBe(false);
    const office = page.getComponent(AgentOfficeView);
    office.vm.$emit('select', 'alpha');
    expect(postMessage).toHaveBeenLastCalledWith({ type: 'office:select', session: 'alpha' });
    page.unmount();
    expect(close).toHaveBeenCalledOnce();
    postMessage.mockClear();
    await vi.advanceTimersByTimeAsync(OFFICE_HEARTBEAT_MS * 2);
    expect(postMessage).not.toHaveBeenCalled();
});
