<script setup lang="ts">
/**
 * The automatic reviews of the last seven days: a bar a day with its number on it, and the bugs they confirmed under it. One hue,
 * and today is its strong step. Every number is text, so the bars only repeat it: a screen reader gets the list, a pointer the
 * whole day. The words: owned by `settings/auto-reviews-words.ts` `day_bars`.
 */
import { computed } from 'vue';

import type { ReviewAutoDay } from '@tldrack/schemas/reviews.ts';

import { plural } from '../agent-rack/review-basics.ts';
import { mdiBug } from '../config/icons.ts';
import { day_bars } from '../settings/auto-reviews-words.ts';

const props = defineProps<{ days: readonly ReviewAutoDay[] }>();
const BAR_PX = 64;
const bars = computed(() => day_bars(props.days));
</script>

<template>
    <figure class="auto-days">
        <figcaption>Reviews a day</figcaption>
        <ol>
            <li v-for="bar in bars" :key="bar.day" :class="{ 'auto-days__today': bar.today }" :title="bar.about">
                <span class="auto-days__sr">{{ bar.about }}</span>
                <span class="auto-days__count" aria-hidden="true">{{ bar.reviews }}</span>
                <i :style="{ height: `${Math.max(2, Math.round(bar.share * BAR_PX))}px` }" aria-hidden="true"></i>
                <span class="auto-days__name" aria-hidden="true">{{ bar.name }}</span>
                <span class="auto-days__bugs" aria-hidden="true">
                    <template v-if="bar.bugs">
                        <svg viewBox="0 0 24 24"><path :d="mdiBug" /></svg>{{ bar.bugs }}
                    </template>
                </span>
            </li>
        </ol>
        <p v-if="bars.some(({ bugs }) => bugs)" class="auto-days__key">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiBug" /></svg>
            {{
                plural(
                    bars.reduce((sum, { bugs }) => sum + bugs, 0),
                    'bug'
                )
            }}
            found in 7 days
        </p>
    </figure>
</template>

<style scoped>
.auto-days {
    margin: 0;
    color: var(--lr-ink-3);
    font-size: 13px;
}
.auto-days figcaption {
    margin-bottom: 8px;
    font-weight: 600;
}
.auto-days ol {
    display: flex;
    gap: 8px;
    align-items: flex-end;
    margin: 0;
    padding: 0;
    list-style: none;
}
.auto-days li {
    position: relative;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: flex-end;
    width: 40px;
}
.auto-days i {
    width: 24px;
    border-radius: 4px 4px 0 0;
    background: color-mix(in srgb, var(--fui-accent) 45%, transparent);
}
.auto-days li:hover i {
    background: color-mix(in srgb, var(--fui-accent) 65%, transparent);
}
.auto-days .auto-days__today i {
    background: var(--fui-accent);
}
.auto-days__count {
    color: var(--lr-ink);
    font-weight: 600;
    font-variant-numeric: tabular-nums;
}
.auto-days__name {
    width: 100%;
    margin-top: 4px;
    border-top: 1px solid var(--lr-well-line);
    text-align: center;
}
.auto-days__today .auto-days__name {
    color: var(--lr-ink);
    font-weight: 600;
}
.auto-days__bugs,
.auto-days__key {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    min-height: 20px;
    color: var(--lr-bad);
    font-weight: 600;
}
.auto-days__key {
    gap: 5px;
    margin: 4px 0 0;
}
.auto-days svg {
    width: 14px;
    height: 14px;
    fill: currentColor;
}
.auto-days__sr {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
}
@media (forced-colors: active) {
    .auto-days i {
        background: CanvasText;
    }
}
</style>
