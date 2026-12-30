<script setup lang="ts">
/** A step of a loop, one row per round, the newest first and open. Each has what the step came to: its result line and how long it
 *  took, and its file, caveats and sub-steps on opening it. What a round is: owned by `schemas/src/playbooks.ts`. */
import { computed } from 'vue';
import type { PlaybookRunLoop, PlaybookRunStep, PlaybookStep } from '@tldrack/schemas/playbooks';
import ArtifactCard from './ArtifactCard.vue';
import StepNotes from './StepNotes.vue';
import { going_for, step_rounds } from './board-model.ts';

const props = defineProps<{ step: PlaybookStep; loop: PlaybookRunLoop; progress: PlaybookRunStep; now: number }>();
const rounds = computed(() =>
    step_rounds(props.loop, props.progress).map((row) => ({
        ...row,
        took: going_for(row.stood, props.now),
        // This round's file has its card above.
        file: !row.now && props.step.kind === 'agent' && row.stood.delivery ? props.step.artifact : undefined,
    }))
);
</script>

<template>
    <h2>Rounds · {{ loop.round }} of {{ loop.rounds }}</h2>
    <component
        :is="stood.sub_steps.length || stood.caveats.length || file ? 'details' : 'div'"
        v-for="{ round, now: current, stood, took, file } in rounds"
        :key="round"
        class="round"
        :class="{ current }"
        :open="current || undefined"
    >
        <component :is="stood.sub_steps.length || stood.caveats.length || file ? 'summary' : 'div'" class="head">
            <span class="line"
                ><strong>Round {{ round }}</strong> <span class="state">{{ stood.state }} {{ took }}</span></span
            >
            <span v-if="stood.result" class="result">{{ stood.result }}</span>
        </component>
        <ArtifactCard v-if="file" :label="file" :progress="stood" />
        <StepNotes :level="3" :caveats="stood.caveats" :sub_steps="stood.sub_steps" />
    </component>
</template>

<style scoped>
.round {
    margin: 8px 0;
    padding: 8px 10px;
    border: 1px solid var(--line);
    border-radius: 5px;
}
.round.current {
    border-color: var(--accent);
}
summary {
    cursor: pointer;
}
.line {
    display: inline-flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 4px 8px;
}
.state {
    text-transform: uppercase;
    font: 600 12px var(--fui-mono);
    color: var(--muted);
}
.current .state {
    color: var(--accent);
}
.result {
    display: block;
    margin-top: 4px;
}
</style>
