<template>
    <div class="auto-setting">
        <template v-if="state.held">
            <p class="auto-setting__held" role="status">WAITING · {{ state.held.text }}</p>
            <AutoReviewsHeld :held="state.held" />
        </template>
        <button v-if="on && needs.length" type="button" class="board-btn sd-btn--row" :disabled="saving" @click="emit('turn_on')">
            TURN ON
        </button>
        <p v-if="also_on_text({ on, needs })" class="auto-setting__also">{{ also_on_text({ on, needs }) }}</p>
        <p v-if="not_read" class="auto-setting__unread" role="status">{{ not_read }}</p>
        <template v-if="view">
            <AutoReviewsMeter :view="view" />
            <div class="auto-setting__row">
                <AutoReviewsLimit
                    :limit="view.limit"
                    :max="view.limit_max"
                    :disabled="auto.saving.value"
                    @save="(limit) => void auto.set_limit(limit)"
                />
                <a :href="findings">OPEN FINDINGS</a>
            </div>
        </template>
    </div>
    <span v-if="auto.refused.value" class="sd-cell__problem" role="alert">{{ auto.refused.value }}</span>
</template>

<script setup lang="ts">
/**
 * Under the switch of Automatic reviews in Settings: what holds them, what they used today and the daily limit. The same parts as
 * the strip on FINDINGS, which also has the days and the reviews. The switch is the row's own (`FeaturesTab.vue`), and so are the
 * ones they need: `on` and `needs` are what the tab shows, and this reads again once they moved.
 *
 * THE TAB READS ITS SWITCHES ONCE, AND THIS GOES ON READING. A switch that FINDINGS or another device moved is seen here first, so
 * `moved` asks the tab to read its own again. Until it did, what was read here is of other switches and holds nothing.
 */
import { computed, watch } from 'vue';

import type { ReviewAutoNeed } from '@tldrack/schemas/reviews.ts';

import { FINDINGS_PAGE } from '../config/pages.ts';
import AutoReviewsHeld from './AutoReviewsHeld.vue';
import AutoReviewsLimit from './AutoReviewsLimit.vue';
import AutoReviewsMeter from './AutoReviewsMeter.vue';
import { also_on_text, auto_state, not_read_text, type AutoState } from './auto-reviews-words.ts';
import { use_auto_reviews } from './use-auto-reviews.ts';

const props = defineProps<{
    on: boolean;
    /** The switches they need that are off. */
    needs: readonly ReviewAutoNeed[];
    /** A press of theirs is out. */
    saving: boolean;
}>();
/** `state`: what the switch reads, each time it changes. `turn_on`: turn on what they need. */
const emit = defineEmits<{ moved: []; state: [state: AutoState]; turn_on: [] }>();

const auto = use_auto_reviews();
const view = computed(() => auto.view.value);
const switches = (on: boolean, needs: readonly string[]): string => [on, ...needs].join(' ');
const shown = computed(() => switches(props.on, props.needs));
const is_current = computed(() => view.value !== null && switches(view.value.on, view.value.needs) === shown.value);
watch(shown, auto.reread);
watch(view, (now) => now && !is_current.value && emit('moved'));

const NOTHING_READ = { waits: null, now: null, waiting: 0 };
const state = computed(() => auto_state({ ...((is_current.value && view.value) || NOTHING_READ), on: props.on, needs: props.needs }));
watch(state, (now) => emit('state', now), { immediate: true });

const not_read = computed(() => not_read_text({ view: view.value, missing: auto.missing.value, unread: auto.unread.value }));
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
.auto-setting > .board-btn {
    align-self: flex-start;
}
.auto-setting__unread,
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
