<script setup lang="ts">
/**
 * What of one session can be reviewed, and the press that starts it. When the offer is asked for and how long it holds: owned by
 * `agent-rack/review-client.ts` — see AN OFFER IS PINNED there.
 *
 * WHAT IS PICKED FOR THE OPERATOR: owned by `agent-rack/review-view.ts` `first_pick` — see the note there. It stands alone, with the
 * others folded; where there is no first pick they stand open, and START waits for a choice. A choice holds until REVIEW is pressed
 * again. What is left out of the choice stands above START.
 *
 * WORK THAT HAS A REVIEW SHOWS IT in place of START. Once automatic reviews run, that is what REVIEW on a pull request mostly finds.
 * The session's other reviews are folded at the end: what an unanswered press is told to look at, and what there is when nothing can
 * be reviewed now.
 *
 * Every text here is whatever a session or a branch was named: interpolated, never bound as HTML.
 */
import '../agent-rack/rack-panel-action.css';
import './reviews.css';
import { computed, ref } from 'vue';

import { review_same_target, type ReviewModel } from '@tldrack/schemas/reviews.ts';

import type { OfferedTarget, ReviewsCapability, ReviewsCommand, ReviewsSource } from '../agent-rack/review-client.ts';
import {
    NARROW_WORDS,
    OFFER_NONE_WORDS,
    OMISSION_WORDS,
    branch_text,
    cannot_start,
    first_pick,
    pull_text,
    scope_text,
    subject_text,
    unread_text,
} from '../agent-rack/review-view.ts';
import ReviewLine from '../agent-rack/ReviewLine.vue';
import ReviewRun from '../agent-rack/ReviewRun.vue';
import ReviewList from './ReviewList.vue';
import type { ReviewRow } from './review-rows.ts';

const props = defineProps<{
    source: ReviewsSource;
    /** The session by the name that it wears now. */
    label: string;
    capability: ReviewsCapability;
    /** A press is out. START waits for it, so two quick ones are one review. */
    disabled: boolean;
    /** The session's own reviews, newest first. `has_older`: there are older ones than those. */
    reviews: readonly ReviewRow[];
    has_older: boolean;
    reading_older: boolean;
    /** Why the last read of them failed; null when it did not. */
    unread: string | null;
    now_ms: number;
}>();
const emit = defineEmits<{ act: [command: ReviewsCommand]; read: [id: string] }>();

/** One target of one press: a choice made for an older offer does not carry over to the next. */
const target_key = ({ target }: OfferedTarget): string => [props.source.asked, target.turn, target.scope, target.revision].join(' ');
const picked = ref<string | null>(null);
const offer = computed(() => props.source.offer);
const first = computed(() => (offer.value === null ? null : first_pick(offer.value, props.source.targets)));
/** What START would send: the operator's choice for this press, else the first pick. Null until they choose, where there is none. */
const chosen = computed<OfferedTarget | null>(() => props.source.targets.find((one) => target_key(one) === picked.value) ?? first.value);
/** Each thing that can be reviewed, as its own line of the list. */
const choices = computed(() => {
    const now = offer.value;
    const branch = now === null || now.state === 'none' ? undefined : now.branch;
    return props.source.targets.map((one) => {
        const { target } = one;
        const pull = now?.pulls?.find((each) => review_same_target(each.target, target));
        const about = pull
            ? { head: `#${pull.number} ${pull.title}`, more: pull_text(pull), left: pull.leaves_out }
            : target.scope === 'branch' && branch
              ? { head: 'The whole branch', more: branch_text(branch), left: branch.leaves_out }
              : target.scope === 'turn'
                ? { head: 'Only the last turn', more: '', left: [] }
                : { head: subject_text(target), more: `Includes: ${one.includes}. Leaves out: ${one.leaves_out}.`, left: [] };
        return { one, key: target_key(one), ...about };
    });
});
const choice = computed(() => choices.value.find(({ one }) => one === chosen.value) ?? null);
function start(model: ReviewModel): void {
    if (chosen.value === null || props.disabled) return;
    emit('act', { do: 'send', action: { action: 'start', target: { ...chosen.value.target }, model } });
}
</script>

<template>
    <article class="reviews__body reviews__offer">
        <h3 class="reviews__title" tabindex="-1">Review {{ label }}</h3>
        <p class="reviews__note">A second model tries to prove the work wrong. It only writes a report.</p>
        <p v-if="source.status === 'loading'" class="reviews__note">reading what can be reviewed…</p>
        <p v-else-if="source.status === 'failed'" class="reviews__note reviews__note--bad" role="status">
            Could not read what can be reviewed: {{ source.error }}. Trying again.
        </p>
        <template v-if="offer">
            <p v-if="offer.state === 'none' && !choices.length" class="reviews__note reviews__note--warn" role="status">
                {{ OFFER_NONE_WORDS[offer.reason] }}
            </p>
            <p v-if="offer.state === 'narrow'" class="reviews__note">{{ NARROW_WORDS[offer.why] }}</p>
            <div v-if="choice" class="reviews__pick">
                <strong>{{ choice.head }}</strong>
                <span v-if="choice.more" class="reviews__note">{{ choice.more }}</span>
                <span v-if="choice.one.tasks !== null" class="reviews__scope reviews__note" :title="choice.one.target.revision">
                    {{ scope_text(choice.one.target) }} · {{ choice.one.tasks }} {{ choice.one.tasks === 1 ? 'claim' : 'claims' }} to check
                </span>
            </div>
            <details
                v-if="choices.length > 1 || (choices.length && !first)"
                :key="source.asked"
                class="reviews__fold reviews__others"
                :open="!first"
            >
                <summary>{{ first ? 'Review something else' : 'Choose what to review' }}</summary>
                <fieldset class="reviews__choices" aria-label="What to review">
                    <label
                        v-for="{ one, key, head, more } in choices"
                        :key="key"
                        class="reviews__choice"
                        :class="{ 'reviews__choice--on': one === chosen }"
                    >
                        <input
                            type="radio"
                            name="review-scope"
                            :value="key"
                            :checked="one === chosen"
                            :disabled="disabled"
                            @change="picked = key"
                        />
                        <span :title="one.target.revision">
                            {{ head }}
                            <span v-if="more" class="reviews__note">{{ more }}</span>
                        </span>
                    </label>
                </fieldset>
            </details>
            <p v-if="offer.pulls_unread" class="reviews__note">{{ unread_text(offer.pulls_unread) }}</p>
            <details v-if="choice?.left.length" class="reviews__fold reviews__left" :open="choice.left.length <= 3">
                <summary>Left out · {{ choice.left.length }}</summary>
                <p v-for="(item, i) in choice.left" :key="i" class="reviews__text reviews__note">
                    {{ item.label }}: {{ OMISSION_WORDS[item.reason] }}
                </p>
            </details>
            <template v-if="chosen?.latest">
                <p class="reviews__note">This work already has a review.</p>
                <ReviewLine v-if="chosen.review" :review="chosen.review" :disabled="disabled" @act="(command) => emit('act', command)" />
                <p v-else class="reviews__note">reading it…</p>
            </template>
            <ReviewRun
                v-else-if="choices.length"
                :capability="capability"
                label="START REVIEW"
                :disabled="disabled || chosen === null"
                :hint="chosen === null ? 'Choose what to review first.' : null"
                @run="start"
            />
        </template>
        <p v-if="offer && !choices.length && cannot_start(capability)" class="reviews__note reviews__note--warn">
            {{ cannot_start(capability) }}
        </p>
        <div class="reviews__acts">
            <button
                type="button"
                class="rack-panel-action"
                :disabled="source.status === 'loading'"
                title="Read again what can be reviewed"
                @click="emit('act', { do: 'open', lineage: source.lineage })"
            >
                CHECK AGAIN
            </button>
        </div>
        <details v-if="reviews.length || unread !== null" :key="source.lineage" class="reviews__fold reviews__its">
            <summary>Its reviews{{ reviews.length ? ` · ${reviews.length}${has_older ? '+' : ''}` : '' }}</summary>
            <p v-if="unread !== null" class="reviews__note reviews__note--bad" role="status">
                Could not read its reviews: {{ unread }}. Trying again.
            </p>
            <ReviewList
                v-if="reviews.length"
                :rows="reviews"
                :now_ms="now_ms"
                :more="has_older"
                :more_loading="reading_older"
                label="Its reviews"
                @read="(id) => emit('read', id)"
                @more="emit('act', { do: 'more' })"
            />
        </details>
    </article>
</template>

<style scoped>
.reviews__pick {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 10px 14px;
    border: 1px solid var(--review-line);
    border-radius: 4px;
    overflow-wrap: anywhere;
}
.reviews__pick strong {
    font-weight: 600;
}
.reviews__choices {
    display: flex;
    flex-direction: column;
    gap: 6px;
    margin: 0;
    padding: 0;
    border: 0;
}
.reviews__choice {
    display: flex;
    gap: 8px;
    align-items: flex-start;
    padding: 8px 12px;
    border: 1px solid var(--review-line);
    border-radius: 4px;
    cursor: pointer;
}
.reviews__choice--on {
    border-color: var(--fui-accent);
    background: color-mix(in srgb, var(--fui-accent) 7%, transparent);
}
.reviews__choice input {
    margin-top: 4px;
}
.reviews__choice > span {
    min-width: 0;
    overflow-wrap: anywhere;
}
.reviews__choice .reviews__note {
    display: block;
}
@media (pointer: coarse) {
    .reviews__choice {
        min-height: 44px;
    }
}
</style>
