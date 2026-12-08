/**
 * The bridge's feature switches as one tab holds them: the list, why there is none, and the writes
 * that are out. FEATURES and PLUGINS each mount one (only the open tab is mounted, so there is one
 * reader at a time). The routes and the list: owned by `features-client.ts` — see the note there.
 *
 * A SWITCH MOVES WHEN THE BRIDGE SAYS IT DID. A write's answer is the whole list after the write,
 * and that answer is what is drawn; a refused write leaves the list as it was and says why.
 *
 * THE LAST ANSWER SENT IS THE ONE DRAWN (`generation`). A read that was out when a write went, or
 * when a newer read went, describes switches that have since moved, and is dropped.
 *
 * When it reads: owned by `page-bridge.ts` `use_reload` — see the note there.
 */
import { ref, type Ref } from 'vue';

import { fetch_features, set_features, type FeaturesView } from './features-client.ts';
import { use_reload, type PageBridge } from './page-bridge.ts';
import { read_problem, type SwitchProblem } from './switch-notes.ts';

export interface FeatureSwitches {
    /** The last list read or written, or null before the first. */
    view: Ref<FeaturesView | null>;
    loading: Ref<boolean>;
    problem: Ref<SwitchProblem | null>;
    /** Why the last write did not take, in the bridge's words. Cleared by the next write. */
    write_error: Ref<string | null>;
    /** The keys with a write out: their switches wait for the answer. */
    saving: Ref<ReadonlySet<string>>;
    bridge: PageBridge;
    /** Set switches by key. True when the bridge took them; the list is then its answer. */
    write: (changes: Readonly<Record<string, boolean>>) => Promise<boolean>;
    /** Read the list again now: for a tab that has its own reason to think it moved. */
    reload: () => void;
}

export function use_feature_switches(): FeatureSwitches {
    const view = ref<FeaturesView | null>(null);
    const loading = ref(false);
    const problem = ref<SwitchProblem | null>(null);
    const write_error = ref<string | null>(null);
    const saving = ref<ReadonlySet<string>>(new Set());
    let generation = 0;

    async function load(): Promise<void> {
        const mine = ++generation;
        loading.value = true;
        const result = bridge.note(await fetch_features());
        if (mine !== generation) return; // a newer read or a write is out: its answer is the one to draw
        loading.value = false;
        if (result.ok) view.value = result.data;
        problem.value = read_problem(result);
    }

    const bridge = use_reload(() => void load());

    async function write(changes: Readonly<Record<string, boolean>>): Promise<boolean> {
        const keys = Object.keys(changes);
        saving.value = new Set([...saving.value, ...keys]);
        write_error.value = null;
        generation += 1; // a read already out describes the switches before this write
        const result = bridge.note(await set_features(changes));
        saving.value = new Set([...saving.value].filter((key) => !keys.includes(key)));
        loading.value = false;
        if (result.ok) {
            view.value = result.data;
            return true;
        }
        write_error.value = result.kind === 'unreachable' ? null : result.error;
        return false;
    }

    return { view, loading, problem, write_error, saving, bridge, write, reload: () => void load() };
}
