/**
 * Which of the page's switches are on, for as long as the page is mounted. One read answers for all of them:
 * owned by `agent-rack/feature-switches.ts` — see the note there.
 * Reading at once when the operator comes back: owned by `poll-while-mounted.ts` — see the note there.
 */
import { ref, type Ref } from 'vue';

import { create_feature_switches } from '../agent-rack/feature-switches.ts';
import type { BaseUrl } from '../agent-rack/worktree-client.ts';
import { poll_while_mounted } from './poll-while-mounted.ts';

export interface SectionSwitches {
    /** The keys that are on. Null until the bridge has answered once; a later failed read keeps the last answer. */
    on: Ref<readonly string[] | null>;
    /** The first read came back, with or without an answer: until then the page claims nothing. */
    asked: Ref<boolean>;
    /** Read them now: a section says that its own went off. */
    reread: () => void;
}

export function use_section_switches(base_url: BaseUrl, keys: readonly string[]): SectionSwitches {
    const on = ref<readonly string[] | null>(null);
    const asked = ref(false);
    const poller = create_feature_switches({
        base_url,
        keys,
        on_change: () => {
            on.value = poller.state();
            asked.value = true;
        },
        wanted: () => !document.hidden,
    });
    poll_while_mounted(poller);
    return { on, asked, reread: () => void poller.tick() };
}
