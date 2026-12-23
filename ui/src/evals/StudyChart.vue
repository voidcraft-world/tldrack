<script setup lang="ts">
import { computed, ref } from 'vue';
import type { StudyBlock, StudyResults } from '@tldrack/schemas/study-results.ts';
import { series_color } from './evals-model.ts';
import { bar_chart, legend_columns, standings, study_charts } from './study-model.ts';
import StudyPlot from './StudyPlot.vue';
import VoterRows from './VoterRows.vue';

const props = defineProps<{ block: StudyBlock; study: StudyResults }>();
const bars = computed(() =>
    props.block.block === 'resources' || props.block.block === 'questions' ? bar_chart(props.study, props.block) : null
);
const chart = computed(() => (props.block.block !== 'resources' && props.block.block !== 'questions' ? study_charts(props.block) : null));
const picked = ref('');
const expanded = ref(false);
const focus = computed(() => picked.value || chart.value?.rows[0]?.name || '');
const entries = computed(() =>
    (chart.value?.rows ?? []).map(({ name, color }) => ({
        voter: { name, label: name },
        color,
        focus: name === focus.value,
    }))
);
const columns = computed(() => (chart.value ? legend_columns(chart.value.heads, chart.value.rows) : []));
const shown = computed(() => (entries.value.length > 10 && !expanded.value ? entries.value.slice(0, 3) : entries.value));
</script>

<template>
    <div v-if="bars" class="ev-bars ev-num">
        <div v-for="row in bars.rows" :key="row.name + ':' + row.detail" class="ev-bars__row">
            <div>
                <b>{{ row.name }}</b>
                <div v-if="row.detail">{{ row.detail }}</div>
            </div>
            <div v-for="(bar, i) in row.bars" :key="i">
                <div class="ev-label">{{ bars.heads[i] }}</div>
                <b>{{ bar.label }}</b>
                <div v-if="bar.value != null" class="ev-track">
                    <div :style="{ width: (100 * bar.value) / bars.tops[i] + '%', background: series_color(i + 1) }"></div>
                </div>
                <div class="ev-sub">{{ bar.detail }}</div>
            </div>
        </div>
    </div>
    <template v-else-if="chart">
        <div v-if="chart.plots[0].limit === 'x'" class="ev-standings">
            <span>{{ entries.length }} systems</span>
            <span v-for="(s, key) in standings" :key="key"><i class="ev-swatch" :style="{ background: s.color }"></i> {{ s.label }}</span>
        </div>
        <div class="ev-study-plots">
            <StudyPlot v-for="plot in chart.plots" :key="plot.title" :plot="plot" :focus="focus" />
        </div>
        <div class="ev-scroll">
            <table class="ev-table ev-legend">
                <thead>
                    <tr>
                        <th scope="col">System</th>
                        <th v-for="col in columns" :key="col.head" scope="col" class="ev-r">{{ col.head }}</th>
                    </tr>
                </thead>
                <VoterRows :entries="shown" :columns="columns" @focus="picked = $event" />
            </table>
        </div>
        <button v-if="entries.length > 10" class="ev-copy" type="button" :aria-expanded="expanded" @click="expanded = !expanded">
            {{ expanded ? 'Show fewer' : `Show all ${entries.length} systems` }}
        </button>
        <p v-if="block.block !== 'gap'" class="ev-note">
            <span v-if="chart.plots[0].limit === 'x'"
                >A red point left of the limit line means the system missed more NEEDS YOU turns than served Laya.</span
            >
            Exact 95% intervals below each rate. The ring marks the selected system. Ties overlap. A missing rate has no point.
        </p>
    </template>
</template>
