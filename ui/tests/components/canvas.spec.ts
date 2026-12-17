import { mount, flushPromises } from '@vue/test-utils';
import { beforeEach, expect, test, vi } from 'vitest';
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
