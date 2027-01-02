import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue';
import { MAP_DIRECTION_DAYS_DEFAULT, type MapDirectionReply } from '@tldrack/schemas/map-direction.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { is_local_access_blocked, is_local_access_open, on_local_access_change } from '../engine/terminal/local-network-gate.ts';
import { use_section_switches } from '../findings-page/section-switches.ts';
import { MapFailure } from './client.ts';
import type { space_link } from './space-link.ts';
import { load_direction, DIRECTION_SWITCHES } from './direction.ts';
import { plotted_history } from './space-layout.ts';

export function scene_read(
    project: string | null,
    grid: ReturnType<typeof space_link>['grid'],
    expect_grid: () => boolean,
    through: () => number | null,
    restricted: () => boolean,
    fail: (error: unknown) => void,
    open_branches?: (read: MapDirectionReply) => ReadonlySet<string> | undefined
) {
    const page = shallowRef<MapDirectionReply>();
    const message = ref('');
    const attempt = ref(0);
    const { on, asked, reread } = use_section_switches((path) => bridge_origin() + path, DIRECTION_SWITCHES);
    const stop = on_local_access_change((state) => {
        if (state !== 'open') {
            page.value = undefined;
            fail(new MapFailure('off'));
        }
    });
    onBeforeUnmount(stop);
    // Verify switches again after import. The grid owns the observation, including its cutoff and older pages.
    // A restored grid mounts after layout. Only a standalone scene makes its own read.
    const current = computed(() => grid.value?.page ?? (grid.value || expect_grid() ? null : undefined));
    watch(
        [on, asked, current, restricted, attempt],
        async (_, __, cleanup) => {
            page.value = undefined;
            message.value = '';
            if (!project || restricted() || document.hidden || !asked.value) return;
            if (!on.value) {
                message.value = 'Cannot verify access.';
                return;
            }
            if (!is_local_access_open() || !on.value.includes('project_map')) return fail(new MapFailure('off'));
            const shown = current.value;
            if (shown === null) {
                message.value = 'Waiting for direction. Refresh the grid if it is unavailable.';
                return;
            }
            if (shown) {
                if (shown.project.id !== project || JSON.stringify(grid.value?.switches) !== JSON.stringify(on.value)) {
                    message.value = 'Direction access changed.';
                    return;
                }
                page.value = shown;
                return;
            }
            const controller = new AbortController();
            const { signal } = controller;
            cleanup(() => controller.abort());
            try {
                const result = await load_direction(project, MAP_DIRECTION_DAYS_DEFAULT, signal);
                if (!signal.aborted && !document.hidden && is_local_access_open()) page.value = result;
            } catch (error) {
                if (signal.aborted) return;
                if (is_local_access_blocked(error) || (error instanceof MapFailure && !['fault', 'full'].includes(error.code)))
                    return fail(error);
                message.value = 'Could not load 3D evidence.';
            }
        },
        { immediate: true }
    );
    const plot = computed(() => {
        const read = page.value;
        const earlier = grid.value?.loaded;
        if (!read || restricted()) return undefined;
        return plotted_history(read, { through: through() ?? read.cutoff, history: earlier, open_branches: open_branches?.(read) });
    });
    function retry() {
        if (!on.value) reread();
        else if (grid.value) {
            reread();
            grid.value.refresh();
        } else attempt.value++;
    }
    return { page, plot, message, retry };
}
