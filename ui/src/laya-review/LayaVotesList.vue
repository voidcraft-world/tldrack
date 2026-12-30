<template>
    <section ref="root_el" class="kl" aria-label="Turns where the models disagree">
        <!-- The ONE live region, never behind a v-if or a Teleport, so a change inside it is announced. -->
        <p class="lr-sr" role="status" aria-live="polite">{{ status_line?.text ?? '' }}</p>
        <div class="lr-stats">
            <span
                v-if="rows.length"
                class="lr-fig kl-counts"
                title="The turns listed here. The ≠ count leaves out the few where all agree"
                >{{ graded_text(rows) }}</span
            >
            <!-- One line, to keep the top short: EXPLAIN has the others. -->
            <span v-if="scored[0]" class="lr-fig kl-score" :title="scored[0].title">{{ scored[0].text }}</span>
            <span v-else-if="loaded" class="kl-none" title="It counts the disagreements you grade">{{ no_score_text(score) }}</span>
            <span class="lr-grow"></span>
            <button type="button" class="board-btn" :disabled="loading || in_flight" title="Ask for the newest turns" @click="void load()">
                <span class="fui-corner tl"></span><span class="fui-corner br"></span>RELOAD
            </button>
            <LayaUndoButton
                v-if="!pinned_bar || !open_row"
                :disabled="in_flight || undo_stack.length === 0"
                title="Take back this list’s last answer"
                @undo="undo"
            />
        </div>
        <ul v-if="explain && rows.length" class="lr-explain">
            <li>
                Each turn shows whether each model gave it a ✅. Your grade says who was right: DONE and READ make a ✅ right, RUNNING and
                NEEDS YOU make “not ✅” right, SKIP counts for nobody. A few turns where all agree are mixed in, because all can be wrong.
            </li>
            <li v-for="line in scored" :key="line.text">{{ line.text }}. {{ line.title }}</li>
        </ul>

        <LayaDownState v-if="down" :down="down" @retry="load" />
        <div v-else-if="loading && !rows.length" class="fui-techtext lr-loading" role="status">ASKING THE BRIDGE…</div>
        <PanelDownState v-else-if="!rows.length" :head="empty.head">
            <template #why>{{ empty.why }}</template>
        </PanelDownState>

        <div v-else ref="list_el" class="kl-parts" :style="room ? { paddingBottom: `${room}px` } : undefined">
            <section v-for="part in parts" :key="part.id" class="kl-part" :aria-label="part.head ?? undefined">
                <h2 v-if="part.head" class="kl-head">{{ part.head }}</h2>
                <p v-if="part.note" class="kl-note">{{ part.note }}</p>
                <ol class="kl-list">
                    <li
                        v-for="row in part.rows"
                        :key="row.decision_id"
                        class="kl-turn"
                        :data-id="row.decision_id"
                        :class="{ 'kl-turn--open': row === open_row }"
                        :aria-current="row === open_row ? 'step' : undefined"
                    >
                        <!-- One button in both states, never disabled: a grade on its way must not take the focus off it. -->
                        <button
                            type="button"
                            class="kl-row"
                            :class="{ 'kl-row--graded': grade_text(row) }"
                            :data-verdict="operator_verdict(row)"
                            :aria-expanded="row === open_row"
                            :aria-controls="row === open_row ? `${uid}-turn` : undefined"
                            @click="void press(row)"
                        >
                            <span class="kl-row__chevron" aria-hidden="true">›</span>
                            <span class="kl-row__text">{{ turn_excerpt(row, turn_of(row)) }}</span>
                            <span class="kl-row__state">
                                <span v-if="note?.key === row.key && note.busy" class="kl-chip kl-chip--busy">{{ note.text }}</span>
                                <template v-else-if="grade_text(row)">
                                    <span class="kl-chip">{{ grade_text(row) }}</span>
                                    <span class="kl-row__right">{{ vote_result(row) }}</span>
                                </template>
                                <span v-else class="kl-row__todo">To grade</span>
                            </span>
                            <span class="kl-row__meta">
                                <span v-for="a in all_answers(row, voters)" :key="a.who" :title="a.title">{{ a.who }} {{ a.text }}</span>
                                <span :title="row.at">{{ [row.subject, age_text(row.at, now)].filter(Boolean).join(' · ') }}</span>
                            </span>
                            <span v-if="note?.key === row.key && !note.busy" class="kl-row__failed">{{ note.text }}</span>
                        </button>
                        <div v-if="row === open_row" :id="`${uid}-turn`" class="kl-body">
                            <div class="lr-turn__body lr-turn__body--open">
                                <div class="lr-turn__main">
                                    <LayaConversation
                                        :text="row.text"
                                        :read="row.read ?? null"
                                        :at="row.at"
                                        :open="true"
                                        :turn="turn_of(row) ?? (joining ? undefined : null)"
                                        :joining="joining && !turn_of(row)"
                                        :now="now"
                                    />
                                </div>
                                <!-- At phone width the grades ride the page's bottom bar, as RECENT's do. -->
                                <Teleport :to="bar_el ?? 'body'" :disabled="!pinned_bar || !bar_el" defer>
                                    <div class="lr-grades" role="group" aria-label="Grade this turn">
                                        <LayaUndoButton
                                            v-if="pinned_bar"
                                            :disabled="in_flight || undo_stack.length === 0"
                                            title="Take back this list’s last answer"
                                            @undo="undo"
                                        />
                                        <LayaGradeButtons
                                            :row="row"
                                            :disabled="in_flight"
                                            :explain="explain"
                                            @grade="(verdict) => press_grade(row, verdict)"
                                        />
                                        <div
                                            class="lr-status"
                                            :class="{ 'lr-status--bad': status_line && !status_line.ok }"
                                            aria-hidden="true"
                                        >
                                            {{ status_line?.text ?? '' }}
                                        </div>
                                    </div>
                                </Teleport>
                            </div>
                        </div>
                    </li>
                </ol>
            </section>
        </div>
        <p v-if="total > rows.length && rows.length" class="lr-explain">
            The newest {{ rows.length }} of {{ total }}. Grade these, then RELOAD for the rest.
        </p>
        <div ref="bar_el" class="lr-gradebar" :class="{ 'lr-gradebar--on': pinned_bar && !!open_row }"></div>
    </section>
</template>

<script setup lang="ts">
/**
 * The REVIEW page's MODELS DISAGREE view: the turns where Laya, Kev and Opus differ on the ✅, a few where they agree among
 * them, each graded like any other card, and the running score. The words, the parts and the cursor: `votes-model.ts`; the grade and its
 * undo: `row-grading.ts`; the wire: `decide/laya-review-client.ts`. The rows keep their places while the operator grades (the
 * bridge lists answered turns last, so a re-read would move them): only the score is read again, from the bridge that owns it.
 *
 * ONE TURN IS OPEN, OR NONE. A turn's header is one button that opens it and closes it, and it stays where it was pressed
 * (`keep_place`). With none open there is no grade bar and no grade key, J and K go on from the turn the operator was last at
 * (`cursor_id`), and nothing but the operator opens one: no re-read and no undo.
 *
 * THE HEADER SAYS WHAT CAME OF A PRESS: on its way, taken, or refused and why. A grade is drawn as its answer lands, and the
 * turn graded stays in sight as the next one opens under it. Where the next one is too far away for that, it waits a moment.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue';
import type { HistoryThreads, HistoryTurn } from '@tldrack/schemas/agent-history.ts';
import { VOTES_LIST_DEFAULT, type VotesRow, type VotesScore } from '@tldrack/schemas/laya-review.ts';

import { load_votes_list } from '../decide/laya-review-client.ts';
import { local_access_state } from '../engine/terminal/local-network-gate.ts';
import LayaConversation from './LayaConversation.vue';
import LayaDownState from './LayaDownState.vue';
import LayaGradeButtons from './LayaGradeButtons.vue';
import LayaUndoButton from './LayaUndoButton.vue';
import PanelDownState from './PanelDownState.vue';
import { age_text, operator_verdict, recent_key, verdict_chip, type RecentVerdict } from './recent-model.ts';
import { deck_down } from './review-deck-model.ts';
import { use_row_grades } from './row-grading.ts';
import { threads_ask_of, turn_excerpt } from './thread-model.ts';
import { load_threads } from './turn-context.ts';
import { use_laya_view, use_narrow, use_size_into } from './view-state.ts';
import {
    all_answers,
    grade_text,
    graded_text,
    in_sections,
    next_ungraded,
    no_score_text,
    score_lines,
    sections_at,
    sending_text,
    stays_in_sight,
    vote_result,
    votes_empty,
    type Voters,
} from './votes-model.ts';

/** `voters`: what Kev and Opus are doing, read by the deck. `refresh`: moved when the list is asked for again (the rack's count was
 *  pressed on an open page, or the host refreshed); the turn being read stays. */
const props = defineProps<{ voters: Voters; refresh: number; explain: boolean; embedded: boolean }>();
/** `graded`: an answer or an undo landed, so the count of ungraded turns moved. */
const emit = defineEmits<{ graded: [] }>();

/** Every turn that is voted on is a finished agent turn, so there is one surface. */
const SURFACE = 'agent_open_work';
/** How long a graded turn is left in sight when the next one is too far away to stand under it. */
const SEEN_MS = 600;
/** A second tap this soon after a turn was opened meant its header, though the phone's grade bar is now under the finger. */
const DOUBLE_TAP_MS = 350;

const { down, loading, in_flight, status_line } = use_laya_view(() => void load());
const rows = ref<VotesRow[]>([]);
/** Where each turn stood when the list was last read (`sections_at`). */
const places = ref<ReturnType<typeof sections_at>>(new Map());
const total = ref(0);
const score = ref<VotesScore | null>(null);
const loaded = ref(false);
const join = ref<HistoryThreads | null>(null);
const joining = ref(false);
const now = ref(Date.now());
const cursor_id = ref<string | null>(null);
const is_open = ref(true);
/** What the header of the turns with this text says of the last press: on its way, or why it failed. */
const note = ref<{ key: string; busy: boolean; text: string } | null>(null);
/** Space under the list, so closing its last turn does not pull the header away (`keep_place`). */
const room = ref(0);
const uid = useId();
const root_el = ref<HTMLElement | null>(null);
const list_el = ref<HTMLElement | null>(null);
const bar_el = ref<HTMLElement | null>(null);
const is_narrow = use_narrow(root_el);
const pinned_bar = computed(() => is_narrow.value && !props.embedded);
use_size_into(root_el, bar_el, '--lr-gradebar-h');

const cursor_row = computed(() => rows.value.find((row) => row.decision_id === cursor_id.value) ?? null);
const open_row = computed(() => (is_open.value ? cursor_row.value : null));
const parts = computed(() => in_sections(rows.value, places.value));
const scored = computed(() => (score.value ? score_lines(score.value) : []));
const empty = computed(() => votes_empty(score.value, props.voters));

function turn_of(row: VotesRow): HistoryTurn | null {
    return join.value?.decisions[row.decision_id] ?? null;
}

const grades = use_row_grades({
    rows,
    surface: () => SURFACE,
    via: 'votes',
    in_flight,
    status_line,
    host: () => (pinned_bar.value ? bar_el.value : list_el.value),
});
const { undo_stack } = grades;

/** Moved by every load and every grade, so an answer from before either is dropped. */
let asked = 0;

async function load(): Promise<void> {
    if (in_flight.value) return;
    const mine = ++asked;
    loading.value = true;
    const got = await load_votes_list(VOTES_LIST_DEFAULT);
    if (mine !== asked) return;
    loading.value = false;
    now.value = Date.now();
    if (!got.ok) {
        down.value = deck_down(got, local_access_state());
        return;
    }
    down.value = null;
    loaded.value = true;
    places.value = sections_at(got.data.rows);
    // As drawn, so J and K go where the eye does.
    rows.value = in_sections(got.data.rows, places.value).flatMap((part) => part.rows);
    note.value = null;
    total.value = got.data.total;
    score.value = got.data.score;
    if (!cursor_row.value) cursor_id.value = (next_ungraded(rows.value, null) ?? rows.value[0])?.decision_id ?? null;
    void load_join(mine);
}

/** Each turn's conversation, for the reader. Without it the reader looks the turn up by its text. */
async function load_join(mine: number): Promise<void> {
    if (!rows.value.length) return;
    joining.value = true;
    const got = await load_threads(threads_ask_of(rows.value));
    if (got.ok && (mine === asked || !join.value)) join.value = got.data;
    joining.value = false;
}

/** The score after a grade, from the bridge; a failed read keeps the last one until the next. */
async function load_score(): Promise<void> {
    const mine = ++asked;
    loading.value = false; // a load this one overtook would never clear it
    const got = await load_votes_list(1);
    if (mine === asked && got.ok) score.value = got.data.score;
}

function moved(): void {
    emit('graded');
    void load_score();
}

async function answer(row: VotesRow, verdict: RecentVerdict): Promise<void> {
    if (in_flight.value || operator_verdict(row) === verdict) return;
    note.value = { key: row.key, busy: true, text: sending_text(verdict) };
    await grades.grade(
        row,
        verdict,
        () => null,
        async (_, operator) => {
            note.value = null;
            const graded = { ...row, operator };
            const next = next_ungraded(rows.value, row.decision_id);
            const said = `Graded ${verdict_chip(graded)?.label} · ${vote_result(graded)}`;
            status_line.value = { ok: true, text: next ? said : `${said}. Every turn here is graded` };
            moved();
            if (next && stays_in_sight(rows.value, row.decision_id, next.decision_id)) {
                await open_turn(next.decision_id, row.decision_id);
                return;
            }
            await nextTick();
            header_of(row.decision_id)?.scrollIntoView({ block: 'nearest' });
            if (!next) return;
            await new Promise((resolve) => setTimeout(resolve, SEEN_MS));
            await open_turn(next.decision_id);
        }
    );
    failed('Not graded', 'no current card holds this text');
}

async function undo(): Promise<void> {
    const top = undo_stack.value.at(-1);
    if (!top || in_flight.value) return;
    note.value = { key: top.key, busy: true, text: 'Taking it back…' };
    await grades.undo((key) => {
        note.value = null;
        const back = rows.value.find((row) => row.key === key);
        if (back && is_open.value) void open_turn(back.decision_id);
        else if (back) {
            cursor_id.value = back.decision_id;
            header_of(back.decision_id)?.scrollIntoView({ block: 'nearest' });
        }
        moved();
    });
    failed('Not taken back', 'try again');
}

/** A press that is over and has not landed says so on its header. */
function failed(what: string, why: string): void {
    if (note.value?.busy) note.value = { ...note.value, busy: false, text: `${what}: ${status_line.value?.text ?? why}` };
}

// ── opening and closing ──────────────────────────────────────────────────────

function header_of(id: string): HTMLElement | null {
    return list_el.value?.querySelector<HTMLElement>(`[data-id="${id}"] > .kl-row`) ?? null;
}

/** J, K, a grade and an undo: the turn opens and comes into view, under `top` when that is another one. A focus that was on a
 *  turn goes along; one on a grade button is `row-grading.ts`'s. */
async function open_turn(id: string, top = id): Promise<void> {
    const held = list_el.value?.contains(document.activeElement) && !document.activeElement?.closest('.lr-grades');
    cursor_id.value = id;
    is_open.value = true;
    room.value = 0;
    await nextTick();
    if (held) header_of(id)?.focus({ preventScroll: true });
    header_of(top)?.scrollIntoView({ block: props.embedded ? 'nearest' : 'start' });
    if (props.embedded && top !== id) header_of(id)?.scrollIntoView({ block: 'nearest' });
}

let pressed_at = -DOUBLE_TAP_MS;

/** A press on a header, Enter and Esc: that turn opens, or closes when it is the open one, and its header stays put. */
async function press(row: VotesRow): Promise<void> {
    if (in_flight.value) return;
    const header = header_of(row.decision_id);
    const opens = row !== open_row.value;
    const within = !opens && !!header?.parentElement?.contains(document.activeElement);
    pressed_at = performance.now();
    await keep_place(header, () => {
        cursor_id.value = row.decision_id;
        is_open.value = opens;
    });
    if (within) header?.focus({ preventScroll: true });
    // The grade bar that came up with it covers a header low on a phone's screen.
    const bar = opens && pinned_bar.value ? bar_el.value : null;
    if (bar && header && header.getBoundingClientRect().bottom > bar.getBoundingClientRect().top) header.scrollIntoView({ block: 'start' });
}

function scroller_of(el: HTMLElement): Element | null {
    for (let at = el.parentElement; at; at = at.parentElement) {
        if (/auto|scroll/.test(getComputedStyle(at).overflowY) && at.scrollHeight > at.clientHeight) return at;
    }
    return document.scrollingElement;
}

/** `change`, with `header` where it was on the screen: a turn that closes above it moves it up, and a page that gets shorter
 *  than it was scrolled moves it down. */
async function keep_place(header: HTMLElement | null, change: () => void): Promise<void> {
    if (!header) {
        change();
        return;
    }
    const was = header.getBoundingClientRect().top;
    const scroller = scroller_of(header);
    const settle = (): number => {
        if (scroller) scroller.scrollTop += header.getBoundingClientRect().top - was;
        return Math.ceil(header.getBoundingClientRect().top - was);
    };
    // The browser's own scroll anchoring would move the page a second time.
    const list = list_el.value;
    if (list) list.style.overflowAnchor = 'none';
    requestAnimationFrame(() => list?.style.removeProperty('overflow-anchor'));
    change();
    room.value = 0;
    await nextTick();
    const short = settle();
    if (short <= 0 || props.embedded) return;
    room.value = short;
    await nextTick();
    settle();
}

function press_grade(row: VotesRow, verdict: RecentVerdict): void {
    if (performance.now() - pressed_at >= DOUBLE_TAP_MS) void answer(row, verdict);
}

/** Esc, for the open turn: not one that something else took, and not while a field is typed in. */
function closes(event: KeyboardEvent): boolean {
    const field = event.target instanceof Element && event.target.closest('input, textarea, select, [contenteditable]');
    return event.key === 'Escape' && !event.defaultPrevented && !field && !event.metaKey && !event.ctrlKey && !event.altKey;
}

/** The page's own keys (`recent_key`); the ones that walk conversations and rank by a cut have nothing to do here. */
function on_key(event: KeyboardEvent): void {
    const row = cursor_row.value;
    if (down.value !== null || row === null || in_flight.value) return;
    if (closes(event)) {
        if (!open_row.value) return;
        event.preventDefault();
        void press(row);
        return;
    }
    const action = recent_key(event);
    if (action === null || action === 'edge' || action === 'next_conv' || action === 'prev_conv') return;
    const moves = action === 'next' || action === 'prev' || action === 'expand' || action === 'undo';
    if (!moves && !open_row.value) return;
    event.preventDefault();
    const at = rows.value.indexOf(row);
    if (action === 'next') void open_turn(rows.value[Math.min(rows.value.length - 1, at + 1)].decision_id);
    else if (action === 'prev') void open_turn(rows.value[Math.max(0, at - 1)].decision_id);
    else if (action === 'expand') void press(row);
    else if (action === 'undo') void undo();
    else void answer(row, action);
}

watch(
    () => props.refresh,
    () => void load()
);

let clock: number | undefined;
onMounted(() => {
    window.addEventListener('keydown', on_key);
    clock = window.setInterval(() => (now.value = Date.now()), 60_000);
    void load();
});
onBeforeUnmount(() => {
    asked += 1;
    window.removeEventListener('keydown', on_key);
    window.clearInterval(clock);
});
</script>

<style scoped>
/* Shared turn and grade styles: owned by laya-review.css — see the note there. */
.kl {
    display: flex;
    flex-direction: column;
    gap: 12px;
}
.kl-score {
    font-weight: 700;
}
.kl-none {
    color: var(--lr-ink-2);
}
.kl-parts {
    display: flex;
    flex-direction: column;
    gap: 20px;
}
.kl-head,
.kl-note {
    margin: 0 0 8px;
    padding: 0 4px;
}
.kl-head {
    font-size: 0.84rem;
    font-weight: 700;
    letter-spacing: 0.06em;
}
.kl-note {
    margin-top: -4px;
    color: var(--lr-ink-2);
    font-size: 0.9rem;
}
.kl-counts {
    color: var(--lr-ink-2);
}
.kl-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
    margin: 0;
    padding: 0;
    list-style: none;
}
/* The header is the same box in both states: only the chevron, the ground and the lower corners change. */
.kl-row {
    display: grid;
    grid-template-columns: 14px minmax(0, 1fr) auto;
    align-items: center;
    gap: 2px 10px;
    width: 100%;
    min-height: 56px;
    padding: 6px 12px 6px 10px;
    border: 1px solid var(--lr-well-line);
    border-left: 4px solid transparent;
    border-radius: 8px;
    background: var(--lr-panel);
    color: var(--lr-ink);
    font: inherit;
    text-align: left;
    cursor: pointer;
    scroll-margin: calc(var(--lr-sticky-top, 0px) + 8px) 0 calc(var(--lr-gradebar-h, 0px) + 8px);
}
.kl-row:hover,
.kl-turn--open > .kl-row {
    background: var(--lr-tint);
}
.kl-turn--open > .kl-row {
    border-bottom-right-radius: 0;
    border-bottom-left-radius: 0;
}
.kl-row:focus-visible {
    outline: 2px solid var(--fui-accent);
    outline-offset: 1px;
}
.kl-row--graded {
    border-left-color: var(--grade-color, var(--lr-ink-3));
    background: color-mix(in srgb, var(--grade-color, var(--lr-ink-3)) 9%, var(--lr-panel));
}
.kl-row__chevron {
    color: var(--lr-ink-2);
    font-size: 1.3rem;
    line-height: 1;
    text-align: center;
    transition: transform 120ms;
}
.kl-turn--open > .kl-row > .kl-row__chevron {
    transform: rotate(90deg);
}
.kl-row__text {
    overflow: hidden;
    font-weight: 600;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.kl-row--graded > .kl-row__text {
    color: var(--lr-ink-2);
    font-weight: 400;
}
.kl-row__state {
    display: flex;
    align-items: center;
    gap: 4px 8px;
    min-height: 24px;
    font-size: 0.84rem;
    white-space: nowrap;
}
.kl-chip {
    padding: 3px 8px;
    border: 1px solid var(--grade-color, var(--lr-ink-2));
    border-radius: 6px;
    background: var(--grade-color, var(--lr-ink-2));
    color: var(--lr-bg);
    font-size: 0.8rem;
    font-weight: 700;
}
.kl-chip--busy {
    border-style: dashed;
    border-color: var(--lr-ink-2);
    background: none;
    color: var(--lr-ink);
}
.kl-row__right {
    font-weight: 600;
}
.kl-row__todo {
    color: var(--lr-ink-2);
}
.kl-row__meta {
    display: flex;
    grid-column: 2 / -1;
    flex-wrap: wrap;
    gap: 0 14px;
    color: var(--lr-ink-2);
    font-size: 0.84rem;
}
.kl-row__failed {
    grid-column: 2 / -1;
    color: var(--lr-bad);
    font-size: 0.84rem;
    font-weight: 600;
}
.kl-body {
    padding: 10px 12px 12px;
    border: 1px solid var(--lr-well-line);
    border-top: 0;
    border-radius: 0 0 8px 8px;
    background: var(--lr-panel);
}
/* The state takes a line of its own, graded or not, so the text keeps its width and nothing moves when a grade lands. */
@container (max-width: 559px) {
    .kl-score,
    .kl-none {
        flex-basis: 100%;
    }
    .kl-row {
        grid-template-columns: 14px minmax(0, 1fr);
    }
    .kl-row__state {
        grid-column: 2;
    }
}
@media (prefers-reduced-motion: reduce) {
    .kl-row__chevron {
        transition: none;
    }
}
</style>
