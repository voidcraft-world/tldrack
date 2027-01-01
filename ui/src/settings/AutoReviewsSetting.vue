<template>
    <div v-if="auto.view.value" class="auto-setting">
        <p v-if="state?.held" class="auto-setting__held" role="status">WAITING · {{ state.held.text }}</p>
        <AutoReviewsHeld v-if="state?.held" :held="state.held" />
        <p v-if="also_on_text(auto.view.value)" class="auto-setting__also">{{ also_on_text(auto.view.value) }}</p>
        <AutoReviewsMeter :view="auto.view.value" />
        <div class="auto-setting__row">
            <AutoReviewsLimit
                :limit="auto.view.value.limit"
                :max="auto.view.value.limit_max"
                :disabled="auto.saving.value"
                @save="(limit) => void auto.set_limit(limit)"
            />
            <a :href="findings">OPEN FINDINGS</a>
        </div>
    </div>
    <span v-if="auto.refused.value" class="sd-cell__problem" role="alert">{{ auto.refused.value }}</span>
</template>

<script setup lang="ts">
/**
 * Under the switch of Automatic reviews in Settings: what holds them, what they used today and the daily limit. The same parts as
 * the strip on FINDINGS, which also has the days and the reviews. The switch is the row's own (`FeaturesTab.vue`); `on` is what it
 * shows, so that this reads again once it moved. Without an answer nothing is drawn: the page says when its bridge is down.
 */
import { computed, watch } from 'vue';

import { FINDINGS_PAGE } from '../config/pages.ts';
import AutoReviewsHeld from './AutoReviewsHeld.vue';
import AutoReviewsLimit from './AutoReviewsLimit.vue';
import AutoReviewsMeter from './AutoReviewsMeter.vue';
import { also_on_text, auto_state } from './auto-reviews-words.ts';
import { use_auto_reviews } from './use-auto-reviews.ts';

const props = defineProps<{ on: boolean; /** The switches they need that are off, as the tab reads them. */ needs: readonly string[] }>();

const auto = use_auto_reviews();
watch(() => [props.on, ...props.needs].join(' '), auto.reread);

const state = computed(() => (auto.view.value ? auto_state(auto.view.value) : null));
const findings = new URL(`${FINDINGS_PAGE}#reviews`, window.location.href).href;
</script>

<style scoped>
.auto-setting {
    display: flex;
    flex-direction: column;
    gap: 8px;
    min-width: 0;
    padding: 2px 0 4px;
}
.auto-setting p {
    margin: 0;
}
.auto-setting__held {
    color: var(--lr-amber);
    font-size: 14px;
    font-weight: 600;
}
.auto-setting__also {
    color: var(--lr-ink-2);
    font-size: 14px;
}
.auto-setting__row a {
    font-size: 14px;
}
.auto-setting__row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 24px;
}
</style>
