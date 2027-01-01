<script setup lang="ts">
/**
 * One report of a review, the bug first: what is wrong, why it matters, an example, and the finding it was kept as. All the rest is
 * behind one MORE. When it is read: owned by `agent-rack/review-client.ts`; what it says: by `agent-rack/review-view.ts` — see the
 * notes there.
 *
 * EVERY VALUE IS TEXT. A report is whatever a model wrote about whatever a session wrote: interpolated, never bound as
 * HTML, never made an address, and a next check is words, never something to run. The pull request's link is the bridge's own.
 *
 * NOTHING OF A REPORT IS DROPPED: it is one press away. Without a report there is nothing to read first, so MORE then stands open,
 * and it says what the attempt used and can run it again.
 *
 * NOTHING HERE STARTS WORK but RUN AGAIN. A report selects no row, types into no pane and ticks nothing.
 */
import '../agent-rack/rack-panel-action.css';
import './reviews.css';
import { computed } from 'vue';

import { review_unsaved, type ReviewAutoRow, type ReviewConcernKind, type ReviewStatus } from '@tldrack/schemas/reviews.ts';

import { closed_ago } from '../agent-rack/ago.ts';
import type { ReviewsCapability, ReviewsCommand, ReviewsPanel } from '../agent-rack/review-client.ts';
import {
    CONCERN_HEADS,
    OMISSION_WORDS,
    VERDICT_WORDS,
    cannot_rerun,
    freshness_text,
    head_and_rest,
    save_text,
    scope_text,
    tone_of,
    unsaved_text,
    usage_text,
    verdict_of,
    type ReviewSources,
} from '../agent-rack/review-view.ts';
import ReviewLine from '../agent-rack/ReviewLine.vue';
import ReviewRun from '../agent-rack/ReviewRun.vue';
import { mdiBug } from '../config/icons.ts';
import { review_label } from './review-rows.ts';
import ReviewNext from './ReviewNext.vue';
import SafeLink from './SafeLink.vue';

const props = defineProps<{
    report: NonNullable<ReviewsPanel['report']>;
    capability: ReviewsCapability;
    /** The live rows, by lineage; null until they were read. */
    sources: ReviewSources | null;
    /** The pull request of an automatic one. */
    pull: ReviewAutoRow | null;
    /** The problems are on this page, so a saved bug can be opened there. */
    has_findings: boolean;
    /** A press is out. Every press here waits for it, so two quick ones are one review. */
    disabled: boolean;
}>();
const emit = defineEmits<{ act: [command: ReviewsCommand]; select: [session: string]; show_finding: [id: string] }>();

const review = computed(() => props.report.review);
const body = computed(() => props.report.report);

const when = (at: number): string => new Date(at * 1000).toLocaleString();
const label = computed(() => (review.value ? review_label(review.value, props.sources) : ''));
const session = computed(() => (review.value ? props.sources?.[review.value.target.lineage]?.session : undefined));

const evidence = computed(() => new Map((body.value?.evidence ?? []).map((item) => [item.id, item.label])));
const cites = (ids: readonly string[]): string => ids.map((id) => `${id} ${evidence.value.get(id) ?? ''}`.trim()).join(' · ');
const verdict = computed(() => (review.value ? verdict_of(review.value) : null));
const VERDICT_MARKS = { held: '✓', refuted: '✗', unproven: '?' } as const;
const task_text = (id: string): string => body.value?.tasks.find((task) => task.id === id)?.text ?? id;

const of_kind = (kind: ReviewConcernKind) =>
    (body.value?.concerns ?? [])
        .filter((concern) => concern.kind === kind)
        .map((concern) => ({ concern, said: head_and_rest(concern.description) }));
const bugs = computed(() => of_kind('defect'));
const others = computed(() =>
    (['missing_proof', 'improvement'] as const).map((kind) => ({ kind, items: of_kind(kind) })).filter(({ items }) => items.length > 0)
);
const save_of = (from: ReviewStatus, concern: string) => from.saves.find((save) => save.concern === concern);
function saved_as(from: ReviewStatus, concern: string): string | null {
    const save = save_of(from, concern);
    return save?.state === 'saved' ? save.finding : null;
}
</script>

<template>
    <article class="reviews__body">
        <p v-if="report.status === 'gone'" class="reviews__title reviews__note" tabindex="-1">This review is not in the store.</p>
        <p v-else-if="!review" class="reviews__title reviews__note" tabindex="-1">
            {{ report.status === 'failed' ? `Could not read it: ${report.error}. Trying again.` : 'reading…' }}
        </p>
        <template v-else>
            <h3 class="reviews__title" tabindex="-1">{{ pull ? `#${pull.number} ${pull.title}` : `Review of ${label}` }}</h3>
            <p class="reviews__note" :title="`${review.target.revision} · ${when(review.requested_at)}`">
                <template v-if="pull">{{ label }} · <SafeLink :text="pull.url" label="Open on GitHub" /> · </template
                >{{ scope_text(review.target) }} · {{ closed_ago(review.requested_at, Date.now()) }}
            </p>
            <div v-if="verdict" class="reviews__verdict" :class="`reviews__verdict--${tone_of(review)}`">
                <strong>{{ verdict.head }}</strong>
                <span>{{ verdict.more }}</span>
            </div>
            <ReviewLine v-else :review="review" :disabled="disabled" reading @act="(command) => emit('act', command)" />
            <p v-if="report.status === 'failed'" class="reviews__note reviews__note--bad" role="status">
                Could not reread it: {{ report.error }}. Trying again.
            </p>
            <p v-if="freshness_text(review)" class="reviews__note reviews__note--warn">{{ freshness_text(review) }}</p>
            <p v-if="review.counts && !body" class="reviews__note">reading its report…</p>
            <p v-else-if="review.ended_at !== null && !body" class="reviews__note">It ended without a report.</p>

            <div v-if="body && unsaved_text(review)" class="reviews__acts">
                <span class="reviews__note reviews__note--warn">{{ unsaved_text(review) }}. This report keeps them either way.</span>
                <button
                    type="button"
                    class="rack-panel-action"
                    data-act="retry_save"
                    :disabled="disabled"
                    title="Save them to FINDINGS. The reviewer is not run again"
                    @click="emit('act', { do: 'send', action: { action: 'retry_save', id: review.id } })"
                >
                    SAVE {{ review_unsaved(review).length }} AGAIN
                </button>
            </div>

            <section v-for="{ concern, said: [head, rest] } in bugs" :key="concern.id" class="reviews__bug" :data-concern="concern.id">
                <h4 class="reviews__label reviews__label--bad" tabindex="-1">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiBug" /></svg>What is wrong
                </h4>
                <p class="reviews__head-text">{{ head }}</p>
                <p v-if="rest" class="reviews__text">{{ rest }}</p>
                <p class="reviews__note">{{ concern.location }}</p>
                <h4 class="reviews__label">Why it matters</h4>
                <p class="reviews__text">{{ concern.impact }}</p>
                <h4 class="reviews__label">Example</h4>
                <p class="reviews__text reviews__example">{{ concern.example }}</p>
                <button
                    v-if="has_findings && saved_as(review, concern.id)"
                    type="button"
                    class="reviews__go rack-panel-action"
                    :title="save_text(save_of(review, concern.id))"
                    @click="emit('show_finding', saved_as(review, concern.id)!)"
                >
                    OPEN FINDING
                </button>
                <p v-else class="reviews__note" :class="{ 'reviews__note--warn': !saved_as(review, concern.id) }">
                    {{ save_text(save_of(review, concern.id)) }}
                </p>
            </section>

            <details class="reviews__more" :open="!body">
                <summary>More</summary>
                <div class="reviews__rest">
                    <section v-if="bugs.length" class="reviews__part">
                        <h4 class="reviews__sub">{{ CONCERN_HEADS.defect }} · {{ bugs.length }}</h4>
                        <div v-for="{ concern, said: [head] } in bugs" :key="concern.id" class="reviews__check" :data-check="concern.id">
                            <p class="reviews__text">{{ head }}</p>
                            <ReviewNext :next="concern.next_check" :about="task_text(concern.task)" :read_in="cites(concern.evidence)" />
                        </div>
                    </section>

                    <section v-for="{ kind, items } in others" :key="kind" class="reviews__part">
                        <h4 class="reviews__sub">{{ CONCERN_HEADS[kind] }} · {{ items.length }}</h4>
                        <details
                            v-for="{ concern, said: [head, rest] } in items"
                            :key="concern.id"
                            class="reviews__card"
                            :data-concern="concern.id"
                        >
                            <summary>
                                {{ head }} <span class="reviews__where">{{ concern.location }}</span>
                            </summary>
                            <div class="reviews__card-body">
                                <p v-if="rest" class="reviews__text">{{ rest }}</p>
                                <p class="reviews__text"><b>Impact</b> {{ concern.impact }}</p>
                                <p class="reviews__text"><b>Example</b> {{ concern.example }}</p>
                                <ReviewNext
                                    :next="concern.next_check"
                                    :about="task_text(concern.task)"
                                    :read_in="cites(concern.evidence)"
                                />
                            </div>
                        </details>
                    </section>

                    <template v-if="body">
                        <section class="reviews__part">
                            <h4 class="reviews__sub">CLAIMS CHECKED · {{ body.coverage.length }}</h4>
                            <details v-for="entry in body.coverage" :key="entry.task" class="reviews__claim" :data-task="entry.task">
                                <summary>
                                    <span class="reviews__mark" :class="`reviews__mark--${entry.verdict}`" aria-hidden="true">{{
                                        VERDICT_MARKS[entry.verdict]
                                    }}</span>
                                    <span
                                        ><strong>{{ VERDICT_WORDS[entry.verdict] }}</strong> · {{ task_text(entry.task) }}</span
                                    >
                                </summary>
                                <div class="reviews__card-body">
                                    <p class="reviews__text">{{ entry.checked }}</p>
                                    <p class="reviews__note">Read in: {{ cites(entry.evidence) }}</p>
                                </div>
                            </details>
                        </section>
                        <details v-if="body.omissions.length" class="reviews__fold reviews__left">
                            <summary>Not seen by the reviewer · {{ body.omissions.length }}</summary>
                            <p v-for="(item, i) in body.omissions" :key="i" class="reviews__text reviews__note">
                                {{ item.label }}: {{ OMISSION_WORDS[item.reason] }}
                            </p>
                        </details>
                        <details class="reviews__fold">
                            <summary>What it read · {{ body.evidence.length }}</summary>
                            <details v-for="item in body.evidence" :key="item.id" class="reviews__evidence">
                                <summary :title="item.digest">{{ item.id }} · {{ item.label }}</summary>
                                <p class="reviews__text">
                                    {{ item.excerpt ?? 'Its text was not kept. The digest still says what was read.' }}
                                </p>
                            </details>
                        </details>
                    </template>

                    <dl class="reviews__facts">
                        <dt>Session</dt>
                        <dd>
                            <button
                                v-if="session"
                                type="button"
                                class="reviews__source"
                                title="Select this session's row"
                                @click="emit('select', session)"
                            >
                                {{ label }}
                            </button>
                            <span v-else :title="review.target.lineage">{{ label }}</span>
                        </dd>
                        <dt>Asked for</dt>
                        <dd>
                            {{ when(review.requested_at) }} · {{ review.model
                            }}<template v-if="review.attempt > 1"> · attempt {{ review.attempt }}</template>
                        </dd>
                        <template v-if="review.ended_at !== null">
                            <dt>Used</dt>
                            <dd>{{ usage_text(review) }}</dd>
                        </template>
                    </dl>

                    <template v-if="review.ended_at !== null">
                        <div v-if="cannot_rerun(review)" class="reviews__acts">
                            <p class="reviews__note">{{ cannot_rerun(review) }}</p>
                            <button
                                v-if="review.freshness.state === 'stale' && session"
                                type="button"
                                class="rack-panel-action"
                                :disabled="disabled"
                                @click="emit('act', { do: 'open', lineage: review.target.lineage })"
                            >
                                REVIEW CURRENT WORK
                            </button>
                        </div>
                        <ReviewRun
                            v-else
                            :capability="capability"
                            label="RUN AGAIN"
                            :disabled="disabled"
                            hint="A new review of the same work. This one is kept."
                            @run="(model) => emit('act', { do: 'send', action: { action: 'rerun', id: review!.id, model } })"
                        />
                    </template>
                </div>
            </details>
        </template>
    </article>
</template>

<style scoped>
/* The answer. One colour for each way it can end, on it and on nothing larger. */
.reviews__verdict {
    --tone: var(--review-unsure);
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 2px 12px;
    padding: 10px 14px;
    border-left: 3px solid var(--tone);
    border-radius: 4px;
    background: color-mix(in srgb, var(--tone) 8%, transparent);
}
.reviews__verdict strong {
    color: var(--tone);
    font-size: 16px;
    font-weight: 600;
}
.reviews__verdict--good,
.reviews__mark--held {
    --tone: var(--review-good);
}
.reviews__verdict--bad,
.reviews__mark--refuted {
    --tone: var(--review-bad);
}
.reviews__mark--unproven {
    --tone: var(--review-unsure);
}
.reviews__bug {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
}
.reviews__bug + .reviews__bug {
    padding-top: 14px;
    border-top: 1px solid var(--review-line);
}
.reviews__label {
    display: flex;
    align-items: center;
    gap: 6px;
    margin: 10px 0 0;
    color: var(--rack-muted);
    font-size: 13.5px;
    font-weight: 600;
}
.reviews__label--bad {
    margin-top: 0;
    color: var(--review-bad);
}
.reviews__label svg {
    width: 16px;
    height: 16px;
    fill: currentColor;
}
.reviews__head-text {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
}
.reviews__example {
    box-sizing: border-box;
    width: 100%;
    padding: 8px 12px;
    border-radius: 4px;
    background: var(--rack-raised);
}
.reviews__go {
    margin-top: 12px;
}
.reviews__more {
    border-top: 1px solid var(--review-line);
}
.reviews__more > summary {
    padding: 10px 0;
    font-weight: 600;
}
.reviews__rest {
    display: flex;
    flex-direction: column;
    gap: 16px;
}
.reviews__part {
    display: flex;
    flex-direction: column;
    gap: 8px;
}
.reviews__check {
    padding-left: 12px;
    border-left: 2px solid var(--review-line);
}
.reviews__card {
    border: 1px solid var(--review-line);
    border-radius: 4px;
}
.reviews__card > summary {
    padding: 8px 12px;
}
.reviews__where {
    display: block;
    padding-left: 1.1em;
    color: var(--rack-muted);
    font-size: 13.5px;
}
.reviews__card-body {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 0 12px 10px calc(12px + 1.1em);
}
.reviews__claim > summary {
    display: flex;
    gap: 8px;
    padding: 2px 0;
    list-style: none;
}
.reviews__claim > summary::-webkit-details-marker {
    display: none;
}
.reviews__claim .reviews__card-body {
    padding: 2px 0 8px calc(1.1em + 8px);
}
.reviews__mark {
    flex: 0 0 1.1em;
    color: var(--tone);
    font-weight: 700;
    text-align: center;
}
.reviews__fold > :not(summary) {
    margin-left: 1.1em;
}
.reviews__facts {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 2px 12px;
    margin: 0;
    font-size: 13.5px;
}
.reviews__facts dt {
    color: var(--rack-muted);
}
.reviews__facts dd {
    margin: 0;
    overflow-wrap: anywhere;
}
.reviews__source {
    padding: 0;
    border: 0;
    background: transparent;
    color: var(--fui-accent);
    font: inherit;
    text-align: left;
    text-decoration: underline;
    cursor: pointer;
}
@media (pointer: coarse) {
    .reviews__source {
        min-height: 44px;
    }
}
</style>
