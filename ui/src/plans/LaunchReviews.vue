<script setup lang="ts">
/**
 * REVIEWS, in a plan's RUN AS row: which steps the new run may have reviewed, and whether the whole run is at its end.
 * Everything starts unticked. It only says what is ticked: what a tick means and the limits are owned by
 * `plans-model.ts` § the reviews a run may use, and the page confirms before anything is sent.
 *
 * A ticked step the plan has since finished or lost stays in the list, ticked, until the operator unticks it: the page
 * says why it cannot be confirmed, and nothing is taken out of their choice for them.
 *
 * `steps` is null until the plan's steps are here (`plan-library.ts`). Nothing can be ticked before that, the final review
 * included: a choice names the version of the plan it was made on.
 */
import { computed } from 'vue';
import { LEAD_REVIEWS_MAX } from '@tldrack/schemas/lead.ts';
import { picked_targets, picks_text, repeats_max, type ReviewPicks, type ReviewableStep } from './plans-model.ts';

const props = defineProps<{ steps: readonly ReviewableStep[] | null; failed: boolean; picks: ReviewPicks }>();
const emit = defineEmits<{ pick: [picks: ReviewPicks] }>();

const listed = computed<ReviewableStep[]>(() => [
    ...(props.steps ?? []),
    ...props.picks.steps
        .filter((id) => !props.steps?.some((step) => step.id === id))
        .map((id) => ({ id, title: 'this run can no longer deliver it' })),
]);
const full = computed(() => picked_targets(props.picks) >= LEAD_REVIEWS_MAX);
const room = computed(() => repeats_max(props.picks));
const repeats = computed(() => Math.min(props.picks.repeats, room.value));

function pick_step(id: string, on: boolean): void {
    const others = props.picks.steps.filter((step) => step !== id);
    emit('pick', { ...props.picks, steps: on ? [...others, id] : others });
}
const checked = (event: Event): boolean => (event.target as HTMLInputElement).checked;
</script>

<template>
    <details class="launch-reviews">
        <summary>REVIEWS · {{ picks_text(picks) }}</summary>
        <p class="launch-reviews__note">
            A second model tries to prove finished work wrong and reports to the coordinator. Choose at most {{ LEAD_REVIEWS_MAX }}.
        </p>
        <fieldset class="launch-reviews__steps">
            <legend>Review these steps when their work is delivered</legend>
            <label v-for="step in listed" :key="step.id">
                <input
                    type="checkbox"
                    :value="step.id"
                    :checked="picks.steps.includes(step.id)"
                    :disabled="full && !picks.steps.includes(step.id)"
                    @change="pick_step(step.id, checked($event))"
                />
                <span
                    ><b>{{ step.id }}</b> {{ step.title }}</span
                >
            </label>
            <p v-if="!steps" class="launch-reviews__note" role="status">
                {{ failed ? 'The steps did not load. Trying again.' : 'Loading the steps…' }}
            </p>
            <p v-else-if="listed.length === 0" class="launch-reviews__note">No step is left to review.</p>
        </fieldset>
        <label>
            <input
                type="checkbox"
                name="final"
                :checked="picks.final"
                :disabled="!steps || (full && !picks.final)"
                @change="emit('pick', { ...picks, final: checked($event) })"
            />
            <span>One final review of the whole run</span>
        </label>
        <label v-if="room > 0">
            <span>Extra reviews for new commits on those steps</span>
            <select :value="repeats" @change="emit('pick', { ...picks, repeats: Number(($event.target as HTMLSelectElement).value) })">
                <option v-for="count in room + 1" :key="count" :value="count - 1">{{ count === 1 ? 'none' : `up to ${count - 1}` }}</option>
            </select>
        </label>
    </details>
</template>

<style scoped>
.launch-reviews {
    flex: 1 1 100%;
    min-width: 0;
    font-size: 0.82rem;
}
.launch-reviews summary {
    padding: 4px 0;
    cursor: pointer;
    font-size: 0.72rem;
    letter-spacing: 0.08em;
    color: var(--rack-muted, #b5bdc6);
}
.launch-reviews__note {
    margin: 2px 0 6px;
    color: var(--rack-muted, #b5bdc6);
}
/* A long plan scrolls here, so the RUN AS buttons under it stay in reach. */
.launch-reviews__steps {
    max-height: 14rem;
    margin: 0 0 6px;
    padding: 4px 8px;
    overflow-y: auto;
    border: 1px solid rgba(244, 247, 255, 0.22);
    border-radius: 3px;
}
.launch-reviews label {
    display: flex;
    align-items: baseline;
    gap: 8px;
    padding: 2px 0;
}
.launch-reviews label span {
    min-width: 0;
    overflow-wrap: anywhere;
}
.launch-reviews select {
    min-height: 28px;
    color: var(--rack-text, #edf0f3);
    background: var(--rack-raised, #383c42);
    border: 1px solid rgba(244, 247, 255, 0.22);
    border-radius: 3px;
    font: inherit;
}
.launch-reviews :focus-visible {
    outline: 2px solid var(--fui-accent);
    outline-offset: 1px;
}
@media (pointer: coarse) {
    .launch-reviews summary,
    .launch-reviews label {
        min-height: 44px;
        align-items: center;
    }
    /* Under 16px iOS zooms the page to the field. */
    .launch-reviews select {
        min-height: 44px;
        font-size: 16px;
    }
}
</style>
