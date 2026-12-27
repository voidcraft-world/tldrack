<script setup lang="ts">
/**
 * One finished run as a card: what REFLECT reads, and what it would start. One that was read says what came of it. The words are those of
 * `agent-rack/lessons-view.ts`, and what can be pressed is `lesson-cards.ts`.
 */
import { computed } from 'vue';

import type { LessonRun } from '@tldrack/schemas/lessons.ts';

import { closed_ago } from '../agent-rack/ago.ts';
import type { LessonsOutcome } from '../agent-rack/lessons-client.ts';
import { attempt_usage, outcome_text, reflect_cost, run_reading } from '../agent-rack/lessons-view.ts';
import CardFrame from './CardFrame.vue';
import { repository_name } from './fix-rows.ts';
import { said_ago, type CardAct, type CardPress, type RunCard } from './lesson-cards.ts';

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
const ago = (at: number): string => said_ago(closed_ago(at, Date.now()));
/** A stopped one says what it used in its own line, and a session's use is on its own row. */
const used = computed(() => {
    const { reflection } = run.value;
    return reflection?.ended_at && reflection.usage !== null && reading.value.tone !== 'stopped' ? attempt_usage(reflection) : null;
});
</script>

<template>
    <CardFrame :card="card" :presses="presses" :armed="armed" :off="off" @press="emit('press', $event)">
        <h3 id="lesson-card-title" class="run-card__title" tabindex="-1" aria-describedby="lesson-card-state">{{ run.title }}</h3>
        <p class="run-card__line lessons__meta" :title="new Date(run.ended_at * 1000).toLocaleString()">
            {{ run.run }} · {{ repository_name(run.repository, []) }} · ended {{ ago(run.ended_at) }}
        </p>
        <p v-if="reading.tone !== 'waiting'" class="run-card__line" :class="{ 'lessons__note--bad': reading.tone === 'failed' }">{{ reading.text }}</p>
        <p v-if="reading.fix" class="run-card__line">{{ reading.fix }}</p>
        <p v-if="run.reflection?.said" class="run-card__line lessons__text">{{ run.reflection.said }}</p>
        <p v-if="used" class="run-card__line lessons__meta">Used {{ used }}</p>
        <p v-if="card.stage === 'to_read'" class="run-card__line lessons__meta">{{ reflect_cost(run) }}</p>
        <p v-if="cost" class="run-card__line lessons__note--warn" role="status">{{ cost }}</p>
        <p
            v-if="outcome && outcome.status !== 'done'"
            class="run-card__line"
            :class="{ 'lessons__note--warn': outcome.status !== 'sending' }"
            role="status"
        >
            {{ outcome_text(outcome) }}
        </p>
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
}
@media (max-width: 599.98px) {
    .run-card__title {
        font-size: 19px;
    }
}
</style>
