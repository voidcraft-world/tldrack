<template>
    <section ref="root_el" class="kl" aria-label="Turns where the models disagree">
        <!-- The ONE live region, never behind a v-if or a Teleport, so a change inside it is announced. -->
        <p class="lr-sr" role="status" aria-live="polite">{{ status_line?.text ?? '' }}</p>
        <div class="lr-stats">
            <!-- One line, to keep the top short: EXPLAIN has the others. -->
            <span v-if="scored[0]" class="lr-fig kl-score" :title="scored[0].title">{{ scored[0].text }}</span>
            <span v-else-if="loaded" class="kl-none">{{ no_score_text(score) }}</span>
            <span class="lr-grow"></span>
            <button type="button" class="board-btn" :disabled="loading || in_flight" title="Ask for the newest turns" @click="void load()">
                <span class="fui-corner tl"></span><span class="fui-corner br"></span>RELOAD
            </button>
            <LayaUndoButton
                v-if="!pinned_bar || !cursor_row"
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

        <div v-else ref="list_el" class="kl-parts">
            <section v-for="part in parts" :key="part.id" class="kl-part" :aria-label="part.head ?? undefined">
                <h2 v-if="part.head" class="kl-head">{{ part.head }}</h2>
                <p v-if="part.note" class="kl-note">{{ part.note }}</p>
                <ol class="kl-list">
                    <li
                        v-for="row in part.rows"
                        :key="row.decision_id"
                        class="lr-turn"
                        :data-id="row.decision_id"
                        :class="{ 'lr-turn--on': row === cursor_row }"
                        :aria-current="row === cursor_row ? 'step' : undefined"
                    >
                        <button
                            v-if="row !== cursor_row"
                            type="button"
                            class="kl-row"
                            :disabled="in_flight"
                            @click="cursor_id = row.decision_id"
                        >
                            <span class="kl-row__text">{{ turn_excerpt(row, turn_of(row)) }}</span>
                            <span class="kl-row__grade" :data-verdict="operator_verdict(row)">{{
                                verdict_chip(row)?.label ?? 'To grade'
                            }}</span>
                            <span class="kl-row__meta">
                                <span v-for="a in all_answers(row, voters)" :key="a.who" :title="a.title">{{ a.who }} {{ a.text }}</span>
                                <span v-if="vote_result(row)">{{ vote_result(row) }}</span>
                                <span :title="row.at">{{ [row.subject, age_text(row.at, now)].filter(Boolean).join(' · ') }}</span>
                            </span>
                        </button>
                        <template v-else>
                            <div class="lr-turn__line" tabindex="-1">
                                <span v-for="a in all_answers(row, voters)" :key="a.who" class="kl-answer" :title="a.title"
                                    ><b>{{ a.who }}</b> {{ a.text }}</span
                                >
                                <span v-if="verdict_chip(row)" class="lr-chip"
                                    >{{ verdict_chip(row)?.label }} · {{ vote_result(row) }}</span
                                >
                                <span class="lr-grow"></span>
                                <span class="lr-turn__age" :title="row.at">{{
                                    [row.subject, age_text(row.at, now)].filter(Boolean).join(' · ')
                                }}</span>
                            </div>
                            <div class="lr-turn__body" :class="{ 'lr-turn__body--open': is_open }">
                                <div class="lr-turn__main">
                                    <LayaConversation
                                        v-if="is_open"
                                        :text="row.text"
                                        :read="row.read ?? null"
                                        :at="row.at"
                                        :open="true"
                                        :turn="turn_of(row) ?? (joining ? undefined : null)"
                                        :joining="joining && !turn_of(row)"
                                        :now="now"
                                    />
                                    <!-- The LAST lines: a turn is judged by how it ends. -->
                                    <AgentMessage
                                        v-else
                                        class="lr-turn__preview"
                                        :text="preview_text(row, turn_of(row))"
                                        mode="tail"
                                        :tail_lines="PREVIEW_LINES"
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
                                            @grade="(verdict) => void answer(row, verdict)"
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
                        </template>
                    </li>
                </ol>
            </section>
        </div>
        <p v-if="total > rows.length && rows.length" class="lr-explain">
            The newest {{ rows.length }} of {{ total }}. Grade these, then RELOAD for the rest.
        </p>
        <div ref="bar_el" class="lr-gradebar" :class="{ 'lr-gradebar--on': pinned_bar && !!cursor_row }"></div>
    </section>
</template>

<script setup lang="ts">
/**
 * The REVIEW page's MODELS DISAGREE view: the turns where Laya, Kev and Opus differ on the ✅, a few where they agree among
 * them, each graded like any other card, and the running score. The words, the parts and the cursor: `votes-model.ts`; the grade and its
 * undo: `row-grading.ts`; the wire: `decide/laya-review-client.ts`. The rows keep their places while the operator grades (the
 * bridge lists answered turns last, so a re-read would move them): only the score is read again, from the bridge that owns it.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import type { HistoryThreads, HistoryTurn } from '@tldrack/schemas/agent-history.ts';
import { VOTES_LIST_DEFAULT, type VotesRow, type VotesScore } from '@tldrack/schemas/laya-review.ts';

import { load_votes_list } from '../decide/laya-review-client.ts';
import { local_access_state } from '../engine/terminal/local-network-gate.ts';
import AgentMessage from './AgentMessage.vue';
import LayaConversation from './LayaConversation.vue';
import LayaDownState from './LayaDownState.vue';
import LayaGradeButtons from './LayaGradeButtons.vue';
import LayaUndoButton from './LayaUndoButton.vue';
import PanelDownState from './PanelDownState.vue';
import { age_text, operator_verdict, recent_key, verdict_chip, type RecentVerdict } from './recent-model.ts';
import { deck_down } from './review-deck-model.ts';
import { use_row_grades } from './row-grading.ts';
import { preview_text, threads_ask_of, turn_excerpt } from './thread-model.ts';
import { load_threads } from './turn-context.ts';
import { use_laya_view, use_narrow, use_size_into } from './view-state.ts';
import {
    all_answers,
    in_sections,
    next_ungraded,
    no_score_text,
    score_lines,
    sections_at,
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
const PREVIEW_LINES = 6;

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
const root_el = ref<HTMLElement | null>(null);
const list_el = ref<HTMLElement | null>(null);
const bar_el = ref<HTMLElement | null>(null);
const is_narrow = use_narrow(root_el);
const pinned_bar = computed(() => is_narrow.value && !props.embedded);
use_size_into(root_el, bar_el, '--lr-gradebar-h');

const cursor_row = computed(() => rows.value.find((row) => row.decision_id === cursor_id.value) ?? null);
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

function answer(row: VotesRow, verdict: RecentVerdict): Promise<void> {
    return grades.grade(
        row,
        verdict,
        () => null,
        (_, operator) => {
            const graded = { ...row, operator };
            const next = next_ungraded(rows.value, row.decision_id);
            const said = `Graded ${verdict_chip(graded)?.label} · ${vote_result(graded)}`;
            status_line.value = { ok: true, text: next ? said : `${said}. Every turn here is graded` };
            if (next) cursor_id.value = next.decision_id;
            moved();
        }
    );
}

function undo(): Promise<void> {
    return grades.undo((key) => {
        const back = rows.value.find((row) => row.key === key);
        if (back) cursor_id.value = back.decision_id;
        moved();
    });
}

/** The page's own keys (`recent_key`); the ones that walk conversations and rank by a cut have nothing to do here. */
function on_key(event: KeyboardEvent): void {
    const action = recent_key(event);
    const row = cursor_row.value;
    if (action === null || down.value !== null || row === null || in_flight.value) return;
    if (action === 'edge' || action === 'next_conv' || action === 'prev_conv') return;
    event.preventDefault();
    const at = rows.value.indexOf(row);
    if (action === 'next') cursor_id.value = rows.value[Math.min(rows.value.length - 1, at + 1)].decision_id;
    else if (action === 'prev') cursor_id.value = rows.value[Math.max(0, at - 1)].decision_id;
    else if (action === 'expand') is_open.value = !is_open.value;
    else if (action === 'undo') void undo();
    else void answer(row, action);
}

// The turn opened comes into view, and a press on a row keeps its focus: the button pressed is gone.
watch(cursor_id, async (id, before) => {
    is_open.value = true;
    if (id === null || before === null) return;
    const refocus = !!list_el.value?.contains(document.activeElement);
    await nextTick();
    const row = list_el.value?.querySelector<HTMLElement>(`[data-id="${id}"]`);
    row?.scrollIntoView({ block: props.embedded ? 'nearest' : 'start' });
    if (refocus && document.activeElement === document.body)
        row?.querySelector<HTMLElement>('.lr-turn__line')?.focus({ preventScroll: true });
});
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
.kl-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
    margin: 0;
    padding: 0;
    list-style: none;
}
.kl-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 2px 12px;
    width: 100%;
    min-height: 52px;
    padding: 6px 12px;
    border: 1px solid var(--lr-well-line);
    border-radius: 8px;
    background: var(--lr-panel);
    color: var(--lr-ink);
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.kl-row:hover {
    background: var(--lr-tint);
}
.kl-row:focus-visible {
    outline: 2px solid var(--fui-accent);
    outline-offset: 1px;
}
.kl-row__text {
    overflow: hidden;
    font-weight: 600;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.kl-row__grade {
    color: var(--grade-color, var(--lr-ink-2));
    font-size: 0.8rem;
    font-weight: 700;
    white-space: nowrap;
}
.kl-row__meta {
    display: flex;
    grid-column: 1 / -1;
    flex-wrap: wrap;
    gap: 0 14px;
    color: var(--lr-ink-2);
    font-size: 0.84rem;
}
.kl-answer {
    white-space: nowrap;
}
.kl-answer b {
    color: var(--lr-ink-2);
    font-weight: 600;
}
</style>
