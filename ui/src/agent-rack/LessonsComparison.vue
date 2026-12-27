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
const rows = computed(() => report.value && comparison_rows(report.value));
/** The one that is shown, or that was asked for and did not come. */
const shown = computed(() => report.value?.repository ?? props.comparison?.repository);
const later = computed(() => report.value && later_text(report.value));
const NO_REPORT = {
    loading: 'comparing…',
    missing: 'This bridge cannot compare lessons yet. Update it to read the comparison here.',
    failed: 'Could not read the comparison: ',
    ready: 'There is no lesson yet, so there is nothing to compare.',
};
</script>

<template>
    <!-- Its look is LESSONS' own: owned by `findings-page/lessons.css`. -->
    <div class="compared lessons__fold">
        <button
            type="button"
            class="compared__head"
            :aria-expanded="comparison !== null"
            :disabled="disabled"
            @click="emit('act', { do: comparison ? 'uncompare' : 'compare' })"
        >
            DO LESSONS HELP?
        </button>
        <template v-if="comparison">
            <div v-if="comparison.repositories.length > 1" class="lessons__acts" role="group" aria-label="Which repository">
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
            <p v-if="!report" class="lessons__note" :class="{ 'lessons__note--bad': comparison.status === 'failed' }" role="status">
                {{ NO_REPORT[comparison.status] }}{{ comparison.error }}
                <button
                    v-if="comparison.status === 'failed'"
                    type="button"
                    class="rack-panel-action"
                    data-act="compare_again"
                    :disabled="disabled"
                    @click="emit('act', { do: 'compare', repository: comparison.repository })"
                >
                    READ AGAIN
                </button>
            </p>
            <template v-else>
                <p class="compared__words lessons__text" role="status">{{ report.words }}</p>
                <table v-if="rows" class="compared__table">
                    <thead>
                        <tr>
                            <td></td>
                            <th scope="col">With lessons</th>
                            <th scope="col">Without</th>
                        </tr>
                    </thead>
                    <tbody v-for="(group, name) in rows" :key="name">
                        <tr v-if="name === 'beside'">
                            <th scope="rowgroup" colspan="3"><div class="lessons__sub">BESIDE IT, WITH NO CLAIM</div></th>
                        </tr>
                        <tr v-for="row in group" :key="row.label" :title="row.title">
                            <th scope="row">{{ row.label }}</th>
                            <td v-for="(cell, arm) in row.cells" :key="arm">
                                {{ cell.figure }}
                                <div v-if="cell.note" class="lessons__note">{{ cell.note }}</div>
                            </td>
                        </tr>
                    </tbody>
                </table>
                <p v-if="later" class="lessons__note">{{ later }}</p>
                <p class="lessons__note">
                    {{ report.repository
                    }}<template v-if="report.since">
                        · steps started since {{ new Date(report.since * 1000).toLocaleDateString() }}</template
                    >
                </p>
            </template>
        </template>
    </div>
</template>

<style scoped>
/* A button, and not a summary: opening it is a read that stores (above). It looks like the parts beside it. */
.compared__head {
    width: 100%;
    padding: 11px 0;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.02em;
    text-align: left;
    cursor: pointer;
}
/* The marker of the parts beside it. */
.compared__head::before {
    content: '';
    display: inline-block;
    width: 8px;
    height: 8px;
    margin-right: 5px;
    background: currentColor;
    clip-path: polygon(0 0, 88% 50%, 0 100%);
}
.compared__head[aria-expanded='true']::before {
    clip-path: polygon(0 0, 100% 0, 50% 88%);
}
@media (max-width: 599.98px) {
    .compared__head {
        padding: 13px 0;
    }
}
/* A repository's name, as it is written. */
.compared .compared__repository {
    letter-spacing: normal;
    overflow-wrap: anywhere;
}
.compared .compared__repository[aria-pressed='true'] {
    background: var(--rack-raised);
}
.compared__words {
    margin: 6px 0;
}
.compared__table {
    border-collapse: collapse;
    font-variant-numeric: tabular-nums;
}
.compared__table th,
.compared__table td {
    padding: 3px 14px 3px 0;
    text-align: left;
    vertical-align: top;
}
.compared__table th {
    font-weight: normal;
    color: var(--rack-muted);
}
</style>
