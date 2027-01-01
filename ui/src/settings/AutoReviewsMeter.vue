<template>
    <p v-if="is_unused(view)" class="auto-meter auto-meter__pitch">{{ PITCH }}</p>
    <ul v-else class="auto-meter" aria-label="Automatic reviews today">
        <li :title="`${plural(view.today.reviews, 'review')} sent today, of at most ${view.limit}`">
            <span class="auto-meter__value"
                >{{ view.today.reviews }}<small>/{{ view.limit }}</small></span
            >
            today
            <span class="auto-meter__bars" role="img" :aria-label="`Reviews a day. ${about_days}`" :title="about_days">
                <i
                    v-for="bar in bars"
                    :key="bar.day"
                    :class="{ 'auto-meter__today': bar.today }"
                    :style="{ height: `${Math.max(2, Math.round(bar.share * BAR_PX))}px` }"
                ></i>
            </span>
        </li>
        <li :class="{ 'auto-meter--bugs': view.today.bugs }" title="Bugs they confirmed today">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiBug" /></svg>
            <span class="auto-meter__value">{{ view.today.bugs }}</span> {{ view.today.bugs === 1 ? 'bug' : 'bugs' }}
        </li>
        <li title="Time they ran today">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiClockOutline" /></svg>
            <span class="auto-meter__sr">Time </span><span class="auto-meter__value">{{ duration_text(view.today.duration_ms) }}</span>
        </li>
        <li :title="['Tokens they used today', unknown].filter(Boolean).join('. ')">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiText" /></svg>
            <span class="auto-meter__sr">Tokens </span><span class="auto-meter__value">{{ count_text(view.today.input_tokens) }}</span> in
            <span class="auto-meter__value">{{ count_text(view.today.output_tokens) }}</span> out
        </li>
        <li :title="[LIST_PRICE_ABOUT, unknown].filter(Boolean).join(' ')">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiTagOutline" /></svg>
            <span class="auto-meter__value">{{ price_text(view.today) }}</span><template v-if="view.today.list_usd !== null">
                list price</template
            ><span class="auto-meter__sr">. {{ LIST_PRICE_ABOUT }}</span>
        </li>
    </ul>
</template>

<script setup lang="ts">
/**
 * What the automatic reviews came to today, in one line: how many of the daily limit, the last seven days as small bars, and then
 * bugs before cost. The same line in Settings and on FINDINGS. The words: owned by `auto-reviews-words.ts` — see the note there.
 *
 * It draws in the settings' colours (`--lr-*`); a page that has none maps them, as the strip does.
 */
import { computed } from 'vue';

import type { ReviewAuto } from '@tldrack/schemas/reviews.ts';

import { plural } from '../agent-rack/review-basics.ts';
import { mdiBug, mdiClockOutline, mdiTagOutline, mdiText } from '../config/icons.ts';
import { LIST_PRICE_ABOUT, PITCH, count_text, day_bars, duration_text, is_unused, price_text, unknown_text } from './auto-reviews-words.ts';

const props = defineProps<{ view: ReviewAuto }>();

const BAR_PX = 22;
const bars = computed(() => day_bars(props.view.days));
const about_days = computed(() => bars.value.map(({ name, reviews }) => `${name} ${reviews}`).join(', '));
const unknown = computed(() => unknown_text(props.view.today));
</script>

<style scoped>
.auto-meter {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 20px;
    margin: 0;
    padding: 0;
    list-style: none;
    color: var(--lr-ink-3);
    font-size: 13px;
    line-height: 1.5;
}
.auto-meter__pitch {
    font-size: 14px;
}
.auto-meter li {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    white-space: pre;
}
.auto-meter svg {
    flex: none;
    width: 15px;
    height: 15px;
    fill: currentColor;
}
.auto-meter__value {
    color: var(--lr-ink);
    font-size: 14px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
}
.auto-meter__value small {
    color: var(--lr-ink-3);
    font-size: 13px;
    font-weight: 400;
}
.auto-meter--bugs svg {
    color: var(--lr-bad);
}
/* One series, one hue: today is the strong step of it. */
.auto-meter__bars {
    display: inline-flex;
    align-items: flex-end;
    gap: 2px;
    height: 22px;
    margin-left: 6px;
}
.auto-meter__bars i {
    width: 7px;
    border-radius: 2px 2px 0 0;
    background: color-mix(in srgb, var(--fui-accent) 45%, transparent);
}
.auto-meter__bars .auto-meter__today {
    background: var(--fui-accent);
}
.auto-meter__sr {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
}
@media (forced-colors: active) {
    .auto-meter__bars i {
        background: CanvasText;
    }
}
</style>
