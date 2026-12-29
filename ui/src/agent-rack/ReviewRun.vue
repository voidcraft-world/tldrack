<script setup lang="ts">
/**
 * The one press that costs something, for a first review and for a rerun: the model, what it may use, and the button, in
 * that order, so both are read before the click. A bridge that cannot run a review gets the reason and no button.
 */
import './rack-panel-action.css';
import { computed, ref } from 'vue';

import type { ReviewModel } from '@tldrack/schemas/reviews.ts';

import type { ReviewsCapability } from './review-client.ts';
import { cannot_start, limits_text } from './review-view.ts';

const props = defineProps<{ capability: ReviewsCapability; label: string; disabled?: boolean; hint?: string | null }>();
const emit = defineEmits<{ run: [model: ReviewModel] }>();

const available = computed(() => {
    const { capability } = props;
    return capability.status === 'ready' && capability.capability.state === 'available' ? capability.capability : null;
});
const picked = ref<ReviewModel | null>(null);
/** The operator's pick, while this bridge still offers it. */
const model = computed<ReviewModel | null>({
    get: () =>
        picked.value !== null && available.value?.models.includes(picked.value) ? picked.value : (available.value?.default_model ?? null),
    set: (next) => (picked.value = next),
});
function run(): void {
    if (model.value !== null && !props.disabled) emit('run', model.value);
}
</script>

<template>
    <div class="review-run">
        <template v-if="available">
            <label class="review-run__model">
                MODEL
                <select v-model="model" :disabled="disabled">
                    <option v-for="name in available.models" :key="name" :value="name">{{ name }}</option>
                </select>
            </label>
            <p class="review-run__note">{{ limits_text(available) }}</p>
            <button type="button" class="review-run__press rack-panel-action" :disabled="disabled" @click="run">{{ label }}</button>
            <span v-if="hint" class="review-run__note">{{ hint }}</span>
        </template>
        <p v-else class="review-run__note review-run__note--warn" role="status">{{ cannot_start(capability) }}</p>
    </div>
</template>

<style scoped>
.review-run {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 8px;
}
.review-run__model {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 10.5px;
    letter-spacing: 0.08em;
    color: var(--rack-muted);
}
.review-run select {
    min-height: 24px;
    background: var(--rack-raised);
    border: 1px solid color-mix(in srgb, var(--rack-muted) 40%, transparent);
    color: var(--rack-text);
    font: inherit;
    font-size: 12.5px;
}
.review-run__note {
    flex: 1 1 100%;
    margin: 0;
    font-size: 11.5px;
    color: var(--rack-muted);
}
.review-run__press + .review-run__note {
    flex: 1 1 0;
}
.review-run__note--warn {
    color: var(--fui-warn, #f8c146);
}
.review-run__press {
    min-height: 28px;
    padding: 2px 12px;
    border-color: var(--color-accent-green, #93ffd4);
    color: var(--rack-text);
    font-weight: 600;
}
.review-run__press:disabled {
    cursor: not-allowed;
    opacity: 0.45;
}
.review-run__press:focus-visible,
.review-run select:focus-visible {
    outline: 1px solid var(--color-accent-green, #93ffd4);
    outline-offset: 1px;
}
@media (pointer: coarse) {
    .review-run__press,
    .review-run select {
        min-height: 40px;
    }
    /* Under 16px iOS zooms the page to the field. */
    .review-run select {
        font-size: 16px;
    }
}
</style>
