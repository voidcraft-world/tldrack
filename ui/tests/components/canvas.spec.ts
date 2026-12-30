import { mount, flushPromises } from '@vue/test-utils';
import { beforeEach, expect, test, vi } from 'vitest';
import AgentCanvasPane from '../../src/agent-rack/AgentCanvasPane.vue';
import AgentArtifactShelf from '../../src/agent-rack/AgentArtifactShelf.vue';
import CanvasDetailsRow from '../../src/agent-rack/CanvasDetailsRow.vue';
import { OPENED_ARTIFACTS_KEY } from '../../src/agent-rack/canvas-artifacts.ts';

beforeEach(() => {
    localStorage.clear();
    HTMLDialogElement.prototype.showModal = vi.fn();
    HTMLDialogElement.prototype.close = vi.fn();
});

test('the canvas split persists keyboard adjustments, resets and disappears with either side', async () => {
    const view = mount(CanvasDetailsRow, { props: { map_visible: true, artifacts_visible: true } });
    const grip = view.get('[role=separator]');
    const value = () => Number(grip.attributes('aria-valuenow'));
    const start = value();
    await grip.trigger('keydown.left');
    expect(value()).toBe(start - 5);
    expect(Number(localStorage.getItem('tldrack:canvas-map-share'))).toBe(value());
    await grip.trigger('keydown.right');
    expect(value()).toBe(start);
    await grip.trigger('keydown.left');
    await grip.trigger('keydown.home');
    expect(value()).toBe(start);
    await view.setProps({ map_visible: false });
    expect(view.find('[role=separator]').exists()).toBe(false);
});

test('a new-tab open is told to the shelf, and comments still waiting show on the row', async () => {
    const posted: unknown[] = [];
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init: RequestInit) => {
        posted.push(JSON.parse(String(init.body)));
        return Response.json({});
    }));
    const [revision, seen] = ['b'.repeat(64), 'c'.repeat(64)];
    const file = {
        id: 'a'.repeat(24), revision, seen, name: 'demo.html', path: 'demo.html', bytes: 8,
        comments: { state: 'queued' as const, count: 2, at: 1 },
    };
    const view = mount(AgentArtifactShelf, { props: { shelf: { key: '1-2', artifacts: [file], error: null }, bridge_origin: location.origin } });
    expect(view.text()).toContain('2 comments waiting for the agent');
    const link = view.get('a');
    expect(link.attributes('href')).toContain(`base=${seen}`);
    link.element.addEventListener('click', (event) => event.preventDefault());
    await link.trigger('click');
    await flushPromises();
    expect(posted).toEqual([{ key: '1-2', id: file.id, revision, base: seen }]);
    expect(view.get('.artifact-shelf__preview').attributes('aria-description')).toBeUndefined();
    await view.get('.artifact-shelf__preview').trigger('click');
    await flushPromises();
    await view.get('dialog').trigger('cancel');
    await view.findAll('button').find((button) => button.text().startsWith('Close'))?.trigger('click');
    expect(view.find('iframe').exists()).toBe(false);
    vi.unstubAllGlobals();
});

test('a preview follows revisions in a sandbox and closes when the shelf changes session', async () => {
    const file = { id: 'a'.repeat(24), revision: 'b'.repeat(64), name: 'demo.html', path: 'demo.html', bytes: 8 };
    const shelf = { key: '1-2', artifacts: [file], error: null };
    const view = mount(AgentArtifactShelf, { props: { shelf, bridge_origin: location.origin } });
    const preview = view.get('.artifact-shelf__preview');
    expect(preview.attributes('aria-description')).toBe('Unopened');
    await preview.trigger('click');
    await flushPromises();
    const frame = view.get('iframe');
    expect(frame.attributes('sandbox')).toBe('allow-scripts allow-downloads');
    expect(frame.attributes('src')).toContain(file.revision);
    expect(preview.attributes('aria-description')).toBeUndefined();
    const revision = 'c'.repeat(64);
    await view.setProps({ shelf: { ...shelf, artifacts: [{ ...file, revision }] } });
    expect(frame.attributes('src')).toContain(revision);
    expect(localStorage.getItem(OPENED_ARTIFACTS_KEY)).toContain(revision);
    await view.setProps({ shelf: { ...shelf, key: '3-4', artifacts: [{ ...file, error: 'Missing' }] } });
    expect(view.find('iframe').exists()).toBe(false);
    expect(preview.attributes('disabled')).toBeDefined();
    expect(view.find('a').exists()).toBe(false);
});

test('a held 3D view keeps its place empty until it is let go, asked for or expanded', async () => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({})));
    const props = {
        src: null, rack: null, session: null, layout: 'column' as const, scene_held: true,
        grip: { now: 400, min: 280, max: 800 }, bridge_origin: 'http://127.0.0.1:7682',
    };
    const held = () => mount(AgentCanvasPane, { props, global: { stubs: { AgentOfficeView: { template: '<i class="scene" />' } } } });
    const shown = (pane: ReturnType<typeof held>) => [pane.find('[aria-label="3D office"]').exists(), pane.find('.scene').exists()];
    const press = (pane: ReturnType<typeof held>) => pane.findAll('button').find((button) => button.text() === '3D view')!.trigger('click');

    const let_go = held();
    expect(shown(let_go)).toEqual([true, false]);
    await let_go.setProps({ scene_held: false });
    expect(shown(let_go)).toEqual([true, true]);
    let_go.unmount();

    const expanded = held();
    await expanded.setProps({ expanded: true });
    expect(shown(expanded)).toEqual([true, true]);
    expanded.unmount();

    const asked = held();
    await press(asked);
    expect(shown(asked)).toEqual([false, false]);
    await press(asked);
    expect(shown(asked)).toEqual([true, true]);
    asked.unmount();
    vi.unstubAllGlobals();
});

test('a 3D view whose code does not load is tried once more, then says so', async () => {
    let tries = 0;
    vi.doMock('../../src/agent-office/AgentOfficeView.vue', () => {
        tries += 1;
        throw new Error('gone');
    });
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({})));
    const pane = mount(AgentCanvasPane, {
        props: { src: null, rack: null, session: null, layout: 'column', grip: { now: 400, min: 280, max: 800 }, bridge_origin: 'http://127.0.0.1:7682' },
        global: { config: { errorHandler: () => undefined, warnHandler: () => undefined } },
    });
    const place = pane.get('[aria-label="3D office"]');
    await vi.waitFor(() => expect(tries).toBe(1));
    expect(place.text()).toBe('');
    await vi.waitFor(() => expect(place.get('[role=status]').text()).toContain('3D VIEW DID NOT LOAD'), { timeout: 5000 });
    expect(tries).toBe(2);
    pane.unmount();
    vi.doUnmock('../../src/agent-office/AgentOfficeView.vue');
    vi.unstubAllGlobals();
});
