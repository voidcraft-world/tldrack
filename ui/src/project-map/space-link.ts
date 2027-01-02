import { shallowRef, type InjectionKey } from 'vue';
import type { MapDirectionReply, MapFeatureHistoryReply } from '@tldrack/schemas/map-direction.ts';
import type { SceneSelection } from './scene.ts';

// Only the full map supplies a column. Neighbouring panels publish their current read,
// never a second navigation stack. Nothing here goes into a link or browser history.
export function space_link() {
    return {
        grid: shallowRef<{
            page?: MapDirectionReply;
            switches: readonly string[] | null;
            refresh: () => void;
            open_branches?: ReadonlySet<string>;
            toggle_branch?: (id: string) => void;
            edit_features?: () => void;
            history?: MapFeatureHistoryReply;
            loaded: MapFeatureHistoryReply[];
        }>(),
        tree: shallowRef<string[]>(),
        stops: new Map<string | null, { project: string; version: number; known_at: number | null; dates: number[] }>(),
        scene: shallowRef<{
            selection?: SceneSelection;
            sources: string[];
            pick: (selection: SceneSelection, from_grid?: boolean) => void;
            focus_tree: () => void;
        }>(),
    };
}

export const SPACE_LINK: InjectionKey<ReturnType<typeof space_link>> = Symbol('map-space');
