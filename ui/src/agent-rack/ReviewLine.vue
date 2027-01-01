<script setup lang="ts">
/**
 * One review in one line, beside its source: how far it is, CANCEL while it runs, and its report once it is over. Drawn
 * under the session's row, in Inspect and in a review's dialog on the findings page, so all three say and send the same thing. The words:
 * owned by `review-view.ts` — see the note there.
 */
import './rack-panel-action.css';
import { computed, onBeforeUnmount, ref, watch } from 'vue';

import type { ReviewStatus } from '@tldrack/schemas/reviews.ts';

// Types only: owned by `shared-memory-client.ts` — see OFF THE FIRST PAINT there.
import type { ReviewsCommand, ReviewsOutcome } from './review-client.ts';
import { outcome_text, status_text, tone_of, unsaved_text } from './review-view.ts';

const props = defineProps<{
    review: ReviewStatus;
    outcome?: ReviewsOutcome | null;
    disabled?: boolean;
    /** Its report is open around this line. */ reading?: boolean;
}>();
const emit = defineEmits<{ act: [command: ReviewsCommand] }>();

const running = computed(() => props.review.ended_at === null);
const now_s = ref(Date.now() / 1000);
let clock: ReturnType<typeof setInterval> | undefined;
watch(
    running,
    (on) => {
        clearInterval(clock);
        if (on) clock = setInterval(() => (now_s.value = Date.now() / 1000), 1000);
    },
    { immediate: true }
);
onBeforeUnmount(() => clearInterval(clock));

const sending = computed(() => props.outcome?.status === 'sending');
/** What came of the last press on this review. A press on another one is said there. */
const said = computed(() => (props.outcome?.target === props.review.id ? outcome_text(props.outcome) : null));
/** The report says it itself, beside each defect. */
const unsaved = computed(() => (props.reading ? null : unsaved_text(props.review)));
</script>

<template>
    <span class="review-line" @click.stop>
        <span class="review-line__text" :class="`review-line__text--${tone_of(review)}`">REVIEW · {{ status_text(review, now_s) }}</span>
        <span v-if="unsaved" class="review-line__warn">{{ unsaved }}</span>
        <button
            v-if="running"
            type="button"
            class="review-line__press rack-panel-action"
            :disabled="disabled || sending"
            title="Stop this review. What it used so far may still count"
            @click.stop="emit('act', { do: 'send', action: { action: 'cancel', id: review.id } })"
        >
            CANCEL
        </button>
        <button
            v-if="!reading"
            type="button"
            class="review-line__press rack-panel-action"
            :data-review="review.id"
            :disabled="disabled"
            :title="review.counts ? 'Read this review’s report' : 'Read what is known of this review'"
            @click.stop="emit('act', { do: 'read', id: review.id })"
        >
            {{ review.counts ? 'REPORT' : 'DETAILS' }}
        </button>
        <span v-if="said" class="review-line__warn" role="status">{{ said }}</span>
    </span>
</template>

<style scoped>
.review-line {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 2px 8px;
    font-size: 12px;
    white-space: normal;
    overflow-wrap: anywhere;
}
.review-line__text {
    font-variant-numeric: tabular-nums;
}
.review-line__text--good {
    color: var(--color-accent-green, #93ffd4);
}
.review-line__text--bad {
    color: var(--fui-bad, #ff7b72);
}
.review-line__warn {
    color: var(--fui-warn, #f8c146);
}
.review-line__press {
    min-height: 24px;
}
.review-line__press:disabled {
    cursor: not-allowed;
    opacity: 0.45;
}
.review-line__press:focus-visible {
    outline: 1px solid var(--color-accent-green, #93ffd4);
    outline-offset: 1px;
}
@media (pointer: coarse) {
    .review-line__press {
        min-height: 40px;
    }
}
</style>
