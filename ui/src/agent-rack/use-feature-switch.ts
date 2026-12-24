/**
 * One bridge switch as a component holds it, for as long as the component is mounted. What the switch says and how often
 * it is reread: owned by `feature-switch.ts` — see the note there. Resting while hidden, and reading at once when the
 * operator comes back: owned by `page-return.ts` — see the note there.
 */
import { onBeforeUnmount, onMounted, ref, type Ref } from 'vue';

import { create_feature_switch } from './feature-switch.ts';
import { watch_page_return } from './page-return.ts';
import type { BaseUrl } from './worktree-client.ts';

/** `bridge/tldrack/features.py` `PLAYBOOKS`. */
export const PLAYBOOKS_FEATURE = 'playbooks';

export interface MountedSwitch {
    /** Null until the bridge has answered once; a later failed read keeps the last answer. */
    on: Ref<boolean | null>;
    /** The first read came back, with or without an answer: until then a page claims nothing. */
    asked: Ref<boolean>;
}

export function use_feature_switch(base_url: BaseUrl, key: string): MountedSwitch {
    const on = ref<boolean | null>(null);
    const asked = ref(false);
    const feature = create_feature_switch({
        base_url,
        key,
        wanted: () => !document.hidden,
        on_change: () => {
            on.value = feature.state();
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
    return { on, asked };
}
