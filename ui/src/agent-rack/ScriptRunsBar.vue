<script setup lang="ts">
/**
 * RECENT RUNS, under the rack's session list: the newest `tldrack run` scripts, one line each. Drawn only while the
 * bridge serves the ring, which is only while the operator has the runner on. When it reads and why it is this
 * small: owned by `script-runs-client.ts` — see the note there.
 */
import { computed } from 'vue';

// Types only: owned by `script-runs-client.ts` — see OFF THE FIRST PAINT there.
import type { ScriptRunsView } from './script-runs-client.ts';

const props = defineProps<{ runs: ScriptRunsView }>();

/** A byte count as the readout draws it: `812 B`, `4.1 KB`, `2.3 MB`. */
function run_bytes(bytes: number | null): string {
    if (bytes === null) return '';
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

const rows = computed(() =>
    props.runs.runs.map((run) => {
        const started = new Date(run.started_at * 1000);
        return {
            ...run,
            at: started.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
            took: run.seconds === null ? '' : `${run.seconds.toFixed(1)}s`,
            bytes: run_bytes(run.result_bytes),
            title: `${run.id} · ${run.session} · ${run.outcome} · started ${started.toLocaleString()} · limit ${run.timeout_s}s`,
        };
    }),
);
</script>

<template>
    <section class="script-runs" aria-label="Recent script runs">
        <div class="script-runs__head">
            <span>RECENT RUNS<template v-if="runs.running"> · {{ runs.running }} running</template></span>
        </div>
        <p v-if="!rows.length" class="script-runs__note">No script has run since the bridge started.</p>
        <ul v-else class="script-runs__list">
            <li v-for="run in rows" :key="run.id" class="script-runs__row" :title="run.title">
                <span class="script-runs__session">{{ run.session }}</span>
                <span class="script-runs__outcome" :data-outcome="run.outcome">{{ run.outcome }}</span>
                <span class="script-runs__meta">{{ run.took }}<template v-if="run.bytes"> · {{ run.bytes }}</template> · {{ run.at }}</span>
            </li>
        </ul>
    </section>
</template>

<style scoped>
.script-runs {
    flex: 0 0 auto;
    display: flex;
    flex-direction: column;
    gap: 4px;
    border-top: 1px solid var(--rack-raised);
    padding-top: 8px;
}
/* `.script-runs__head`'s look: owned by AgentRackComponent.vue — see the DEVICES head there. It opens nothing, so no
   pointer; the child combinator outranks that shared rule whichever stylesheet loads last. */
.script-runs > .script-runs__head { cursor: default; }
.script-runs__note { margin: 0; padding: 0 6px; font-size: 11.5px; opacity: 0.6; }
.script-runs__list { list-style: none; margin: 0; padding: 0 6px; display: flex; flex-direction: column; gap: 2px; }
.script-runs__row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto auto;
    gap: 0 8px;
    font-size: 12px;
    font-variant-numeric: tabular-nums;
}
.script-runs__session { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.script-runs__outcome { color: var(--rack-muted); }
.script-runs__outcome[data-outcome='ok'] { color: var(--color-accent-green, #93ffd4); }
.script-runs__outcome[data-outcome='error'],
.script-runs__outcome[data-outcome='timeout'],
.script-runs__outcome[data-outcome='killed'],
.script-runs__outcome[data-outcome='lost'] { color: var(--fui-bad, #ff7b72); }
.script-runs__meta { opacity: 0.55; font-size: 11.5px; white-space: nowrap; }
</style>
