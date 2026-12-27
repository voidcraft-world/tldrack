<script setup lang="ts">
/**
 * REVIEWS, under FINDINGS: what of one session can be reviewed, the reviews there are, and one report read whole. It is a
 * section of the rack and not of a row, so a report outlives its session. When it reads, and what a press may send:
 * owned by `review-client.ts` — see the note there. What it says: owned by `review-view.ts`.
 *
 * EVERY VALUE IS TEXT. A report is whatever a model wrote about whatever a session wrote: interpolated, never bound as
 * HTML, never made an address, and a next check is words, never something to run.
 *
 * WHAT IS PICKED FOR THE OPERATOR. The branch, where the session has one: it is all of the work, and what would be sent and
 * left out of it stands above START. Their pick of the last turn instead holds until they press REVIEW again. When only
 * parts of a turn can be reviewed, none is chosen until they choose one, and START waits for it.
 *
 * NOTHING HERE STARTS WORK. A report selects no row, types into no pane and ticks nothing.
 */
import './rack-panel-action.css';
import { computed, nextTick, onMounted, ref, watch } from 'vue';

import { review_unsaved, type ReviewConcernKind, type ReviewModel, type ReviewStatus } from '@tldrack/schemas/reviews.ts';

import { closed_ago } from './ago.ts';
// Types only: owned by `shared-memory-client.ts` — see OFF THE FIRST PAINT there.
import type { OfferedTarget, ReviewsCommand, ReviewsView } from './review-client.ts';
import ReviewLine from './ReviewLine.vue';
import ReviewRun from './ReviewRun.vue';
import {
    CONCERN_HEADS,
    NARROW_WORDS,
    OFFER_NONE_WORDS,
    OMISSION_WORDS,
    VERDICT_WORDS,
    branch_text,
    cannot_rerun,
    cannot_start,
    freshness_text,
    head_text,
    outcome_text,
    save_text,
    scope_text,
    status_text,
    unsaved_text,
    usage_text,
    type ReviewSources,
} from './review-view.ts';
import SectionHead from './SectionHead.vue';

const props = defineProps<{
    reviews: ReviewsView;
    /** The live rows, by lineage. */
    sources: ReviewSources;
    /** FINDINGS is on this page, so a saved defect can be opened there. */
    has_findings?: boolean;
    disabled?: boolean;
    /** Drawn on a page of its own, always open: owned by `SectionHead.vue` — see the note there. */
    always_open?: boolean;
}>();
const emit = defineEmits<{ act: [command: ReviewsCommand]; select: [session: string]; show_finding: [id: string] }>();

const KINDS: readonly ReviewConcernKind[] = ['defect', 'missing_proof', 'improvement'];

const panel = computed(() => props.reviews.panel);
const source = computed(() => panel.value?.source ?? null);
const reading = computed(() => panel.value?.report ?? null);
const review = computed(() => reading.value?.review ?? null);
const report = computed(() => reading.value?.report ?? null);
const sending = computed(() => props.reviews.outcome?.status === 'sending');
const locked = computed(() => props.disabled || sending.value);
const said = computed(() => outcome_text(props.reviews.outcome));

const when = (at: number): string => new Date(at * 1000).toLocaleString();
const ago = (at: number): string => closed_ago(at, Date.now());
/** Its live row's name, else the one it had when it was reviewed. */
const label_of = ({ target, label }: ReviewStatus): string => props.sources[target.lineage]?.label ?? `${label} (closed)`;
const source_label = computed(() => {
    if (source.value === null) return '';
    const known = panel.value?.list.reviews[0];
    return props.sources[source.value.lineage]?.label ?? (known ? label_of(known) : 'a closed session');
});

// ── the offer ────────────────────────────────────────────────────────────────

/** One target of one press: a choice made for an older offer does not carry over to the next. */
const target_key = ({ target }: OfferedTarget): string => [source.value?.asked, target.turn, target.scope, target.revision].join(' ');
const picked = ref<string | null>(null);
const offer = computed(() => source.value?.offer ?? null);
const branch = computed(() => (offer.value === null || offer.value.state === 'none' ? null : (offer.value.branch ?? null)));
/** The press for which the operator chose the last turn, not the branch. */
const turn_for = ref<number | null>(null);
const of_turn = computed(() => branch.value === null || turn_for.value === source.value?.asked);
const turn_targets = computed(() => (source.value?.targets ?? []).filter(({ target }) => target.scope !== 'branch'));
/** What START would send: the branch, the whole turn, or the part of it the operator chose. Null until they do. */
const chosen = computed<OfferedTarget | null>(() => {
    if (!of_turn.value) return source.value?.targets.find(({ target }) => target.scope === 'branch') ?? null;
    const targets = turn_targets.value;
    return offer.value?.state === 'ready' ? (targets[0] ?? null) : (targets.find((one) => target_key(one) === picked.value) ?? null);
});
function start(model: ReviewModel): void {
    if (chosen.value === null || locked.value) return;
    emit('act', { do: 'send', action: { action: 'start', target: { ...chosen.value.target }, model } });
}

// ── the report ───────────────────────────────────────────────────────────────

const evidence = computed(() => new Map((report.value?.evidence ?? []).map((item) => [item.id, item.label])));
const cites = (ids: readonly string[]): string => ids.map((id) => `${id} ${evidence.value.get(id) ?? ''}`.trim()).join(' · ');
const task_text = (id: string): string => report.value?.tasks.find((task) => task.id === id)?.text ?? id;
const concerns = computed(() =>
    KINDS.map((kind) => ({ kind, items: (report.value?.concerns ?? []).filter((concern) => concern.kind === kind) })).filter(
        ({ items }) => items.length > 0
    )
);
const save_of = (concern: string) => review.value?.saves.find((save) => save.concern === concern);
const saved_as = (concern: string): string | null => {
    const save = save_of(concern);
    return save?.state === 'saved' ? save.finding : null;
};
const unsaved = computed(() => (review.value ? unsaved_text(review.value) : null));

// ── where the keyboard goes ──────────────────────────────────────────────────
// To what a press opened, which can be a screen away from the row it was pressed on. A poll never moves it.

const root = ref<HTMLElement | null>(null);
async function focus_on(selector: string): Promise<void> {
    await nextTick();
    const target = root.value?.querySelector<HTMLElement>(selector) ?? root.value?.querySelector<HTMLElement>('.reviews__head');
    target?.focus();
    target?.scrollIntoView?.({ block: 'nearest' });
}
const shown = computed(() => (reading.value ? `report ${reading.value.id}` : source.value ? `source ${source.value.asked}` : ''));
let left: string | null = null;
watch(shown, (now) => {
    const row = left;
    left = null;
    if (now) void focus_on(row && !reading.value ? `[data-review="${row}"]` : '.reviews__title');
    else if (panel.value && row) void focus_on(`[data-review="${row}"]`);
});
onMounted(() => {
    if (shown.value) void focus_on('.reviews__title');
});
function leave(id: string): void {
    left = id;
    emit('act', { do: 'unread' });
}
</script>

<template>
    <section ref="root" class="reviews" @click.stop @contextmenu.stop>
        <SectionHead
            class="reviews__head"
            name="REVIEWS"
            :facts="head_text(reviews)"
            :open="panel !== null"
            :disabled="disabled"
            :title="panel ? 'Hide reviews' : 'Show work that a second model challenged, closed sessions included'"
            :always_open="always_open"
            @toggle="emit('act', { do: panel ? 'fold' : 'open' })"
        />
        <template v-if="panel">
            <p v-if="said" class="reviews__note reviews__note--warn" role="status">{{ said }}</p>

            <article v-if="reading" class="reviews__body">
                <button type="button" class="reviews__press rack-panel-action" :disabled="disabled" @click="leave(reading.id)">
                    ← BACK
                </button>
                <p v-if="reading.status === 'gone'" class="reviews__title reviews__note" tabindex="-1">This review is not in the store.</p>
                <p v-else-if="!review" class="reviews__title reviews__note" tabindex="-1">
                    {{ reading.status === 'failed' ? `Could not read it: ${reading.error}. Trying again.` : 'reading…' }}
                </p>
                <template v-else>
                    <h3 class="reviews__title" tabindex="-1">Adversarial review of {{ label_of(review) }}</h3>
                    <ReviewLine :review="review" :disabled="locked" reading @act="(command) => emit('act', command)" />
                    <p v-if="reading.status === 'failed'" class="reviews__note reviews__note--bad" role="status">
                        Could not reread it: {{ reading.error }}. Trying again.
                    </p>
                    <p v-if="freshness_text(review)" class="reviews__note reviews__note--warn">{{ freshness_text(review) }}</p>
                    <dl class="reviews__facts">
                        <dt>SESSION</dt>
                        <dd>
                            <button
                                v-if="sources[review.target.lineage]"
                                type="button"
                                class="reviews__source"
                                :disabled="disabled"
                                title="Select this session's row"
                                @click="emit('select', sources[review.target.lineage]!.session)"
                            >
                                {{ label_of(review) }}
                            </button>
                            <span v-else :title="review.target.lineage">{{ label_of(review) }}</span>
                        </dd>
                        <dt>REVIEWED</dt>
                        <dd :title="review.target.revision">{{ scope_text(review.target) }}</dd>
                        <dt>ASKED FOR</dt>
                        <dd :title="when(review.requested_at)">
                            {{ ago(review.requested_at) }} · {{ review.model
                            }}<template v-if="review.attempt > 1"> · attempt {{ review.attempt }}</template>
                        </dd>
                        <template v-if="review.ended_at !== null">
                            <dt>USED</dt>
                            <dd>{{ usage_text(review) }}</dd>
                        </template>
                    </dl>

                    <p v-if="review.counts && !report" class="reviews__note">reading its report…</p>
                    <p v-else-if="review.ended_at !== null && !report" class="reviews__note">It ended without a report.</p>
                    <template v-if="report">
                        <div v-if="unsaved" class="reviews__unsaved">
                            <span class="reviews__note reviews__note--warn">{{ unsaved }}. This report keeps them either way.</span>
                            <button
                                type="button"
                                class="reviews__press rack-panel-action"
                                data-act="retry_save"
                                :disabled="locked"
                                title="Save them to FINDINGS. The reviewer is not run again"
                                @click="emit('act', { do: 'send', action: { action: 'retry_save', id: review.id } })"
                            >
                                SAVE {{ review_unsaved(review).length }} AGAIN
                            </button>
                        </div>

                        <template v-for="{ kind, items } in concerns" :key="kind">
                            <h4 class="reviews__sub">{{ CONCERN_HEADS[kind] }} · {{ items.length }}</h4>
                            <div v-for="concern in items" :key="concern.id" class="reviews__item" :data-concern="concern.id">
                                <p class="reviews__text">{{ concern.description }}</p>
                                <p v-if="kind === 'defect'" class="reviews__note" :class="{ 'reviews__note--warn': !saved_as(concern.id) }">
                                    {{ save_text(save_of(concern.id)) }}
                                    <button
                                        v-if="has_findings && saved_as(concern.id)"
                                        type="button"
                                        class="reviews__press rack-panel-action"
                                        :disabled="disabled"
                                        @click="emit('show_finding', saved_as(concern.id)!)"
                                    >
                                        OPEN FINDING
                                    </button>
                                </p>
                                <dl class="reviews__facts">
                                    <dt>WHERE</dt>
                                    <dd class="reviews__text">{{ concern.location }}</dd>
                                    <dt>IMPACT</dt>
                                    <dd class="reviews__text">{{ concern.impact }}</dd>
                                    <dt>EXAMPLE</dt>
                                    <dd class="reviews__text">{{ concern.example }}</dd>
                                    <dt>NEXT CHECK</dt>
                                    <dd class="reviews__text">{{ concern.next_check }}</dd>
                                    <dt>CLAIM</dt>
                                    <dd>{{ task_text(concern.task) }}</dd>
                                    <dt>READ IN</dt>
                                    <dd>{{ cites(concern.evidence) }}</dd>
                                </dl>
                            </div>
                        </template>

                        <h4 class="reviews__sub">CLAIMS CHECKED · {{ report.coverage.length }}</h4>
                        <div v-for="entry in report.coverage" :key="entry.task" class="reviews__item" :data-task="entry.task">
                            <p class="reviews__text">
                                <strong :class="`reviews__verdict--${entry.verdict}`">{{ VERDICT_WORDS[entry.verdict] }}</strong> ·
                                {{ task_text(entry.task) }}
                            </p>
                            <p class="reviews__text reviews__note">{{ entry.checked }}</p>
                            <p class="reviews__note">Read in: {{ cites(entry.evidence) }}</p>
                        </div>

                        <template v-if="report.omissions.length">
                            <h4 class="reviews__sub">NOT SEEN BY THE REVIEWER · {{ report.omissions.length }}</h4>
                            <p v-for="(item, i) in report.omissions" :key="i" class="reviews__text reviews__note">
                                {{ item.label }}: {{ OMISSION_WORDS[item.reason] }}
                            </p>
                        </template>

                        <h4 class="reviews__sub">EVIDENCE · {{ report.evidence.length }}</h4>
                        <details v-for="item in report.evidence" :key="item.id" class="reviews__evidence">
                            <summary :title="item.digest">{{ item.id }} · {{ item.label }}</summary>
                            <p class="reviews__text">{{ item.excerpt ?? 'Its text was not kept. The digest still says what was read.' }}</p>
                        </details>
                    </template>

                    <template v-if="review.ended_at !== null">
                        <h4 class="reviews__sub">RUN IT AGAIN</h4>
                        <template v-if="cannot_rerun(review)">
                            <p class="reviews__note">{{ cannot_rerun(review) }}</p>
                            <button
                                v-if="review.freshness.state === 'stale' && sources[review.target.lineage]"
                                type="button"
                                class="reviews__press rack-panel-action"
                                :disabled="disabled"
                                @click="emit('act', { do: 'open', lineage: review.target.lineage })"
                            >
                                REVIEW CURRENT WORK
                            </button>
                        </template>
                        <ReviewRun
                            v-else
                            :capability="reviews.capability"
                            label="RUN AGAIN"
                            :disabled="locked"
                            hint="A new review of the same work. This one is kept."
                            @run="(model) => emit('act', { do: 'send', action: { action: 'rerun', id: review!.id, model } })"
                        />
                    </template>
                </template>
            </article>

            <div v-else class="reviews__body">
                <article v-if="source" class="reviews__offer">
                    <h3 class="reviews__title" tabindex="-1">Adversarial review of {{ source_label }}</h3>
                    <p class="reviews__note">
                        A second model reads the session’s work and tries to prove its claims wrong. It returns a report: it changes no file
                        and types into no terminal.
                    </p>
                    <p v-if="source.status === 'loading'" class="reviews__note">reading what can be reviewed…</p>
                    <p v-else-if="source.status === 'failed'" class="reviews__note reviews__note--bad" role="status">
                        Could not read what can be reviewed: {{ source.error }}. Trying again.
                    </p>
                    <template v-if="offer">
                        <p v-if="offer.state === 'none'" class="reviews__note reviews__note--warn" role="status">
                            {{ OFFER_NONE_WORDS[offer.reason] }}
                        </p>
                        <fieldset v-if="branch" class="reviews__choices">
                            <legend>What START sends:</legend>
                            <label class="reviews__choice">
                                <input type="radio" name="review-over" :checked="!of_turn" :disabled="locked" @change="turn_for = null" />
                                <span :title="branch.target.revision">
                                    The whole branch
                                    <span class="reviews__note"
                                        >{{ branch_text(branch) }}, checked against what you asked for in this conversation.</span
                                    >
                                </span>
                            </label>
                            <label class="reviews__choice">
                                <input
                                    type="radio"
                                    name="review-over"
                                    :checked="of_turn"
                                    :disabled="locked"
                                    @change="turn_for = source.asked"
                                />
                                <span>Only the last turn</span>
                            </label>
                        </fieldset>
                        <p v-if="chosen && chosen.tasks !== null" class="reviews__scope" :title="chosen.target.revision">
                            SCOPE · {{ scope_text(chosen.target) }} · {{ chosen.tasks }} {{ chosen.tasks === 1 ? 'claim' : 'claims' }} to
                            check
                        </p>
                        <template v-if="branch && !of_turn">
                            <p v-if="!branch.leaves_out.length" class="reviews__note">Nothing is left out.</p>
                            <details v-else class="reviews__evidence reviews__left" :open="branch.leaves_out.length <= 6">
                                <summary>Left out · {{ branch.leaves_out.length }}</summary>
                                <p v-for="(item, i) in branch.leaves_out" :key="i" class="reviews__text reviews__note">
                                    {{ item.label }}: {{ OMISSION_WORDS[item.reason] }}
                                </p>
                            </details>
                        </template>
                        <fieldset v-if="offer.state === 'narrow' && of_turn" class="reviews__choices">
                            <legend>{{ NARROW_WORDS[offer.why] }} Choose a part, or none:</legend>
                            <label v-for="one in turn_targets" :key="target_key(one)" class="reviews__choice">
                                <input v-model="picked" type="radio" name="review-scope" :value="target_key(one)" :disabled="locked" />
                                <span :title="one.target.revision">
                                    {{ scope_text(one.target) }}
                                    <span class="reviews__note">Includes: {{ one.includes }}. Leaves out: {{ one.leaves_out }}.</span>
                                </span>
                            </label>
                        </fieldset>
                        <template v-if="chosen?.latest">
                            <p class="reviews__note">This work already has a review.</p>
                            <ReviewLine
                                v-if="chosen.review"
                                :review="chosen.review"
                                :disabled="locked"
                                @act="(command) => emit('act', command)"
                            />
                            <p v-else class="reviews__note">reading it…</p>
                        </template>
                        <ReviewRun
                            v-else-if="offer.state !== 'none'"
                            :capability="reviews.capability"
                            label="START REVIEW"
                            :disabled="locked || chosen === null"
                            :hint="chosen === null ? 'Choose a part first.' : null"
                            @run="start"
                        />
                    </template>
                    <p v-if="offer?.state === 'none' && cannot_start(reviews.capability)" class="reviews__note reviews__note--warn">
                        {{ cannot_start(reviews.capability) }}
                    </p>
                    <div class="reviews__acts">
                        <button
                            type="button"
                            class="reviews__press rack-panel-action"
                            :disabled="disabled || source.status === 'loading'"
                            @click="emit('act', { do: 'open', lineage: source.lineage })"
                        >
                            CHECK AGAIN
                        </button>
                        <button
                            type="button"
                            class="reviews__press rack-panel-action"
                            :disabled="disabled"
                            @click="emit('act', { do: 'open' })"
                        >
                            EVERY SESSION
                        </button>
                    </div>
                </article>
                <p v-else-if="cannot_start(reviews.capability)" class="reviews__note reviews__note--warn" role="status">
                    {{ cannot_start(reviews.capability) }}
                </p>

                <h4 class="reviews__sub">{{ source ? 'ITS REVIEWS' : 'EVERY REVIEW' }}</h4>
                <p v-if="panel.list.status === 'loading'" class="reviews__note">reading…</p>
                <p v-else-if="panel.list.status === 'failed'" class="reviews__note reviews__note--bad" role="status">
                    Could not read reviews: {{ panel.list.error }}. Trying again.
                </p>
                <p v-else-if="!panel.list.reviews.length" class="reviews__note">
                    None yet.<template v-if="!source">
                        Start one with REVIEW on a finished session’s row{{ always_open ? ' in the rack' : '' }}.</template
                    >
                </p>
                <ul v-if="panel.list.reviews.length" class="reviews__list">
                    <li v-for="row in panel.list.reviews" :key="row.id">
                        <button
                            type="button"
                            class="reviews__open"
                            :data-review="row.id"
                            :disabled="disabled"
                            @click="emit('act', { do: 'read', id: row.id })"
                        >
                            <span>{{ label_of(row) }} · {{ status_text(row, Date.now() / 1000) }}</span>
                            <span class="reviews__note"
                                >{{ scope_text(row.target) }} · {{ ago(row.requested_at)
                                }}<template v-if="row.freshness.state === 'stale'"> · out of date</template
                                ><template v-if="unsaved_text(row)"> · {{ unsaved_text(row) }}</template></span
                            >
                        </button>
                    </li>
                </ul>
                <button
                    v-if="panel.list.more"
                    type="button"
                    class="reviews__press rack-panel-action"
                    :disabled="disabled || panel.list.more_loading"
                    title="Read the next, older page"
                    @click="emit('act', { do: 'more' })"
                >
                    {{ panel.list.more_loading ? 'READING…' : 'MORE' }}
                </button>
            </div>
        </template>
    </section>
</template>

<style scoped>
/* Its limit and its scroll are the band's: owned by `section-band.ts` — see the note there. */
.reviews {
    display: flex;
    flex-direction: column;
    gap: 6px;
    font-size: 12.5px;
    /* Its top rule and the head's bottom rule: owned by AgentRackComponent.vue — see ONE RULE PER BOUNDARY there. */
}
/* `.reviews__head`'s look: owned by AgentRackComponent.vue — see the DEVICES head there. */
.reviews > .reviews__head {
    position: sticky;
    top: 0;
    z-index: 1;
    flex: 0 0 auto;
    background: var(--rack-surface);
}
.reviews > .reviews__note {
    padding: 0 6px;
}
.reviews__body,
.reviews__offer,
.reviews__item {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 6px;
}
.reviews__body {
    padding: 0 6px 6px;
}
.reviews__offer,
.reviews__item {
    padding-bottom: 6px;
    border-bottom: 1px solid var(--rack-raised);
}
.reviews__item {
    gap: 2px;
}
.reviews__press {
    align-self: flex-start;
    min-height: 24px;
}
.reviews__press:disabled {
    cursor: not-allowed;
    opacity: 0.45;
}
.reviews__acts,
.reviews__unsaved {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 8px;
}
.reviews__title,
.reviews__sub {
    margin: 0;
    font-size: 12.5px;
    font-weight: 600;
    overflow-wrap: anywhere;
}
.reviews__sub,
.reviews__facts dt {
    font-size: 10.5px;
    font-weight: normal;
    letter-spacing: 0.08em;
    color: var(--rack-muted);
}
.reviews__scope,
.reviews__text {
    margin: 0;
    overflow-wrap: anywhere;
}
.reviews__text {
    white-space: pre-wrap;
}
.reviews__note {
    margin: 0;
    font-size: 11.5px;
    color: var(--rack-muted);
    overflow-wrap: anywhere;
}
.reviews__note--warn,
.reviews__verdict--unproven {
    color: var(--fui-warn, #f8c146);
}
.reviews__note--bad,
.reviews__verdict--refuted {
    color: var(--fui-bad, #ff7b72);
}
.reviews__verdict--held {
    color: var(--color-accent-green, #93ffd4);
}
.reviews__facts {
    margin: 0;
}
.reviews__facts dd {
    margin: 0 0 4px;
    overflow-wrap: anywhere;
}
.reviews__choices {
    margin: 0;
    padding: 0;
    border: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
}
.reviews__choices legend {
    padding: 0 0 4px;
}
.reviews__choice {
    display: flex;
    gap: 6px;
    align-items: flex-start;
    cursor: pointer;
}
.reviews__choice .reviews__note {
    display: block;
}
.reviews__list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
}
.reviews__open,
.reviews__source {
    padding: 2px 0;
    background: transparent;
    border: 0;
    color: inherit;
    font: inherit;
    text-align: left;
    overflow-wrap: anywhere;
    cursor: pointer;
}
.reviews__open {
    display: flex;
    flex-direction: column;
    width: 100%;
}
.reviews__source {
    color: var(--color-accent-green, #93ffd4);
    text-decoration: underline;
}
.reviews__evidence summary {
    cursor: pointer;
    overflow-wrap: anywhere;
}
.reviews :focus-visible {
    outline: 1px solid var(--color-accent-green, #93ffd4);
    outline-offset: 1px;
}
/* The band scrolls, so an outline outside a full-width control is cut. */
.reviews__head:focus-visible,
.reviews__open:focus-visible {
    outline-offset: -1px;
}
@media (pointer: coarse) {
    .reviews__press,
    .reviews__open,
    .reviews__source,
    .reviews__choice,
    .reviews__evidence summary {
        min-height: 40px;
    }
}
</style>
