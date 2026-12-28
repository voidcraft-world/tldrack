<script setup lang="ts">
/**
 * One finished run as a card: what REFLECT reads, and what it would start. One that was read says what came of it. The words are those of
 * `agent-rack/lessons-view.ts`, and what can be pressed is `lesson-cards.ts`.
 */
import { computed } from 'vue';

import type { LessonRun } from '@tldrack/schemas/lessons.ts';

import type { LessonsOutcome } from '../agent-rack/lessons-client.ts';
import { attempt_usage, outcome_text, reflect_cost, run_reading } from '../agent-rack/lessons-view.ts';
import CardFrame from './CardFrame.vue';
import SafeLink from './SafeLink.vue';
import { fix_text } from './problems-view.ts';
import { run_facts, run_meta, when, type CardAct, type CardPress, type RunCard } from './lesson-cards.ts';

const props = defineProps<{
    card: RunCard;
    presses: readonly CardPress[];
    armed: CardAct | null;
    off: (act: CardAct) => boolean;
    /** What came of the last press on it. */
    outcome: LessonsOutcome | null;
    /** What the second press of REFLECT ALL starts. */
    cost: string;
}>();
const emit = defineEmits<{ press: [act: CardAct] }>();

const run = computed<LessonRun>(() => props.card.run);
const reading = computed(() => run_reading(run.value));
const facts = computed(() => run_facts(run.value));
const source = computed(() => [run.value.context?.lead_session, run.value.run, when(run.value.ended_at)].filter(Boolean).join(' · '));
/** A stopped one says what it used in its own line, and a session's use is on its own row. */
const used = computed(() => {
    const { reflection } = run.value;
    return reflection?.ended_at && reflection.usage !== null && reading.value.tone !== 'stopped' ? attempt_usage(reflection) : null;
});
</script>

<template>
    <CardFrame :card="card" :presses="presses" :armed="armed" :off="off" @press="emit('press', $event)">
        <h3 id="lesson-card-title" class="run-card__title" tabindex="-1" aria-describedby="lesson-card-state">{{ run.title }}</h3>
        <p class="run-card__line lessons__meta" :title="source">{{ run_meta(run, true) }}</p>
        <p v-if="run.context?.report" class="run-card__line"><strong>Lead report</strong> · {{ run.context.report }}</p>
        <p v-else-if="run.context?.first_step" class="run-card__line">
            <strong>{{ run.context.steps === 1 ? 'Task' : 'First step' }}</strong> · {{ run.context.first_step }}
        </p>
        <p v-if="facts" class="run-card__line lessons__meta">
            {{ facts
            }}<template v-if="run.context?.merged_pr">
                · <SafeLink :text="run.context.merged_pr" :label="fix_text(run.context.merged_pr)"
            /></template>
        </p>
        <p v-if="reading.tone !== 'waiting'" class="run-card__line" :class="{ 'lessons__note--bad': reading.tone === 'failed' }">
            {{ reading.text }}
        </p>
        <p v-if="reading.fix" class="run-card__line">{{ reading.fix }}</p>
        <p v-if="run.reflection?.said" class="run-card__line lessons__text">{{ run.reflection.said }}</p>
        <p v-if="used" class="run-card__line lessons__meta">Used {{ used }}</p>
        <div v-if="card.stage === 'to_read'" class="run-card__next">
            <p v-if="run.friction" class="run-card__line">
                No lesson yet. REFLECT reviews this run and may draft one lesson for you to keep or drop.
            </p>
            <p class="run-card__line lessons__meta">{{ reflect_cost(run) }}</p>
        </div>
        <p v-if="cost" class="run-card__line lessons__note--warn" role="status">{{ cost }}</p>
        <template #said>
            <p v-if="outcome && outcome.status !== 'done'" :class="{ 'lessons__note--warn': outcome.status !== 'sending' }">
                {{ outcome_text(outcome) }}
            </p>
        </template>
    </CardFrame>
</template>

<style scoped>
.run-card__title {
    margin: 0 0 14px;
    font-size: 22px;
    font-weight: 700;
    line-height: 1.38;
    overflow-wrap: anywhere;
}
.run-card__title:focus {
    outline: none;
}
.run-card__line {
    margin: 0 0 8px;
    overflow-wrap: anywhere;
}
.run-card__next {
    margin-top: 16px;
    padding-top: 14px;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 25%, transparent);
}
@media (max-width: 599.98px) {
    .run-card__title {
        font-size: 19px;
    }
}
</style>
