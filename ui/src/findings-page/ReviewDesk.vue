<script setup lang="ts">
/**
 * The reviews on FINDINGS: the list in the open strip, and one report or one offer in a dialog over the page. It is the only owner of
 * their client on this page (`agent-rack/review-client.ts`), mounted while the strip is open or something was asked for, so a page
 * that shows neither asks nothing of it. Which address asks for what: owned by `page-tabs.ts`.
 *
 * A DIALOG, so that the list of problems under it keeps its scroll, its ticks and what is being written there.
 *
 * AN ASK WAITS FOR THE CLIENT. An address is there before the client knows that the bridge has reviews, and a command sent before
 * that would open a panel on a bridge that has none. The dialog is there at once and says that it is reading.
 *
 * IT RESTS FOLDED. The newest page of statuses is what the client reads anyway. MORE opens the client's own list, and from then on
 * closing a report goes back to that list; else it folds.
 *
 * WHERE THE KEYBOARD GOES: into the title of what a press opened, and back to what was pressed, which a dialog does itself. A poll
 * never moves it.
 */
import '../agent-rack/rack-panel-action.css';
import './reviews.css';
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';

import { REVIEWS_PAGE_DEFAULT, type ReviewAuto, type ReviewStatus } from '@tldrack/schemas/reviews.ts';

import { focus_text, show_on_rack } from '../agent-rack/rack-focus-ask.ts';
import { create_review_owner, type ReviewsCommand } from '../agent-rack/review-client.ts';
import { cannot_start, outcome_text, type ReviewSources } from '../agent-rack/review-view.ts';
import { auto_state } from '../settings/auto-reviews-words.ts';
import type { ReviewAsk } from './page-tabs.ts';
import ReviewList from './ReviewList.vue';
import ReviewOffer from './ReviewOffer.vue';
import ReviewReport from './ReviewReport.vue';
import { pull_of_review, review_label, review_rows, rows_of_session } from './review-rows.ts';
import { base_url, use_late, use_live_rows, use_section } from './use-section.ts';

const props = defineProps<{
    /** The automatic reviews as last read: the pull request of each. Null on a bridge that has none. */
    auto: ReviewAuto | null;
    /** The strip is open, so the list is drawn. */
    listed: boolean;
    /** What was asked for, once for each `at`. `concern`: the bug of the report to show. */
    ask: { review: ReviewAsk; concern: string | null; at: number } | null;
    /** The problems are on this page. */
    has_findings: boolean;
}>();
/** `closed`: nothing is open over the page any more. `gone`: the bridge says that reviews are off. */
const emit = defineEmits<{ show_finding: [id: string]; closed: []; gone: [] }>();

const section = use_section(create_review_owner, () => emit('gone'));
const act = (command: ReviewsCommand): void => section.act(JSON.stringify(command));
const view = computed(() => section.view.value);
const panel = computed(() => view.value?.panel ?? null);
const sending = computed(() => view.value?.outcome?.status === 'sending');
const late = use_late();

const live = use_live_rows();
const sources = computed<ReviewSources | null>(
    () =>
        live.value &&
        Object.fromEntries(live.value.flatMap(({ session, label, lineage }) => (lineage ? [[lineage, { session, label }]] : [])))
);

// ── the list ─────────────────────────────────────────────────────────────────

/** MORE was pressed: the client's own list is open, and goes past the newest page. */
const deep = ref(false);
/** MORE was pressed before that list was read, so its next page is still owed. */
const owed = ref(false);
const own_list = computed(() => (deep.value && panel.value?.source === null ? panel.value.list : null));
const statuses = computed<readonly ReviewStatus[]>(() => {
    const recent = view.value?.recent ?? [];
    const older = own_list.value?.reviews ?? [];
    return [...new Map([...older, ...recent].map((review) => [review.id, review])).values()];
});
/** That list knows once it holds a page. Until then a full newest page says so, and MORE stays where it was pressed. */
const more = computed(() =>
    own_list.value?.reviews.length ? own_list.value.more : (view.value?.recent.length ?? 0) >= REVIEWS_PAGE_DEFAULT
);
function read_more(): void {
    deep.value = true;
    if (own_list.value?.status === 'ready') return act({ do: 'more' });
    owed.value = true;
    if (own_list.value === null) act({ do: 'open' });
}
watch(
    () => own_list.value?.status,
    (status) => {
        if (status !== 'ready' || !owed.value) return;
        owed.value = false;
        act({ do: 'more' });
    }
);

const now_ms = ref(Date.now());
const rows = computed(() =>
    review_rows({ auto: props.auto, reviews: statuses.value, more: more.value, sources: sources.value }, now_ms.value)
);
/** Why a press could start none. The strip says it itself of automatic ones that it holds. */
const cannot = computed(() => {
    if (!view.value || view.value.capability.status === 'loading' || (props.auto && auto_state(props.auto).held)) return null;
    return cannot_start(view.value.capability);
});
let clock: ReturnType<typeof setInterval> | undefined;
onMounted(() => (clock = setInterval(() => (now_ms.value = Date.now()), 1000)));
onBeforeUnmount(() => clearInterval(clock));

// ── the dialog ───────────────────────────────────────────────────────────────

const waiting = ref<typeof props.ask>(null);
const concern = ref<string | null>(null);
watch(
    () => props.ask,
    (ask) => {
        if (ask) waiting.value = ask;
    },
    { immediate: true }
);
watch(
    [waiting, () => view.value !== undefined],
    ([ask, ready]) => {
        if (!ask || !ready) return;
        concern.value = ask.concern;
        act(ask.review);
        waiting.value = null;
    },
    { immediate: true, flush: 'post' }
);

const source = computed(() => panel.value?.source ?? null);
const report = computed(() => panel.value?.report ?? null);
const open = computed(() => waiting.value !== null || report.value !== null || source.value !== null);
const source_label = computed(() => {
    if (source.value === null) return '';
    const { lineage } = source.value;
    const known = panel.value?.list.reviews[0];
    return sources.value?.[lineage]?.label ?? (known ? review_label(known, sources.value) : 'a closed session');
});
/** What the offered session has had reviewed: the client reads that list while its offer is open. */
const its_list = computed(() => (source.value === null ? null : (panel.value?.list ?? null)));
const its_rows = computed(() => rows_of_session(props.auto, its_list.value?.reviews ?? [], sources.value, now_ms.value));
const said = ref('');

const dialog = ref<HTMLDialogElement | null>(null);
watch(dialog, (now) => now?.showModal(), { flush: 'post' });
function read(id: string): void {
    concern.value = null;
    act({ do: 'read', id });
}
/** A selection dragged out of the sheet ends on the dialog too, and is no press beside it. */
let began_beside = false;
function press_began({ target }: Event): void {
    began_beside = target === dialog.value;
}
function press_beside(): void {
    if (began_beside) dialog.value?.close();
}
/** However it was closed: CLOSE, Escape, a press beside it, or OPEN FINDING. */
function on_close(): void {
    waiting.value = null;
    said.value = '';
    if (!deep.value) act({ do: 'fold' });
    else if (source.value) act({ do: 'open' });
    else act({ do: 'unread' });
    emit('closed');
}
function open_finding(id: string): void {
    dialog.value?.close();
    emit('show_finding', id);
}
async function select(session: string): Promise<void> {
    const name = live.value?.find((row) => row.session === session)?.label ?? session;
    said.value = '';
    said.value = focus_text(await show_on_rack(session, { base_url }), name);
}

const shown = computed(() =>
    report.value ? `report ${report.value.id}` : source.value ? `source ${source.value.asked}` : open.value ? 'asked' : ''
);
async function focus_on(selector: string): Promise<void> {
    await nextTick();
    const target = dialog.value?.querySelector<HTMLElement>(selector);
    target?.focus();
    target?.scrollIntoView?.({ block: 'nearest' });
}
watch(shown, (now) => now && void focus_on('.reviews__title'), { flush: 'post', immediate: true });
// The bug that was asked for, once its report is there, and once alone.
watch(
    () => (report.value?.report ? concern.value : null),
    (wanted) => {
        if (wanted === null) return;
        concern.value = null;
        void focus_on(`[data-concern="${CSS.escape(wanted)}"] .reviews__label`);
    },
    { flush: 'post' }
);
</script>

<template>
    <div class="review-desk">
        <template v-if="listed">
            <p v-if="cannot" class="review-desk__line review-desk__line--warn" role="status">{{ cannot }}</p>
            <p v-if="own_list?.status === 'failed'" class="review-desk__line review-desk__line--bad" role="status">
                Could not read reviews: {{ own_list.error }}. Trying again.
            </p>
            <p v-if="!view && !rows.length" class="review-desk__line" role="status">
                {{ late ? 'The bridge has not answered for its reviews. An older bridge does not have them.' : 'reading…' }}
            </p>
            <ReviewList
                v-else
                :rows="rows"
                :now_ms="now_ms"
                :more="more"
                :more_loading="owed || own_list?.more_loading"
                @read="read"
                @more="read_more"
            />
        </template>

        <dialog
            v-if="open"
            ref="dialog"
            class="reviews"
            aria-label="Review"
            @close="on_close"
            @pointerdown="press_began"
            @click.self="press_beside"
        >
            <div class="reviews__sheet">
                <div class="reviews__bar">
                    <button v-if="report && source" type="button" class="rack-panel-action" @click="act({ do: 'unread' })">← BACK</button>
                    <button type="button" class="reviews__close rack-panel-action" @click="dialog?.close()">CLOSE</button>
                </div>
                <p v-if="outcome_text(view?.outcome ?? null)" class="reviews__note reviews__note--warn" role="status">
                    {{ outcome_text(view?.outcome ?? null) }}
                </p>
                <p v-if="said" class="reviews__note" role="status">{{ said }}</p>
                <ReviewReport
                    v-if="view && report"
                    :key="report.id"
                    :report="report"
                    :capability="view.capability"
                    :sources="sources"
                    :pull="pull_of_review(auto, report.id)"
                    :has_findings="has_findings"
                    :disabled="sending"
                    @act="act"
                    @select="select"
                    @show_finding="open_finding"
                />
                <ReviewOffer
                    v-else-if="view && source"
                    :source="source"
                    :label="source_label"
                    :capability="view.capability"
                    :disabled="sending"
                    :reviews="its_rows"
                    :has_older="its_list?.more ?? false"
                    :reading_older="its_list?.more_loading ?? false"
                    :now_ms="now_ms"
                    @act="act"
                    @read="read"
                />
                <p v-else class="reviews__title reviews__note" tabindex="-1">
                    {{ late ? 'The bridge has not answered for its reviews. An older bridge does not have them.' : 'reading…' }}
                </p>
            </div>
        </dialog>
    </div>
</template>

<style scoped>
.review-desk__line {
    margin: 0;
    padding: 8px 16px;
    color: var(--rack-muted);
    font-size: 14px;
    overflow-wrap: anywhere;
}
.review-desk__line--warn {
    color: var(--review-unsure);
}
.review-desk__line--bad {
    color: var(--review-bad);
}
dialog {
    box-sizing: border-box;
    width: min(900px, calc(100vw - 24px));
    max-width: none;
    max-height: calc(100dvh - 48px);
    padding: 0;
    overflow: auto;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 50%, transparent);
    border-radius: 8px;
    background: var(--rack-surface);
    color: var(--rack-text);
}
dialog::backdrop {
    background: rgb(0 0 0 / 50%);
}
/* All of the dialog but its edge, so that a press on the dialog itself is one beside it. */
.reviews__sheet {
    padding: 0 20px 20px;
}
.reviews__bar {
    position: sticky;
    z-index: 1;
    top: 0;
    display: flex;
    gap: 8px;
    padding: 12px 0;
    background: var(--rack-surface);
}
.reviews__close {
    margin-left: auto;
}
.reviews__sheet > .reviews__note {
    margin-bottom: 10px;
}
@media (max-width: 720px) {
    dialog {
        width: 100vw;
        max-height: 100dvh;
        border-width: 0;
        border-radius: 0;
    }
    .reviews__sheet {
        padding: 0 12px 12px;
    }
}
</style>
