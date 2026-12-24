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
    <!-- Its look is LESSONS' own: owned by `LessonsBar.vue` — see `:deep` there. -->
    <section class="compared lessons__detail" aria-label="Do lessons help?">
        <button
            type="button"
            class="compared__head lessons__press lessons__back rack-panel-action"
            :aria-expanded="comparison !== null"
            :disabled="disabled"
            title="Steps given lessons, beside those that went without"
            @click="emit('act', { do: comparison ? 'uncompare' : 'compare' })"
        >
            DO LESSONS HELP? <span aria-hidden="true">{{ comparison ? '▾' : '▸' }}</span>
        </button>
        <template v-if="comparison">
            <div v-if="comparison.repositories.length > 1" class="lessons__acts" role="group" aria-label="Which repository">
                <button
                    v-for="repository in comparison.repositories"
                    :key="repository"
                    type="button"
                    class="compared__repository lessons__press lessons__tab rack-panel-action"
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
                    class="lessons__press rack-panel-action"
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
    </section>
</template>

<style scoped>
/* A repository's name, as it is written: over `.lessons__press`, which comes later. */
.compared .compared__repository {
    letter-spacing: normal;
    text-transform: none;
    overflow-wrap: anywhere;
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
</style>
