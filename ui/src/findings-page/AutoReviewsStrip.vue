<script setup lang="ts">
/**
 * Automatic reviews on FINDINGS, in one line: whether they run, the switch, and what they used today. Open, it has the days, the
 * daily limit and every recent review. When the bridge is asked, and what a press is worth: owned by
 * `settings/use-auto-reviews.ts`; every word: by `settings/auto-reviews-words.ts` — see the notes there. Settings has the same
 * switch, line and limit (`settings/AutoReviewsSetting.vue`).
 *
 * THE SWITCH SAYS WHAT THE OPERATOR WANTS, THE WORD WHAT IS SO. On, and with nothing in the way, it reads RUNNING; on and held, an
 * amber WAITING with the reason beside it.
 *
 * It is drawn while either switch of FINDINGS is on. With Adversarial review off no report can be read: then the rows are links to
 * their pull requests, and an address that asked for a report says which switch it needs and opens it once that is on.
 */
import { computed, defineAsyncComponent, nextTick, ref, watch } from 'vue';

import { mdiChevronDown, mdiPause, mdiPlay } from '../config/icons.ts';
import AutoReviewsHeld from '../settings/AutoReviewsHeld.vue';
import AutoReviewsLimit from '../settings/AutoReviewsLimit.vue';
import AutoReviewsMeter from '../settings/AutoReviewsMeter.vue';
import {
    AUTO_REVIEWS_NAME,
    AUTO_SWITCH_WORDS,
    LIST_PRICE_ABOUT,
    also_on_text,
    auto_state,
    is_unused,
} from '../settings/auto-reviews-words.ts';
import SettingSwitch from '../settings/SettingSwitch.vue';
import { use_auto_reviews } from '../settings/use-auto-reviews.ts';
import AutoReviewsDays from './AutoReviewsDays.vue';
import type { ReviewsAsk } from './page-tabs.ts';
import ReviewList from './ReviewList.vue';
import { review_rows } from './review-rows.ts';

// Read once the strip is opened or a report is asked for: it brings the client of the reviews.
const ReviewDesk = defineAsyncComponent(() => import('./ReviewDesk.vue'));

const props = defineProps<{
    /** The switch of Adversarial review is on, so a report can be read. */
    reviews_on: boolean;
    /** The problems are on this page, so a saved bug can be opened there. */
    has_findings: boolean;
    /** What an address or a problem asked for, once for each `at`. */
    ask: { reviews: ReviewsAsk; concern: string | null; at: number } | null;
    /** Where the switches are. */
    settings: string;
}>();
/** `taken`: the ask is this strip's from here on. `switched`: a switch moved, or the bridge says that one did. */
const emit = defineEmits<{ taken: []; switched: []; show_finding: [id: string] }>();

const auto = use_auto_reviews();
const view = computed(() => auto.view.value);
const state = computed(() => (view.value ? auto_state(view.value) : null));
const words = computed(() => (state.value?.word === 'WAITING' ? (['WAITING', AUTO_SWITCH_WORDS[1]] as const) : AUTO_SWITCH_WORDS));
const KNOBS = [mdiPlay, mdiPause] as const;

async function press(on: boolean): Promise<void> {
    if (await auto.press(on)) emit('switched');
}
// Flipped on another page: the needs it reads may have moved with it.
watch(() => props.reviews_on, auto.reread);

const open = ref(false);
const asked = ref<{ review: Exclude<ReviewsAsk, { do: 'list' }>; concern: string | null; at: number } | null>(null);
watch(
    () => props.ask,
    (ask) => {
        if (ask === null) return;
        const { reviews, concern, at } = ask;
        if (reviews.do === 'list') open.value = true;
        else asked.value = { review: reviews, concern, at };
        emit('taken');
    },
    { immediate: true }
);

const chevron = ref<HTMLButtonElement | null>(null);
/** What an address opened has no press to give the keyboard back to. */
function on_closed(): void {
    asked.value = null;
    void nextTick(() => {
        if (document.activeElement === null || document.activeElement === document.body) chevron.value?.focus();
    });
}
/** Without a client of the reviews: the automatic ones, each as a link. */
const rows = computed(() => review_rows({ auto: view.value, reviews: [], more: false, sources: null }, Date.now(), false));
</script>

<template>
    <section class="strip" aria-label="Automatic reviews">
        <div class="strip__head">
            <i
                class="strip__dot"
                :class="{ 'strip__dot--busy': view?.now, 'strip__dot--on': state?.word === 'RUNNING', 'strip__dot--held': state?.held }"
                aria-hidden="true"
            ></i>
            <strong class="strip__name">{{ AUTO_REVIEWS_NAME }}</strong>
            <template v-if="view">
                <SettingSwitch
                    :class="{ 'strip__switch--held': state?.held }"
                    :on="view.on"
                    :label="AUTO_REVIEWS_NAME"
                    data-setting="auto_reviews"
                    :words="words"
                    :knobs="KNOBS"
                    :disabled="auto.saving.value"
                    describedby="auto-reviews-said"
                    @set="press"
                />
                <span id="auto-reviews-said" class="strip__said" role="status">
                    <span v-if="state?.held" class="strip__held" :title="state.held.about">{{ state.held.text }}</span>
                    <span v-else-if="also_on_text(view)">{{ also_on_text(view) }}</span>
                    <span v-else-if="view.now" class="strip__now">#{{ view.now.number }} {{ view.now.title }}</span>
                </span>
                <button
                    v-if="view.on && view.needs.length"
                    type="button"
                    class="strip__needs"
                    :disabled="auto.saving.value"
                    @click="press(true)"
                >
                    TURN ON
                </button>
                <AutoReviewsMeter class="strip__meter" :view="view" />
            </template>
            <span v-else class="strip__said" role="status">
                <template v-if="auto.missing.value">This bridge is older than they are. Restart it to have them.</template>
                <template v-else-if="auto.unread.value">Could not read them: {{ auto.unread.value }}</template>
                <template v-else>reading…</template>
            </span>
            <button
                ref="chevron"
                type="button"
                class="strip__open"
                :aria-expanded="open"
                aria-controls="auto-reviews-open"
                aria-label="Recent reviews"
                :title="open ? 'Hide recent reviews' : 'Show recent reviews'"
                @click="open = !open"
            >
                <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiChevronDown" /></svg>
            </button>
        </div>
        <p v-if="auto.refused.value" class="strip__line strip__line--bad" role="alert">Not changed: {{ auto.refused.value }}</p>
        <p v-if="view && auto.unread.value" class="strip__line" role="status">
            Could not read them again: {{ auto.unread.value }}. This is the last answer.
        </p>
        <p v-if="(asked || open) && !reviews_on" class="strip__line" role="status">
            Adversarial review is off, so its reports cannot be read. Switch it on in <a :href="settings">Settings → Features</a>.
        </p>
        <div id="auto-reviews-open" class="strip__body">
            <template v-if="open">
                <AutoReviewsHeld v-if="state?.held" class="strip__why" :held="state.held" />
                <div v-if="view" class="strip__used">
                    <AutoReviewsDays v-if="!is_unused(view)" :days="view.days" />
                    <div class="strip__limit">
                        <AutoReviewsLimit
                            :limit="view.limit"
                            :max="view.limit_max"
                            :disabled="auto.saving.value"
                            @save="(limit) => void auto.set_limit(limit)"
                        />
                        <p>{{ LIST_PRICE_ABOUT }}</p>
                    </div>
                </div>
            </template>
            <ReviewDesk
                v-if="reviews_on && (open || asked)"
                :auto="view"
                :listed="open"
                :ask="asked"
                :has_findings="has_findings"
                @closed="on_closed"
                @gone="emit('switched')"
                @show_finding="(id) => emit('show_finding', id)"
            />
            <ReviewList v-else-if="open && rows.length" :rows="rows" :now_ms="Date.now()" />
        </div>
    </section>
</template>

<style scoped>
/* The switch and the line are the settings', which draw in `--lr-*`: here those are the rack's colours. */
.strip {
    --lr-ink: var(--rack-text);
    --lr-ink-2: var(--rack-text);
    --lr-ink-3: var(--rack-muted);
    --lr-rule: color-mix(in srgb, var(--rack-muted) 70%, transparent);
    --lr-well: var(--rack-surface);
    --lr-well-line: color-mix(in srgb, var(--rack-muted) 55%, transparent);
    --lr-on-fill: color-mix(in srgb, var(--color-accent-green) 18%, transparent);
    --lr-amber: var(--fui-warn);
    --lr-good: var(--color-accent-green);
    --lr-bad: var(--fui-bad);
    border: 1px solid color-mix(in srgb, var(--rack-muted) 28%, transparent);
    border-radius: 6px;
    background: var(--rack-surface);
    color: var(--rack-text);
}
.strip__head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 12px;
    box-sizing: border-box;
    min-height: 52px;
    padding: 6px 8px 6px 16px;
}
.strip__dot {
    box-sizing: border-box;
    flex: none;
    width: 12px;
    height: 12px;
    border: 1px solid transparent;
    border-radius: 50%;
    background: var(--rack-muted);
    background-clip: padding-box;
}
.strip__dot--on {
    background-color: var(--color-accent-green);
}
.strip__dot--held {
    background-color: var(--fui-warn);
}
.strip__dot--busy {
    border: 2px solid color-mix(in srgb, var(--color-accent-green) 30%, transparent);
    border-top-color: var(--color-accent-green);
    background: none;
    animation: strip-spin 1s linear infinite;
}
@keyframes strip-spin {
    to {
        rotate: 360deg;
    }
}
.strip__name {
    font-size: 15px;
    font-weight: 600;
}
.strip .st-switch {
    --fui-accent: var(--color-accent-green);
}
.strip .strip__switch--held {
    --fui-accent: var(--fui-warn);
    --lr-on-fill: color-mix(in srgb, var(--fui-warn) 16%, transparent);
    --lr-ink-2: var(--fui-warn);
}
.strip__said {
    flex: 1 1 0;
    min-width: 0;
    color: var(--rack-muted);
    font-size: 14px;
}
.strip__said:not(:empty) {
    flex-basis: 180px;
}
.strip__now {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.strip__held {
    color: var(--fui-warn);
    font-weight: 600;
}
.strip__needs {
    min-height: 34px;
    padding: 4px 14px;
    border: 1px solid var(--fui-warn);
    border-radius: 4px;
    background: none;
    color: var(--rack-text);
    font: inherit;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
}
.strip__needs:disabled {
    cursor: not-allowed;
    opacity: 0.45;
}
.strip__open {
    display: inline-flex;
    flex: none;
    align-items: center;
    justify-content: center;
    width: 36px;
    height: 36px;
    margin-left: auto;
    border: 0;
    border-radius: 4px;
    background: none;
    color: var(--rack-text);
    cursor: pointer;
}
.strip__open:hover {
    background: var(--rack-raised);
}
.strip__open svg {
    width: 22px;
    height: 22px;
    fill: currentColor;
}
.strip__open[aria-expanded='true'] svg {
    rotate: 180deg;
}
.strip__line {
    margin: 0;
    padding: 0 16px 10px;
    color: var(--rack-muted);
    font-size: 14px;
    overflow-wrap: anywhere;
}
.strip__line--bad {
    color: var(--fui-bad);
}
.strip__line a {
    color: var(--fui-accent);
}
.strip__why,
.strip__used {
    padding: 12px 16px;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 24%, transparent);
}
.strip__used {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-start;
    gap: 16px 48px;
}
.strip__limit p {
    margin: 8px 0 0;
    color: var(--rack-muted);
    font-size: 13px;
}
/* A command to copy, outside the settings page that styles it. */
.strip :deep(.sd-cmd) {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    max-width: 100%;
    padding: 2px 4px 2px 10px;
    border: 1px solid var(--lr-well-line);
    border-radius: 4px;
}
.strip :deep(.sd-cmd__text) {
    font: 13px var(--fui-mono);
    overflow-wrap: anywhere;
    user-select: all;
}
@media (max-width: 1000px) {
    .strip__meter {
        flex: 1 1 100%;
        order: 2;
    }
}
@media (max-width: 600px) {
    .strip__said:not(:empty) {
        flex-basis: 100%;
        order: 1;
    }
}
@media (pointer: coarse) {
    .strip__open {
        width: 44px;
        height: 44px;
    }
    .strip__needs,
    .strip .st-switch {
        min-height: 44px;
    }
}
@media (prefers-reduced-motion: reduce) {
    .strip__dot--busy {
        animation: none;
    }
}
</style>
