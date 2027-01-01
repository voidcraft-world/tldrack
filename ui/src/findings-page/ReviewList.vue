<script setup lang="ts">
/**
 * The reviews there are, one line each, newest first: how it ended, the pull request, the time and price it took, and its age. A
 * press opens its report; one that got no review opens its pull request. Which rows there are and what each says: owned by
 * `review-rows.ts` — see the note there.
 *
 * A title is whatever a session wrote: interpolated, never bound as HTML.
 */
import { link_href } from '../agent-rack/findings-view.ts';
import { closed_ago } from '../agent-rack/ago.ts';
import { mdiAlertCircleOutline, mdiBug, mdiCheck, mdiClockOutline, mdiMinusCircleOutline } from '../config/icons.ts';
import type { ReviewMark, ReviewRow } from './review-rows.ts';

defineProps<{
    rows: readonly ReviewRow[];
    now_ms: number;
    /** Older ones can be read. */
    more?: boolean;
    more_loading?: boolean;
    /** Whose they are, when not everyone's. */
    label?: string;
}>();
const emit = defineEmits<{ read: [id: string]; more: [] }>();

/** One under way has a spinner in place of an icon. */
const ICONS: Readonly<Record<Exclude<ReviewMark, 'running'>, string>> = {
    waiting: mdiClockOutline,
    bug: mdiBug,
    ok: mdiCheck,
    unsure: mdiAlertCircleOutline,
    none: mdiAlertCircleOutline,
    skipped: mdiMinusCircleOutline,
};
/** What the whole line is: a press where there is a report, a link where there is only a pull request, and else words. */
const tag = ({ review, url }: ReviewRow) => (review ? 'button' : url && link_href(url) ? 'a' : 'div');
const attributes = ({ review, url }: ReviewRow) =>
    review
        ? { type: 'button', 'data-review': review }
        : url && link_href(url)
          ? { href: link_href(url), target: '_blank', rel: 'noopener noreferrer' }
          : {};
</script>

<template>
    <ul v-if="rows.length" class="review-list" :aria-label="label ?? 'Recent reviews'">
        <li v-for="row in rows" :key="row.key" :data-mark="row.mark">
            <component
                :is="tag(row)"
                class="review-list__row"
                v-bind="attributes(row)"
                :title="row.about"
                @click="row.review && emit('read', row.review)"
            >
                <span class="review-list__icon" aria-hidden="true">
                    <i v-if="row.mark === 'running'" class="review-list__spin"></i>
                    <svg v-else viewBox="0 0 24 24"><path :d="ICONS[row.mark]" /></svg>
                </span>
                <span class="review-list__title">{{ row.number === null ? '' : `#${row.number} ` }}{{ row.title }}</span>
                <span class="review-list__word">{{ row.word }}</span>
                <span class="review-list__fact">{{ row.time }}</span>
                <span class="review-list__fact" :title="row.price === '$?' ? 'It did not say what it used' : undefined">{{
                    row.price
                }}</span>
                <span class="review-list__fact">{{ closed_ago(row.at, now_ms) }}</span>
            </component>
        </li>
    </ul>
    <p v-else class="review-list__none">None yet. REVIEW on a finished session’s row in the rack starts one.</p>
    <button v-if="more" type="button" class="review-list__more" :disabled="more_loading" @click="emit('more')">
        {{ more_loading ? 'READING…' : 'MORE' }}
    </button>
</template>

<style scoped>
.review-list {
    margin: 0;
    padding: 0;
    list-style: none;
}
.review-list li {
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 24%, transparent);
}
.review-list__row {
    box-sizing: border-box;
    display: grid;
    grid-template-columns: 18px minmax(0, 1fr) minmax(96px, max-content) 64px 56px 40px;
    gap: 12px;
    align-items: center;
    width: 100%;
    min-height: 40px;
    padding: 4px 16px;
    border: 0;
    background: none;
    color: var(--rack-text);
    font: inherit;
    font-size: 14px;
    text-align: left;
    text-decoration: none;
}
button.review-list__row {
    cursor: pointer;
}
:is(button, a).review-list__row:hover {
    background: color-mix(in srgb, var(--rack-muted) 10%, transparent);
}
.review-list__row:focus-visible {
    outline: 2px solid var(--fui-accent);
    outline-offset: -2px;
}
.review-list__icon,
.review-list__word {
    color: var(--mark, var(--rack-muted));
}
.review-list li[data-mark='bug'] {
    --mark: var(--fui-bad);
}
.review-list li[data-mark='ok'] {
    --mark: var(--color-accent-green);
}
.review-list li[data-mark='unsure'] {
    --mark: var(--fui-warn);
}
.review-list__icon {
    display: inline-flex;
}
.review-list__icon svg {
    width: 18px;
    height: 18px;
    fill: currentColor;
}
.review-list__spin {
    box-sizing: border-box;
    width: 14px;
    height: 14px;
    margin: 2px;
    border: 2px solid color-mix(in srgb, var(--fui-accent) 30%, transparent);
    border-top-color: var(--fui-accent);
    border-radius: 50%;
    animation: review-spin 1s linear infinite;
}
@keyframes review-spin {
    to {
        rotate: 360deg;
    }
}
.review-list__title {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.review-list__word {
    font-weight: 600;
}
.review-list__fact {
    color: var(--rack-muted);
    font-size: 13px;
    font-variant-numeric: tabular-nums;
    text-align: right;
    white-space: nowrap;
}
.review-list__none {
    margin: 0;
    padding: 10px 16px;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 24%, transparent);
    color: var(--rack-muted);
    font-size: 14px;
}
.review-list__more {
    min-height: 34px;
    margin: 8px 16px;
    padding: 4px 14px;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 50%, transparent);
    border-radius: 4px;
    background: none;
    color: var(--rack-text);
    font: inherit;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
}
.review-list__more:disabled {
    cursor: not-allowed;
    opacity: 0.45;
}
@media (max-width: 720px) {
    .review-list__row {
        grid-template-columns: 18px minmax(0, 1fr) auto auto auto;
        gap: 2px 10px;
        padding: 8px 12px;
    }
    .review-list__title {
        grid-column: 2 / -1;
        white-space: normal;
        overflow-wrap: anywhere;
    }
    .review-list__word {
        grid-column: 2;
    }
}
@media (pointer: coarse) {
    .review-list__row,
    .review-list__more {
        min-height: 44px;
    }
}
@media (prefers-reduced-motion: reduce) {
    .review-list__spin {
        animation: none;
    }
}
</style>
