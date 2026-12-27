<script setup lang="ts">
/**
 * A run's reviews on its PLAN card: what the coordinator may have reviewed, what came of each, and the way to its report.
 * The words: owned by `lead-review-view.ts` — see the note there.
 */
import { computed } from 'vue';
import { review_target_text, run_reviews } from './lead-review-view.ts';
import type { ReviewedRun } from './plan-client.ts';
import { FINDINGS_WINDOW, findings_address, report_hash } from './findings-window.ts';

const props = defineProps<{ run: ReviewedRun; /** As `PlanCard.vue`. */ reviews_on?: boolean }>();
const reviews = computed(() => run_reviews(props.run));
</script>

<template>
    <div class="plan-reviews">
        <p class="plan-reviews__head" :class="{ 'plan-reviews--warn': reviews.over }">
            <span class="plan-reviews__tag fui-techtext">REVIEWS</span> {{ reviews.run }} · {{ reviews.head }}
        </p>
        <p v-if="reviews.unbound" class="plan-reviews__unbound plan-reviews--warn">{{ reviews.unbound }}</p>
        <ul v-if="reviews.lines.length > 0">
            <li v-for="line in reviews.lines" :key="line.key" :data-target="review_target_text(line)">
                <span class="plan-reviews__target">{{ review_target_text(line) }}</span>
                <span :class="['plan-reviews__text', `plan-reviews--${line.tone}`]">
                    {{ line.text }}<span v-if="line.revision" class="plan-reviews--quiet"> · {{ line.revision }}</span>
                </span>
                <a
                    v-if="line.review && reviews_on"
                    :href="findings_address(report_hash(line.review))"
                    :target="FINDINGS_WINDOW"
                    :aria-label="`${line.has_report ? 'Report' : 'Details'} of the review of ${line.step ? `step ${line.step}` : 'the whole run'}, ${line.revision}`"
                    >{{ line.has_report ? 'REPORT' : 'DETAILS' }}</a
                >
            </li>
        </ul>
    </div>
</template>

<style scoped>
.plan-reviews {
    display: flex;
    flex-direction: column;
    gap: 2px;
    font-size: 0.75rem;
}
.plan-reviews__head,
.plan-reviews--quiet {
    margin: 0;
    color: var(--rack-muted, #b5bdc6);
}
.plan-reviews__unbound {
    margin: 0;
    overflow-wrap: anywhere;
}
.plan-reviews__tag {
    margin-right: 4px;
    font-size: 0.68rem;
    letter-spacing: 0.12em;
}
.plan-reviews ul {
    display: flex;
    flex-direction: column;
    gap: 2px;
    margin: 0;
    padding: 4px 0 0;
    list-style: none;
    border-top: 1px solid rgba(244, 247, 255, 0.12);
}
/* A review's words are whole sentences: they wrap, and the target and the link stay on their first line. */
.plan-reviews li {
    display: flex;
    align-items: baseline;
    gap: 6px;
    min-width: 0;
}
.plan-reviews__target,
.plan-reviews a {
    flex: none;
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-size: 0.72rem;
}
.plan-reviews a {
    color: var(--color-accent-green, #93ffd4);
    text-decoration: none;
}
.plan-reviews a:hover {
    text-decoration: underline;
}
.plan-reviews__text {
    flex: 1 1 0;
    min-width: 0;
    overflow-wrap: anywhere;
}
.plan-reviews--good {
    color: var(--color-accent-green, #93ffd4);
}
.plan-reviews--warn {
    color: var(--fui-warn, #f8c146);
}
@media (pointer: coarse) {
    .plan-reviews a {
        padding: 12px 4px;
    }
}
</style>
