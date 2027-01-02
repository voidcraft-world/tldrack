import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, expect, test, vi } from 'vitest';
import { ref } from 'vue';
import { map_direction_reply_schema, map_feature_history_reply_schema } from '@tldrack/schemas/map-direction.ts';
import fixture from '../../../schemas/tests/fixtures/map-direction.json';
import DirectionGrid from '../../src/project-map/DirectionGrid.vue';
import { branch_memory } from '../../src/project-map/feature-tree.ts';
import { scene_read } from '../../src/project-map/scene-read.ts';
import { SPACE_LINK, space_link } from '../../src/project-map/space-link.ts';
import { FEATURE_SWITCH_POLL_MS } from '../../src/agent-rack/feature-switch.ts';

const page = map_direction_reply_schema.parse(fixture.exchange[1].reply);
const project = page.project.id;
const cell = { id: page.features[0].id, days: page.days, column: 'both' as const };

afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    vi.useRealTimers();
});

function reading(direction = page, history: (id: string, after?: string) => object = () => fixture.exchange[4].reply) {
    const link = space_link();
    const requests: { op: string; cutoff?: number }[] = [];
    let rev = page.rev;
    let enabled = true;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
        if (String(url).endsWith('/features')) return Response.json({ features: [{ key: 'project_map', on: enabled }] });
        if (!init?.body) return Response.json({ secret: 'a'.repeat(32) });
        const body = JSON.parse(String(init.body));
        requests.push(body);
        return Response.json({ ...(body.op === 'project_direction' ? direction : history(body.feature, body.after)), rev });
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

test('the scene and tree use the same saved branches after a refresh', async () => {
    const direction = map_direction_reply_schema.parse(fixture.exchange[9].reply);
    const { link } = reading(direction);
    const grid = mount(DirectionGrid, { props: { project }, global: { provide: { [SPACE_LINK as symbol]: link } } });
    await flushPromises();
    const boat = direction.features[0].id;
    const memory = branch_memory(project);
    const root = () => grid.get('[role=treeitem]');
    link.grid.value!.toggle_branch!(boat);
    await flushPromises();
    expect(root().attributes('aria-expanded')).toBe('true');
    expect(memory.read().has(boat)).toBe(true);
    link.grid.value!.refresh();
    await flushPromises();
    expect(link.grid.value!.open_branches!.has(boat)).toBe(true);
    await root().trigger('keydown', { key: 'ArrowLeft' });
    expect(link.grid.value!.open_branches!.has(boat)).toBe(false);
    expect(memory.read().has(boat)).toBe(false);
    grid.unmount();
    expect(link.grid.value).toBeUndefined();
});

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

test('a closed branch reports shared entries once, apart from its own evidence and exclusions', async () => {
    const direction = map_direction_reply_schema.parse(fixture.exchange[9].reply);
    const { requests } = reading(direction);
    const [boat, , sail, flag] = direction.features;
    const grid = mount(DirectionGrid, { props: { project, cell: { ...cell, id: boat.id } } });
    await flushPromises();
    const root = grid.get('[role=treeitem]');
    expect(root.attributes('aria-expanded')).toBe('false');
    expect(root.text()).toContain('Branch · 6 ?');
    expect(grid.get('.legend').text()).toContain('? Partial or unknown');
    expect(grid.get('.legend').text()).not.toContain('* Excluded work');
    expect(grid.get('.branch').text()).toContain('5 excluded');
    expect(grid.findAll('.evidence-entry')).toHaveLength(0);
    await grid.get('.branch button').trigger('click');
    expect(grid.findAll('.evidence-entry')).toHaveLength(6);
    await grid.setProps({ cell: { ...cell, id: boat.id, column: 'prior' } });
    await grid.get('.branch button').trigger('click');
    expect(grid.findAll('.evidence-entry')).toHaveLength(2);
    await grid.setProps({ reveal: flag.id });
    expect(grid.findAll('[aria-expanded=true][role=treeitem]')).toHaveLength(2);
    await grid.setProps({ cell: { ...cell, id: sail.id } });
    expect(grid.get('[aria-selected=true]').text()).toContain('Sail');
    expect(requests).toHaveLength(1);
});

test('the tree has one tab stop, and closing a parent clears the hidden selection', async () => {
    const direction = map_direction_reply_schema.parse(fixture.exchange[9].reply);
    reading(direction);
    const grid = mount(DirectionGrid, { attachTo: document.body, props: { project } });
    await flushPromises();
    const row = () => grid.get('[role=treeitem][tabindex="0"]');
    const move = async (key: string, name: string) => {
        await row().trigger('keydown', { key });
        await flushPromises();
        expect(grid.findAll('[role=treeitem][tabindex="0"]')).toHaveLength(1);
        expect(document.activeElement).toBe(row().element);
        expect(row().text()).toContain(name);
    };
    await move('Home', 'Boat');
    await move('ArrowRight', 'Boat');
    await move('ArrowRight', 'Hull');
    await move('ArrowDown', 'Sail');
    await move('ArrowUp', 'Hull');
    await move('End', 'Unassigned');
    await grid.setProps({ cell });
    await move('ArrowLeft', 'Boat');
    await move('ArrowLeft', 'Boat');
    expect(grid.emitted('cell')).toHaveLength(1);
    expect(row().attributes('aria-expanded')).toBe('false');
    grid.unmount();
});

test('a switched-off source stays in gaps but adds no mark to a complete tree', async () => {
    const direction = map_direction_reply_schema.parse(fixture.exchange[0].reply);
    direction.coverage = page.coverage;
    reading(direction);
    const grid = mount(DirectionGrid, { props: { project } });
    await flushPromises();
    expect(grid.get('.feature-tree').text()).not.toMatch(/[?*]/);
    expect(grid.get('.legend').text()).not.toMatch(/[?*]/);
    expect(grid.text()).toMatch(/Source gaps.*off/);
});

test('branch history combines pages by entry id, including shared exclusions and earlier work', async () => {
    const direction = map_direction_reply_schema.parse(fixture.exchange[9].reply);
    const [boat, hull, sail] = direction.features;
    const first = map_feature_history_reply_schema.parse(fixture.exchange[4].reply);
    const older = map_feature_history_reply_schema.parse(fixture.exchange[5].reply);
    const shared = first.entries[0];
    shared.features.push({ feature: sail.id, by: 'path' });
    const { requests } = reading(direction, (feature, after) => {
        const { id, slot, name } = direction.features.find(f => f.id === feature)!;
        const entries = feature === hull.id ? (after ? older.entries : first.entries) : feature === sail.id ? [shared] : [];
        return {
            ...first, version: direction.version, feature: { id, slot, name }, entries,
            questions: (after ? older : first).questions.filter(q => entries.some(e => e.questions.some(item => item.ref === q.ref))),
            total: id === hull.id ? 6 : entries.length, counted: id === hull.id ? 5 : 0,
            next_after: id === hull.id && !after ? first.next_after : null,
        };
    });
    const grid = mount(DirectionGrid, { props: { project, cell: { ...cell, id: boat.id } } });
    await flushPromises();
    const press = async (name: string) => {
        const button = grid.findAll('button').find(b => b.text() === name);
        expect(button, name).toBeDefined();
        await button!.trigger('click');
        await flushPromises();
    };
    await press('Include descendants');
    await press('Include earlier and excluded work');
    expect(grid.findAll('.evidence-entry')).toHaveLength(3);
    expect(grid.text()).toContain('Excluded · unproven');
    await press('Load older entries');
    expect(grid.findAll('.evidence-entry')).toHaveLength(6);
    expect(grid.text()).not.toContain('Load older entries');
    expect(requests.filter(r => r.op === 'feature_history')).toHaveLength(direction.breadth.of + 1);
    await press('Back to cell');
    expect(grid.get('.branch button').text()).toBe('Show own entries');
    expect(grid.findAll('.evidence-entry')).toHaveLength(6);
});
