/**
 * Bridge switches as a component holds them, for as long as the component is mounted. What the switch says and how often
 * it is reread: owned by `feature-switch.ts` — see the note there. Resting while hidden, and reading at once when the
 * operator comes back: owned by `page-return.ts` — see the note there.
 */
import { computed, onBeforeUnmount, onMounted, ref, type InjectionKey, type Ref } from 'vue';

import { create_feature_switches } from './feature-switches.ts';
import { watch_page_return } from './page-return.ts';
import type { BaseUrl } from './worktree-client.ts';

/** Keys in `bridge/tldrack/features.py`. */
export const PLAYBOOKS_FEATURE = 'playbooks';
export const PROJECT_MAP_FEATURE = 'project_map';

export interface MountedSwitch {
    /** Null until the bridge has answered once; a later failed read keeps the last answer. */
    on: Ref<boolean | null>;
    /** The first read came back, with or without an answer: until then a page claims nothing. */
    asked: Ref<boolean>;
}

export function use_feature_switch(base_url: BaseUrl, key: string): MountedSwitch {
    const { enabled, asked } = use_feature_switches(base_url, [key]);
    return { on: computed(() => enabled.value?.includes(key) ?? null), asked };
}

function use_feature_switches(base_url: BaseUrl, keys: readonly string[]) {
    const enabled = ref<string[] | null>(null);
    const asked = ref(false);
    const feature = create_feature_switches({
        base_url,
        keys,
        wanted: () => !document.hidden,
        on_change: () => {
            enabled.value = feature.state();
            asked.value = true;
        },
    });
    let stop_return = (): void => {};
    onMounted(() => {
        stop_return = watch_page_return((how) => {
            if (how === 'visible') void feature.tick();
        });
        feature.start();
    });
    onBeforeUnmount(() => {
        stop_return();
        feature.stop();
    });
    return { enabled, asked };
}

export const RACK_SWITCHES: InjectionKey<ReturnType<typeof use_rack_switches>> = Symbol('rack switches');

/** One features read shared by the list and either canvas layout. */
export function use_rack_switches(base_url: BaseUrl) {
    const { enabled } = use_feature_switches(base_url, [PLAYBOOKS_FEATURE, PROJECT_MAP_FEATURE]);
    return {
        playbooks_on: computed(() => enabled.value?.includes(PLAYBOOKS_FEATURE) === true),
        project_map_on: computed(() => enabled.value?.includes(PROJECT_MAP_FEATURE) === true),
    };
}
