<template>
    <div class="auto-limit">
        <label>
            Daily limit
            <input
                type="number"
                data-setting="auto_review_limit"
                :min="REVIEW_AUTO_LIMIT_MIN"
                :max="max"
                step="1"
                inputmode="numeric"
                :value="limit"
                :disabled="disabled"
                :aria-describedby="wrong ? wrong_id : undefined"
                @change="save($event.target as HTMLInputElement)"
            />
            reviews a day
        </label>
        <span v-if="wrong" :id="wrong_id" class="auto-limit__wrong" role="alert">{{ wrong }}</span>
    </div>
</template>

<script setup lang="ts">
/**
 * How many automatic reviews a day, in Settings and on FINDINGS. Sent on change; the field shows what the bridge keeps, so a number
 * that it cannot take goes back at once, and one that it refused once it says so. The owner sends it and says why it was refused.
 */
import { ref, useId, watch } from 'vue';

import { REVIEW_AUTO_LIMIT_MIN } from '@tldrack/schemas/reviews.ts';

const props = defineProps<{ limit: number; max: number; disabled?: boolean }>();
const emit = defineEmits<{ save: [limit: number] }>();

const wrong = ref<string | null>(null);
const wrong_id = useId();
const field = ref<HTMLInputElement | null>(null);

function save(input: HTMLInputElement): void {
    const wanted = input.valueAsNumber;
    const fits = Number.isInteger(wanted) && wanted >= REVIEW_AUTO_LIMIT_MIN && wanted <= props.max;
    wrong.value = fits ? null : `Choose a whole number from ${REVIEW_AUTO_LIMIT_MIN} to ${props.max}.`;
    if (!fits) input.value = String(props.limit);
    else if (wanted !== props.limit) {
        field.value = input;
        emit('save', wanted);
    }
}
// The write is over: a refused number is still in the field, and the limit never moved.
watch(
    () => props.disabled,
    (out) => {
        if (!out && field.value) field.value.value = String(props.limit);
        if (!out) field.value = null;
    },
    { flush: 'post' }
);
</script>

<style scoped>
.auto-limit {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 12px;
    color: var(--lr-ink-2);
    font-size: 14px;
}
.auto-limit label {
    display: inline-flex;
    align-items: center;
    gap: 8px;
}
.auto-limit input {
    box-sizing: border-box;
    width: 9ch;
    min-height: 34px;
    padding: 4px 8px;
    border: 1px solid var(--lr-well-line);
    border-radius: 4px;
    background: var(--lr-well);
    color: var(--lr-ink);
    font: inherit;
    font-variant-numeric: tabular-nums;
}
.auto-limit__wrong {
    color: var(--lr-bad);
}
@media (pointer: coarse) {
    /* Under 16px iOS zooms the page to the field. */
    .auto-limit input {
        min-height: 44px;
        font-size: 16px;
    }
}
</style>
