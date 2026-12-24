<script setup lang="ts">
/**
 * DO LESSONS HELP?, inside LESSONS: the steps that were given a lesson beside those that went without. Folded, it asks
 * nothing; each opening is one read, never polled, because that read stores. When it is asked and which late answer is
 * dropped: owned by `lessons-client.ts` — see the note there.
 *
 * THE SENTENCE IS THE BRIDGE'S, and so is every figure: which steps count and what may be said of them is
 * `bridge/tldrack/lessons/compare.py`. Nothing is worked out here, so no share and no difference is drawn before the
 * bridge says one. A figure it has none for is `—` with the reason, never 0.
 */
import './rack-panel-action.css';
import { computed } from 'vue';

// Types only: owned by `shared-memory-client.ts` — see OFF THE FIRST PAINT there.
import type { LessonsCommand, LessonsComparison } from './lessons-client.ts';
import { comparison_rows, later_text } from './lessons-view.ts';

const props = defineProps<{ comparison: LessonsComparison | null; disabled?: boolean }>();
const emit = defineEmits<{ act: [command: LessonsCommand] }>();

const report = computed(() => props.comparison?.report ?? null);
const groups = computed(() => {
    const rows = report.value && comparison_rows(report.value);
    return (
        rows && [
            { name: null, rows: rows.ends },
            { name: 'Beside it, with no claim', rows: rows.beside },
        ]
    );
});
/** The one that is shown, or that was asked for and did not come. */
const shown = computed(() => report.value?.repository ?? props.comparison?.repository);
const since = computed(() => (report.value?.since ? new Date(report.value.since * 1000).toLocaleDateString() : null));
</script>

<template>
    <section class="compared" aria-label="Do lessons help?">
        <button
            type="button"
            class="compared__head rack-panel-action"
            :aria-expanded="comparison !== null"
            :disabled="disabled"
            :title="comparison ? 'Hide the comparison' : 'Compare the steps that were given lessons with those that went without'"
            @click="emit('act', { do: comparison ? 'uncompare' : 'compare' })"
        >
            DO LESSONS HELP? <span aria-hidden="true">{{ comparison ? '▾' : '▸' }}</span>
        </button>
        <template v-if="comparison">
            <div v-if="comparison.repositories.length > 1" class="compared__choice" role="group" aria-label="Which repository">
                <button
                    v-for="repository in comparison.repositories"
                    :key="repository"
                    type="button"
                    class="compared__repository rack-panel-action"
                    :aria-pressed="shown === repository"
                    :disabled="disabled"
                    @click="emit('act', { do: 'compare', repository })"
                >
                    {{ repository }}
                </button>
            </div>
            <p v-if="comparison.status === 'loading'" class="compared__note" role="status">comparing…</p>
            <p v-else-if="comparison.status === 'missing'" class="compared__note" role="status">
                This bridge cannot compare lessons yet. Update it to read the comparison here.
            </p>
            <p v-else-if="comparison.status === 'failed'" class="compared__note compared__note--bad" role="status">
                Could not read the comparison: {{ comparison.error }}
                <button
                    type="button"
                    class="rack-panel-action"
                    data-act="compare_again"
                    :disabled="disabled"
                    @click="emit('act', { do: 'compare', repository: comparison.repository })"
                >
                    READ AGAIN
                </button>
            </p>
            <p v-else-if="!report" class="compared__words" role="status">There is no lesson yet, so there is nothing to compare.</p>
            <template v-if="report">
                <p class="compared__words" role="status">{{ report.words }}</p>
                <table v-if="groups" class="compared__table">
                    <thead>
                        <tr>
                            <td></td>
                            <th scope="col">With lessons</th>
                            <th scope="col">Without</th>
                        </tr>
                    </thead>
                    <tbody v-for="group in groups" :key="group.name ?? ''">
                        <tr v-if="group.name">
                            <th scope="rowgroup" colspan="3" class="compared__group">{{ group.name }}</th>
                        </tr>
                        <tr v-for="row in group.rows" :key="row.label" :title="row.title">
                            <th scope="row">{{ row.label }}</th>
                            <td v-for="(cell, arm) in row.cells" :key="arm">
                                <span :class="{ compared__missing: cell.missing }">{{ cell.figure }}</span>
                                <span v-if="cell.note" class="compared__detail">{{ cell.note }}</span>
                            </td>
                        </tr>
                    </tbody>
                </table>
                <p v-if="later_text(report)" class="compared__note">{{ later_text(report) }}</p>
                <p class="compared__note">
                    {{ report.repository }}<template v-if="since"> · steps started since {{ since }}</template>
                </p>
            </template>
        </template>
    </section>
</template>

<style scoped>
.compared {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 0 6px;
}
.compared__head,
.compared__repository {
    min-height: 24px;
}
.compared__head {
    align-self: flex-start;
}
.compared__head[aria-expanded='true'],
.compared__repository[aria-pressed='true'] {
    color: var(--rack-text);
    background: var(--rack-raised);
}
.compared button:disabled {
    cursor: not-allowed;
    opacity: 0.45;
}
.compared__choice {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
}
.compared__repository {
    letter-spacing: normal;
    overflow-wrap: anywhere;
}
.compared__words {
    margin: 0;
    overflow-wrap: anywhere;
}
.compared__note {
    margin: 0;
    font-size: 11.5px;
    color: var(--rack-muted);
    overflow-wrap: anywhere;
}
.compared__note--bad {
    color: var(--fui-bad, #ff7b72);
}
.compared__table {
    border-collapse: collapse;
    font-variant-numeric: tabular-nums;
}
.compared__table th,
.compared__table td {
    padding: 2px 8px 2px 0;
    text-align: left;
    vertical-align: top;
}
.compared__table th {
    font-size: 11.5px;
    font-weight: normal;
    color: var(--rack-muted);
}
.compared__table .compared__group {
    padding-top: 8px;
    font-size: 10.5px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
}
.compared__missing,
.compared__detail {
    color: var(--rack-muted);
}
.compared__detail {
    display: block;
    font-size: 11px;
}
@media (pointer: coarse) {
    .compared__head,
    .compared__repository {
        min-height: 40px;
    }
}
</style>
