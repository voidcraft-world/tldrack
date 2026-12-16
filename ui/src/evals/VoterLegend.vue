<script setup lang="ts">
import { computed } from 'vue';

import VoterRows from './VoterRows.vue';
import { rest_head, type ScoredVoter, type LegendColumn } from './evals-model.ts';

/**
 * A chart's legend, as a table: one row per voter with its colour key and the chart's own
 * numbers, so every value is readable without a hover. A row is a button: it picks the voter
 * every chart draws bold. The voters with no colour of their own (the ensembles, and any model
 * past the eighth) sit in a closed second table, so a run with fifteen voters still has a legend
 * the size of its chart.
 */
const props = defineProps<{
    scored: ScoredVoter[];
    columns: LegendColumn[];
}>();
defineEmits<{ focus: [name: string] }>();

const groups = computed(() => {
    const rest = props.scored.filter((entry) => entry.rest);
    return { main: props.scored.filter((entry) => !entry.rest), rest, rest_head: rest_head(rest) };
});
</script>

<template>
    <div class="ev-scroll">
        <table class="ev-table ev-legend">
            <thead>
                <tr>
                    <th scope="col">Voter</th>
                    <th v-for="column in columns" :key="column.head" scope="col" class="ev-r">{{ column.head }}</th>
                </tr>
            </thead>
            <VoterRows :entries="groups.main" :columns="columns" @focus="$emit('focus', $event)" />
        </table>
    </div>
    <details v-if="groups.rest.length > 0" class="ev-details">
        <summary>{{ groups.rest_head }}</summary>
        <div class="ev-details__body">
            <table class="ev-table ev-legend">
                <VoterRows :entries="groups.rest" :columns="columns" rest @focus="$emit('focus', $event)" />
            </table>
        </div>
    </details>
</template>
