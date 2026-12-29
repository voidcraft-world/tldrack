<script setup lang="ts">
/**
 * REVIEWS, under FINDINGS: what of one session can be reviewed, the reviews there are, and one report read whole. It is a
 * section of the rack and not of a row, so a report outlives its session. When it reads, and what a press may send:
 * owned by `review-client.ts` — see the note there. What it says: owned by `review-view.ts`.
 *
 * EVERY VALUE IS TEXT. A report is whatever a model wrote about whatever a session wrote: interpolated, never bound as
 * HTML, never made an address, and a next check is words, never something to run.
 *
 * THE ANSWER FIRST. A report opens with what was found, in one line, then each concern by its own first sentence: a defect is open
 * and the rest folded, like all that says how the report was made. Nothing of a report is dropped: it is one press away.
 *
 * WHAT IS PICKED FOR THE OPERATOR: owned by `review-view.ts` `first_pick` — see the note there. Another choice of theirs holds
 * until they press REVIEW again. What is left out of the choice stands above START.
 *
 * NOTHING HERE STARTS WORK. A report selects no row, types into no pane and ticks nothing.
 */
import './rack-panel-action.css';
import { computed, nextTick, onMounted, ref, watch } from 'vue';

import {
    review_same_target,
    review_unsaved,
    type ReviewConcernKind,
    type ReviewModel,
    type ReviewStatus,
} from '@tldrack/schemas/reviews.ts';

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
    first_pick,
    freshness_text,
    head_and_rest,
    head_text,
    outcome_text,
    pull_text,
    save_text,
    scope_text,
    status_text,
    subject_text,
    tone_of,
    unread_text,
    unsaved_text,
    usage_text,
    verdict_of,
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
const targets = computed(() => source.value?.targets ?? []);
/** What START would send: the operator's choice for this press, else the first pick. Null until they choose, where there is none. */
const chosen = computed<OfferedTarget | null>(
    () =>
        targets.value.find((one) => target_key(one) === picked.value) ??
        (offer.value === null ? null : first_pick(offer.value, targets.value))
);
/** Each thing that can be reviewed, as its own line of the list. */
const choices = computed(() => {
    const now = offer.value;
    const branch = now === null || now.state === 'none' ? undefined : now.branch;
    return targets.value.map((one) => {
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
const left_out = computed(() => choices.value.find(({ one }) => one === chosen.value)?.left ?? []);
function start(model: ReviewModel): void {
    if (chosen.value === null || locked.value) return;
    emit('act', { do: 'send', action: { action: 'start', target: { ...chosen.value.target }, model } });
}

// ── the report ───────────────────────────────────────────────────────────────

const evidence = computed(() => new Map((report.value?.evidence ?? []).map((item) => [item.id, item.label])));
const cites = (ids: readonly string[]): string => ids.map((id) => `${id} ${evidence.value.get(id) ?? ''}`.trim()).join(' · ');
const verdict = computed(() => (review.value ? verdict_of(review.value) : null));
const VERDICT_MARKS = { held: '✓', refuted: '✗', unproven: '?' } as const;
const task_text = (id: string): string => report.value?.tasks.find((task) => task.id === id)?.text ?? id;
const concerns = computed(() =>
    KINDS.map((kind) => ({
        kind,
        items: (report.value?.concerns ?? [])
            .filter((concern) => concern.kind === kind)
            .map((concern) => ({ concern, said: head_and_rest(concern.description) })),
    })).filter(({ items }) => items.length > 0)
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
                    <h3 class="reviews__title" tabindex="-1">Review of {{ label_of(review) }}</h3>
                    <p class="reviews__note" :title="`${review.target.revision} · ${when(review.requested_at)}`">
                        {{ scope_text(review.target) }} · {{ ago(review.requested_at) }}
                    </p>
                    <div v-if="verdict" class="reviews__verdict" :class="`reviews__verdict--${tone_of(review)}`">
                        <strong>{{ verdict.head }}</strong>
                        <span>{{ verdict.more }}</span>
                    </div>
                    <ReviewLine v-else :review="review" :disabled="locked" reading @act="(command) => emit('act', command)" />
                    <p v-if="reading.status === 'failed'" class="reviews__note reviews__note--bad" role="status">
                        Could not reread it: {{ reading.error }}. Trying again.
                    </p>
                    <p v-if="freshness_text(review)" class="reviews__note reviews__note--warn">{{ freshness_text(review) }}</p>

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

                        <section v-for="{ kind, items } in concerns" :key="kind" class="reviews__part">
                            <h4 class="reviews__sub">{{ CONCERN_HEADS[kind] }} · {{ items.length }}</h4>
                            <details
                                v-for="{ concern, said: [head, rest] } in items"
                                :key="concern.id"
                                class="reviews__card"
                                :class="`reviews__card--${kind}`"
                                :data-concern="concern.id"
                                :open="kind === 'defect'"
                            >
                                <summary>
                                    <span class="reviews__head-text">{{ head }}</span>
                                    <span class="reviews__where">{{ concern.location }}</span>
                                </summary>
                                <div class="reviews__card-body">
                                    <p v-if="rest" class="reviews__text">{{ rest }}</p>
                                    <p class="reviews__text"><b>Impact</b> {{ concern.impact }}</p>
                                    <p class="reviews__text"><b>Example</b> {{ concern.example }}</p>
                                    <p class="reviews__text"><b>Check next</b> {{ concern.next_check }}</p>
                                    <p
                                        v-if="kind === 'defect'"
                                        class="reviews__note"
                                        :class="{ 'reviews__note--warn': !saved_as(concern.id) }"
                                    >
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
                                    <p class="reviews__note">About: {{ task_text(concern.task) }}</p>
                                    <p class="reviews__note">Read in: {{ cites(concern.evidence) }}</p>
                                </div>
                            </details>
                        </section>

                        <section class="reviews__part">
                            <h4 class="reviews__sub">CLAIMS CHECKED · {{ report.coverage.length }}</h4>
                            <details v-for="entry in report.coverage" :key="entry.task" class="reviews__claim" :data-task="entry.task">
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

                        <details v-if="report.omissions.length" class="reviews__fold reviews__left">
                            <summary>Not seen by the reviewer · {{ report.omissions.length }}</summary>
                            <p v-for="(item, i) in report.omissions" :key="i" class="reviews__text reviews__note">
                                {{ item.label }}: {{ OMISSION_WORDS[item.reason] }}
                            </p>
                        </details>
                        <details class="reviews__fold">
                            <summary>What it read · {{ report.evidence.length }}</summary>
                            <details v-for="item in report.evidence" :key="item.id" class="reviews__evidence">
                                <summary :title="item.digest">{{ item.id }} · {{ item.label }}</summary>
                                <p class="reviews__text">
                                    {{ item.excerpt ?? 'Its text was not kept. The digest still says what was read.' }}
                                </p>
                            </details>
                        </details>
                    </template>
                    <details class="reviews__fold reviews__made" :open="!report">
                        <summary>How it was made</summary>
                        <dl class="reviews__facts">
                            <dt>Session</dt>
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
                    </details>

                    <template v-if="review.ended_at !== null">
                        <div v-if="cannot_rerun(review)" class="reviews__again">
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
                        </div>
                        <details v-else class="reviews__fold reviews__again" :open="!report">
                            <summary>Run it again</summary>
                            <ReviewRun
                                :capability="reviews.capability"
                                label="RUN AGAIN"
                                :disabled="locked"
                                hint="A new review of the same work. This one is kept."
                                @run="(model) => emit('act', { do: 'send', action: { action: 'rerun', id: review!.id, model } })"
                            />
                        </details>
                    </template>
                </template>
            </article>

            <div v-else class="reviews__body">
                <article v-if="source" class="reviews__offer">
                    <h3 class="reviews__title" tabindex="-1">Review {{ source_label }}</h3>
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
                        <fieldset v-if="choices.length > 1 || (choices.length && !chosen)" class="reviews__choices">
                            <legend class="reviews__sub">WHAT TO REVIEW</legend>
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
                                    :disabled="locked"
                                    @change="picked = key"
                                />
                                <span :title="one.target.revision">
                                    {{ head }}
                                    <span v-if="more" class="reviews__note">{{ more }}</span>
                                </span>
                            </label>
                        </fieldset>
                        <p v-if="offer.pulls_unread" class="reviews__note">{{ unread_text(offer.pulls_unread) }}</p>
                        <p v-if="chosen && chosen.tasks !== null" class="reviews__scope reviews__note" :title="chosen.target.revision">
                            {{ scope_text(chosen.target) }} · {{ chosen.tasks }} {{ chosen.tasks === 1 ? 'claim' : 'claims' }} to check
                        </p>
                        <details v-if="left_out.length" class="reviews__fold reviews__left" :open="left_out.length <= 3">
                            <summary>Left out · {{ left_out.length }}</summary>
                            <p v-for="(item, i) in left_out" :key="i" class="reviews__text reviews__note">
                                {{ item.label }}: {{ OMISSION_WORDS[item.reason] }}
                            </p>
                        </details>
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
                            v-else-if="choices.length"
                            :capability="reviews.capability"
                            label="START REVIEW"
                            :disabled="locked || chosen === null"
                            :hint="chosen === null ? 'Choose what to review first.' : null"
                            @run="start"
                        />
                    </template>
                    <p v-if="offer && !choices.length && cannot_start(reviews.capability)" class="reviews__note reviews__note--warn">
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

                <h3 class="reviews__sub">{{ source ? 'ITS REVIEWS' : 'EVERY REVIEW' }}</h3>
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
                            <span
                                ><i class="reviews__dot" :class="`reviews__dot--${tone_of(row)}`" aria-hidden="true"></i
                                >{{ label_of(row) }} · {{ status_text(row, Date.now() / 1000) }}</span
                            >
                            <span class="reviews__note"
                                >{{ subject_text(row.target) }} · {{ ago(row.requested_at)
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
.reviews {
    --review-good: var(--color-accent-green, #93ffd4);
    --review-bad: var(--fui-bad, #ff7b72);
    --review-unsure: var(--fui-warn, #f8c146);
    --review-line: color-mix(in srgb, var(--rack-muted) 28%, transparent);
    display: flex;
    flex-direction: column;
    gap: 8px;
    font-size: 13.5px;
    line-height: 1.5;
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
.reviews__part {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
}
.reviews__body {
    gap: 12px;
    max-width: 88ch;
    padding: 0 6px 12px;
}
.reviews__offer {
    gap: 12px;
    padding-bottom: 14px;
    border-bottom: 1px solid var(--review-line);
}
.reviews__press {
    align-self: flex-start;
    min-height: 26px;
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
.reviews__title {
    margin: 0;
    font-size: 17px;
    font-weight: 600;
    line-height: 1.3;
    overflow-wrap: anywhere;
}
.reviews__title.reviews__note {
    font-size: 13.5px;
    font-weight: normal;
}
.reviews__title + .reviews__note {
    margin-top: -8px;
}
.reviews__sub {
    margin: 0;
    padding: 0;
    font-size: 11px;
    font-weight: normal;
    letter-spacing: 0.08em;
    color: var(--rack-muted);
}
.reviews__text {
    margin: 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
.reviews__text b {
    margin-right: 4px;
    font-weight: 600;
}
.reviews__note {
    margin: 0;
    font-size: 12.5px;
    color: var(--rack-muted);
    overflow-wrap: anywhere;
}
.reviews__note--warn {
    color: var(--review-unsure);
}
.reviews__note--bad {
    color: var(--review-bad);
}
/* The answer. One colour for each way it can end, on it and on nothing larger. */
.reviews__verdict {
    --tone: var(--review-unsure);
    display: flex;
    flex-direction: column;
    padding: 10px 14px;
    border-left: 3px solid var(--tone);
    border-radius: 4px;
    background: color-mix(in srgb, var(--tone) 10%, transparent);
}
.reviews__verdict strong {
    font-size: 16px;
    font-weight: 600;
    color: var(--tone);
}
.reviews__verdict--good,
.reviews__mark--held,
.reviews__dot--good {
    --tone: var(--review-good);
}
.reviews__verdict--bad,
.reviews__mark--refuted,
.reviews__dot--bad {
    --tone: var(--review-bad);
}
.reviews__mark--unproven,
.reviews__dot--unsure {
    --tone: var(--review-unsure);
}
.reviews summary {
    cursor: pointer;
    overflow-wrap: anywhere;
}
.reviews__card {
    border: 1px solid var(--review-line);
    border-radius: 4px;
}
.reviews__card > summary {
    padding: 8px 12px;
}
.reviews__card--defect {
    border-color: color-mix(in srgb, var(--review-bad) 55%, transparent);
}
.reviews__head-text {
    font-weight: 600;
}
.reviews__card--improvement .reviews__head-text {
    font-weight: normal;
}
.reviews__where {
    display: block;
    padding-left: 1.1em;
    font-size: 12.5px;
    color: var(--rack-muted);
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
    font-weight: 700;
    text-align: center;
    color: var(--tone);
}
.reviews__fold > summary {
    font-size: 12.5px;
    color: var(--rack-muted);
}
.reviews__fold[open] > summary {
    margin-bottom: 6px;
}
.reviews__fold > :not(summary) {
    margin-left: 1.1em;
}
.reviews__facts {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 2px 12px;
    margin: 0;
    font-size: 12.5px;
}
.reviews__facts dt {
    color: var(--rack-muted);
}
.reviews__facts dd {
    margin: 0;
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
    padding: 0 0 6px;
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
    border-color: var(--review-good);
    background: color-mix(in srgb, var(--review-good) 6%, transparent);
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
.reviews__list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
}
.reviews__list li + li {
    border-top: 1px solid var(--review-line);
}
.reviews__open,
.reviews__source {
    padding: 0;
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
    padding: 8px 0;
}
.reviews__open:hover {
    background: color-mix(in srgb, var(--rack-muted) 10%, transparent);
}
.reviews__open .reviews__note {
    padding-left: 18px;
}
.reviews__dot {
    display: inline-block;
    width: 8px;
    height: 8px;
    margin-right: 10px;
    border-radius: 50%;
    background: var(--tone, var(--rack-muted));
}
.reviews__source {
    color: var(--review-good);
    text-decoration: underline;
}
.reviews :focus-visible {
    outline: 1px solid var(--review-good);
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
    .reviews summary {
        min-height: 40px;
    }
}
</style>
