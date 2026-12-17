import { flushPromises, mount } from '@vue/test-utils';
import { nextTick } from 'vue';
import { afterEach, expect, test, vi } from 'vitest';
import AgentRackDiagram from '../../src/agent-rack-diagram/AgentRackDiagram.vue';
import AgentSessionGraph from '../../src/agent-rack/AgentSessionGraph.vue';
import PlanPick from '../../src/agent-rack/PlanPick.vue';
import { PLANS_PAGE } from '../../src/config/pages.ts';
import { render_prose_fragment } from '../../src/markdown/markdown-doc-render.ts';

vi.mock('../../src/markdown/markdown-doc-render.ts', () => ({
    render_prose_fragment: vi.fn(async () => '<svg viewBox="0 0 200 100"></svg>'),
}));

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    history.replaceState(null, '', location.pathname);
});

test('the diagram fits the viewport, limits zoom, pans and reuses cached sections', async () => {
    const disconnect = vi.fn();
    vi.stubGlobal(
        'ResizeObserver',
        class {
            observe() {}
            disconnect = disconnect;
        }
    );
    const page = mount(AgentRackDiagram);
    const stage = page.get('.rack-diagram__stage');
    Object.defineProperties(stage.element, {
        clientWidth: { value: 400 },
        clientHeight: { value: 200 },
        setPointerCapture: { value: vi.fn() },
    });
    await flushPromises();
    const scale = page.get('.rack-diagram__scale');
    expect(scale.text()).toBe('188%');
    await page.get('button[aria-label="Zoom in"]').trigger('click');
    expect(scale.text()).toBe('235%');
    await page.get('button[aria-label="Zoom out"]').trigger('click');
    stage.element.dispatchEvent(new WheelEvent('wheel', { ctrlKey: true, deltaY: -5000 }));
    await nextTick();
    expect(scale.text()).toBe('600%');
    stage.element.dispatchEvent(new WheelEvent('wheel', { metaKey: true, deltaY: 5000 }));
    await nextTick();
    expect(scale.text()).toBe('15%');
    await page.get('button[title^="Fit"]').trigger('click');
    stage.element.dispatchEvent(new WheelEvent('wheel', { deltaX: 2, deltaY: 1 }));
    await nextTick();
    const transform = () => page.get('.rack-diagram__canvas').attributes('style');
    expect(transform()).toContain('translate(10px, 5px)');
    stage.element.dispatchEvent(new PointerEvent('pointerdown', { button: 0, pointerId: 4, clientX: 5, clientY: 10 }));
    await nextTick();
    stage.element.dispatchEvent(new PointerEvent('pointermove', { pointerId: 4, clientX: 12, clientY: 9 }));
    await nextTick();
    stage.element.dispatchEvent(new PointerEvent('pointerup', { pointerId: 4 }));
    await nextTick();
    stage.element.dispatchEvent(new PointerEvent('pointermove', { pointerId: 4, clientX: 32, clientY: 25 }));
    await nextTick();
    expect(transform()).toContain('translate(17px, 4px)');
    const tabs = page.findAll('nav button');
    await tabs[1].trigger('click');
    await flushPromises();
    expect(location.hash.length).toBeGreaterThan(1);
    expect(tabs[1].attributes('aria-pressed')).toBe('true');
    history.replaceState(null, '', '#unknown');
    window.dispatchEvent(new Event('hashchange'));
    await flushPromises();
    expect(tabs[0].attributes('aria-pressed')).toBe('true');
    expect(render_prose_fragment).toHaveBeenCalledTimes(2);
    history.replaceState(null, '', '#lead');
    window.dispatchEvent(new Event('hashchange'));
    await flushPromises();
    expect(page.get('nav button[aria-pressed=true]').text()).toBe('COORDINATOR');
    page.unmount();
    expect(disconnect).toHaveBeenCalledOnce();
});

test('the session graph marks merged work and rejects clicks on closed or frozen sessions', async () => {
    const session = {
        session: 'topic',
        live: true,
        state: 'busy' as const,
        island: { path: 'work/topic', title: 'Merged topic', pr_state: 'merged' as const, label: 'topic' },
    };
    const page = mount(AgentSessionGraph, {
        props: { sessions: [session], focused: 'topic', disabled: false },
        global: {
            stubs: {
                Handle: true,
                VueFlow: { props: ['nodes'], template: '<div><slot v-for="node in nodes" name="node-session" v-bind="node" /></div>' },
            },
        },
    });
    const button = page.get('.session-graph__node');
    expect(button.classes()).toContain('session-graph__node--focused');
    expect(button.get('[role=img]').attributes('aria-label')).toBe('Merged topic');
    expect(button.get('svg').attributes('aria-hidden')).toBe('true');
    expect(button.text()).toContain('✓');
    await button.trigger('click');
    await page.setProps({ disabled: true });
    await button.trigger('click');
    await page.setProps({ disabled: false, sessions: [{ ...session, live: false }] });
    expect(button.text()).toContain('session gone');
    await button.trigger('click');
    expect(page.emitted('select')).toEqual([['topic']]);
    await page.setProps({ sessions: [] });
    expect(page.text()).toContain('No sessions');
});

test('picking a plan opens the named window for reuse', async () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    await mount(PlanPick).get('button').trigger('click');
    expect(open).toHaveBeenCalledWith(new URL(PLANS_PAGE, location.href).href, 'tldrack-plans');
});
