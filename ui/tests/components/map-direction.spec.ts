import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { ref } from 'vue';
import { map_direction_reply_schema } from '@tldrack/schemas/map-direction.ts';
import fixture from '../../../schemas/tests/fixtures/map-direction.json';
import DirectionGrid from '../../src/project-map/DirectionGrid.vue';
import { scene_read } from '../../src/project-map/scene-read.ts';
import { SPACE_LINK, space_link } from '../../src/project-map/space-link.ts';
import { FEATURE_SWITCH_POLL_MS } from '../../src/agent-rack/feature-switch.ts';

const page = map_direction_reply_schema.parse(fixture.exchange[1].reply);
const project = page.project.id;
const cell = { id: page.features[0].id, days: page.days, column: 'both' as const };

afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
});

function reading() {
    const link = space_link();
    const requests: { op: string; cutoff?: number }[] = [];
    let rev = page.rev;
    let enabled = true;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
        if (String(url).endsWith('/features')) return Response.json({ features: [{ key: 'project_map', on: enabled }] });
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        const body = JSON.parse(String(init.body));
        requests.push(body);
        return Response.json({ ...(body.op === 'project_direction' ? page : fixture.exchange[4].reply), rev });
    });
    const failed = vi.fn();
    const restricted = ref(false);
    function split(expect_grid = true) {
        return mount({
            setup: () => scene_read(project, link.grid, () => expect_grid, () => null, () => restricted.value, failed),
            template: '<div>{{ plot?.places.length }}</div>',
        });
    }
    return { link, requests, split, restricted, failed, write: () => ++rev, revoke: () => (enabled = false) };
}

test('a split shares the checked grid across writes and refreshes stale history at the same cutoff', async () => {
    const { link, requests, split, write } = reading();
    const grid = mount(DirectionGrid, { props: { project, cell }, global: { provide: { [SPACE_LINK as symbol]: link } } });
    await flushPromises();
    const button = (name: string) => grid.findAll('button').find((b) => b.text() === name)!;
    write();
    const scene = split();
    await flushPromises();
    expect(scene.vm.page).toBe(link.grid.value?.page);
    expect(scene.text()).toBe(String(page.features.length));
    expect(requests.map((r) => r.op)).toEqual(['project_direction']);
    const rev = write();
    await button('Include earlier and excluded work').trigger('click');
    await flushPromises();
    expect(scene.vm.plot).toBeUndefined();
    expect(link.grid.value?.history).toBeUndefined();
    await button('Refresh direction and load history').trigger('click');
    await flushPromises();
    expect(requests.slice(1).map((r) => [r.op, r.cutoff])).toEqual([
        ['feature_history', page.cutoff],
        ['project_direction', page.cutoff],
        ['feature_history', page.cutoff],
    ]);
    expect(link.grid.value?.history?.rev).toBe(rev);
    expect(scene.vm.page).toBe(link.grid.value?.page);
    expect(scene.text()).toBe(String(page.features.length));
});

test('a switch turned off between the grid read and importing the scene leaves the column empty', async () => {
    const { link, requests, split, failed, revoke } = reading();
    mount(DirectionGrid, { props: { project, cell }, global: { provide: { [SPACE_LINK as symbol]: link } } });
    await flushPromises();
    expect(link.grid.value?.page).toBeDefined();
    revoke();
    const scene = split();
    await flushPromises();
    expect(scene.vm.page).toBeUndefined();
    expect(failed).toHaveBeenCalledWith(expect.objectContaining({ code: 'off' }));
    expect(requests.map((r) => r.op)).toEqual(['project_direction']);
});

test('a restoring grid waits, a standalone view reads, and historical restrictions and revocation clear the plot', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] });
    const { split, requests, failed, restricted, revoke } = reading();
    const pending = split();
    await flushPromises();
    expect(requests).toHaveLength(0);
    pending.unmount();
    const scene = split(false);
    await flushPromises();
    expect(scene.vm.plot).toBeDefined();
    restricted.value = true;
    await flushPromises();
    expect(scene.vm.plot).toBeUndefined();
    restricted.value = false;
    await flushPromises();
    revoke();
    await vi.advanceTimersByTimeAsync(FEATURE_SWITCH_POLL_MS);
    await flushPromises();
    expect(failed).toHaveBeenCalledWith(expect.objectContaining({ code: 'off' }));
    expect(scene.vm.plot).toBeUndefined();
});
