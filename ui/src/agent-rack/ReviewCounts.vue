<script setup lang="ts">
/**
 * What waits for the operator, in numbers: each opens its tab of the findings page, and OPEN opens the page. When the bridge
 * is asked, what is said when there is no number, and when there is no panel: owned by `review-counts.ts` — see the notes
 * there.
 */
import './rack-panel-action.css';
import { computed } from 'vue';

import { open_findings } from './findings-window.ts';
import { review_counts_text, type ReviewCountsView } from './review-counts.ts';

const props = defineProps<{ counts: ReviewCountsView }>();

const text = computed(() => review_counts_text(props.counts));
</script>

<template>
    <section class="review-counts" aria-label="Waits for your review" @click.stop @contextmenu.stop>
        <div class="review-counts__head">
            <span class="review-counts__name">TO REVIEW</span>
            <span v-if="text.note" :class="['review-counts__note', { 'review-counts__note--warn': text.warn }]">{{ text.note }}</span>
            <button
                type="button"
                class="review-counts__open rack-panel-action"
                title="Open findings, lessons, reviews, memory, script runs and messages on their own page"
                @click="open_findings()"
            >
                OPEN
            </button>
        </div>
        <div v-if="text.lines.length" class="review-counts__lines">
            <button
                v-for="line in text.lines"
                :key="line.id"
                type="button"
                class="review-counts__line rack-panel-action"
                :data-count="line.id"
                :title="line.title"
                @click="open_findings(`#${line.tab}`)"
            >
                {{ line.text }}
            </button>
        </div>
    </section>
</template>

<style scoped>
.review-counts {
    display: flex;
    flex-direction: column;
    gap: 4px;
    padding: 8px 6px 0;
    border-top: 1px solid var(--rack-raised);
}
.review-counts__head {
    display: flex;
    align-items: center;
    gap: 8px;
    color: var(--rack-muted);
    font-size: 11.5px;
}
.review-counts__name {
    flex: 0 0 auto;
    letter-spacing: 0.08em;
}
.review-counts__note {
    flex: 0 1 auto;
    min-width: 0;
    overflow-wrap: anywhere;
}
.review-counts__note--warn {
    color: var(--fui-warn, #f8c146);
}
.review-counts__open {
    flex: 0 0 auto;
    margin-left: auto;
}
.review-counts__lines {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
}
.review-counts__line {
    padding: 2px 8px;
    color: var(--rack-text);
    font-size: 12px;
    letter-spacing: 0;
    text-align: left;
}
.review-counts__line:hover,
.review-counts__open:hover {
    border-color: var(--rack-text);
    color: var(--rack-text);
}
.review-counts button:focus-visible {
    outline: 1px solid var(--color-accent-green, #93ffd4);
    outline-offset: 1px;
}
@media (pointer: coarse) {
    .review-counts button {
        min-height: 44px;
    }
}
</style>
