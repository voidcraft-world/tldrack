<script setup lang="ts">
/**
 * The DECISIONS card: the opened lead's open decisions — the title, then `BLOCKS S2` or
 * `ASSUMING <what the lead is doing meanwhile>`, then the lead's detail — and the operator's answers: KEEP
 * (non-blocking only), one button per option or ANSWER in words, and DEFER. What each verb does to
 * the run: owned by `bridge/tldrack/lead/runs.py` — see the note there.
 *
 * It owns no transport. A press emits one `DecisionRequest`; the rack sends it through its payload
 * owner, which adds the decision secret (`lead-client.ts`). A numbered row only selects an answer.
 * Confirm sends it, since an answer can overturn an assumption and reopen the steps built on it.
 * Without options the standalone KEEP still takes two presses, as do ANSWER and DEFER.
 * Placement (the canvas pane where one is mounted, under the row anywhere else) is the rack's
 * (`AgentRackComponent.vue`, the `<Teleport>`).
 *
 * A DECISION IS TEXT THE OPERATOR MUST READ WHOLE TO ANSWER. So nothing the lead wrote ends in an
 * ellipsis: the title, the stance, the detail and each option wrap, because a hover `title` does not
 * exist on touch and an option cut off after its first words is not a choice. Only the card's own
 * verbs (KEEP, ANSWER, DEFER, POP OUT) keep one line. A detail longer than `DETAIL_LINES` is cut
 * where the reader can see it and opened with one press (`ExpandableText.vue` owns why it never
 * scrolls inside itself).
 *
 * The pane and the reader set `--canvas-card-font`. Keep a 16px reading floor even in a narrow rail.
 *
 * WHAT IS TYPED IS KEPT, per decision, until that decision is answered: closing the field, opening another,
 * a refused send, a reload or a bridge restart loses nothing, and the newest draft is open again when
 * the card comes back. Where it is stored and when it goes: owned by `answer-drafts.ts` — see the note there.
 *
 * `reader` is that window's card (`decisions/DecisionsPage.vue`): the detail is never cut, the head
 * carries the run's title, and there is no POP OUT, which would open the window it is already in.
 */
import './rack-card.css';
import { computed, nextTick, ref, watch } from 'vue';
import DecisionInline from './DecisionInline.vue';
import DecisionText from './DecisionText.vue';
import ExpandableText from './ExpandableText.vue';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { read_drafts, save_draft, settle_drafts } from './answer-drafts.ts';
import {
    decision_choices,
    decision_stance,
    defer_presets,
    open_decisions,
    type Decision,
    type DecisionChoices,
    type DecisionRequest,
    type DecisionStance,
    type DeferPreset,
    type LeadRun,
} from './lead-client.ts';

const props = defineProps<{ run: LeadRun; decisions: Decision[]; frozen: boolean; reader?: boolean }>();
const emit = defineEmits<{
    (event: 'decide', request: DecisionRequest): void;
    /** POP OUT: the surface that holds the card opens the DECISIONS window (`config/pages.ts`). */
    (event: 'pop_out'): void;
}>();

/** Leave room for answers below the preview. The reader always shows the whole detail. */
const DETAIL_LINES = 4;
const KEEP_LABEL = 'Keep the current assumption';

// Only the standalone KEEP reuses its own button for confirmation. A selection has no timer.
const arm = useArmedAction(4000);
const selection = ref<{ question: string; index: number } | null>(null);

interface CardLine {
    decision: Decision;
    stance: DecisionStance;
    choices: DecisionChoices;
    question: string;
    /** A null row keeps the assumption. Every string is an exact option from the bridge. */
    rows: readonly (string | null)[];
}

function card_line(decision: Decision): CardLine {
    const choices = decision_choices(decision);
    const rows = choices.keep && !choices.text ? [null, ...choices.options] : choices.options;
    // A poll replaces the objects. Keep the selection only if the question and row order still match.
    const { key, title, detail, assumption, blocking } = decision;
    const question = JSON.stringify([props.run.id, key, title, detail, assumption, blocking, rows]);
    return { decision, stance: decision_stance(decision), choices, rows, question };
}

const lines = computed(() => props.decisions.map(card_line));

const drafts = ref(read_drafts());
/** The newest unsent answer among this card's decisions: `drafts` lists the newest first. */
const unsent = Object.keys(drafts.value).find((key) => props.decisions.some((row) => row.key === key && decision_choices(row).text));
/** The one disclosure open on the card: a decision's ANSWER field or its DEFER presets. */
const open = ref<{ key: string; kind: 'answer' | 'defer' } | null>(unsent ? { key: unsent, kind: 'answer' } : null);
const answer_text = ref(unsent ? drafts.value[unsent].text : '');
const presets = ref<DeferPreset[]>([]);
let answer_field: HTMLInputElement | null = null;

function reveal(line: CardLine, path: string): void {
    if (!props.frozen) emit('decide', { verb: 'reveal', key: line.decision.key, path });
}

function clear_choice(): void {
    selection.value = null;
    arm.disarm();
}

watch(() => props.frozen, clear_choice);
watch(lines, (next) => {
    if (selection.value && !next.some((line) => line.question === selection.value?.question)) selection.value = null;
    arm.retain(
        // Only questions with a standalone KEEP can carry an arm through a refresh.
        next.filter((line) => line.choices.text && line.choices.keep).map((line) => line.question)
    );
    drafts.value = settle_drafts(
        props.run.id,
        props.run.decisions.map((decision) => decision.key)
    );
    const current = open.value;
    // The reader can hide a draft's decision while it is still open on the run.
    if (current && !open_decisions(props.run).some((decision) => decision.key === current.key)) open.value = null;
});

function is_open(decision: Decision, kind: 'answer' | 'defer'): boolean {
    return open.value?.key === decision.key && open.value.kind === kind;
}

function toggle(decision: Decision, kind: 'answer' | 'defer'): void {
    clear_choice();
    if (is_open(decision, kind)) {
        open.value = null;
        return;
    }
    open.value = { key: decision.key, kind };
    if (kind === 'defer') {
        presets.value = defer_presets(new Date());
        return;
    }
    answer_text.value = read_drafts()[decision.key]?.text ?? '';
    // The press asked to type, so this focus is the request. A field never focuses itself only because a card opened.
    void nextTick(() => answer_field?.focus());
}

function keep_draft(decision: Decision): void {
    drafts.value = save_draft(props.run.id, decision.key, answer_text.value);
}

/** An unsent answer behind a closed field: the button says so, or the text would look lost. */
function has_draft(decision: Decision): boolean {
    return decision.key in drafts.value && !is_open(decision, 'answer');
}

function set_answer_field(el: unknown): void {
    answer_field = el instanceof HTMLInputElement ? el : null;
}

function keep(line: CardLine): void {
    if (props.frozen) return;
    selection.value = null;
    open.value = null;
    arm.press(line.question, () => emit('decide', { verb: 'answer', key: line.decision.key, kind: 'keep' }));
}

function select_row(line: CardLine, index: number): void {
    if (props.frozen) return;
    arm.disarm();
    open.value = null;
    selection.value = { question: line.question, index };
}

function selected_index(line: CardLine): number {
    return selection.value?.question === line.question ? selection.value.index : -1;
}

function confirm_row(line: CardLine): void {
    const answer = line.rows[selected_index(line)];
    if (props.frozen || answer === undefined) return;
    selection.value = null;
    const key = line.decision.key;
    emit('decide', answer === null ? { verb: 'answer', key, kind: 'keep' } : { verb: 'answer', key, kind: 'option', answer });
}

function send_answer(decision: Decision): void {
    const answer = answer_text.value.trim();
    if (!answer || props.frozen) return;
    open.value = null;
    emit('decide', { verb: 'answer', key: decision.key, kind: 'text', answer });
}

/** Re-read at the press: presets opened at 17:59 must not send a 18:00 that has just passed. */
function defer(decision: Decision, preset: DeferPreset): void {
    if (props.frozen) return;
    const fresh = defer_presets(new Date()).find((row) => row.key === preset.key) ?? preset;
    open.value = null;
    emit('decide', { verb: 'defer', key: decision.key, until: fresh.until });
}

function stance_title(line: CardLine): string {
    const { decision, stance } = line;
    if (stance.blocking) {
        return decision.steps.length > 0
            ? `Blocking: steps ${decision.steps.join(', ')} are parked until you answer`
            : 'Blocking: its steps are parked until you answer';
    }
    return `Not blocking: the coordinator goes on assuming this${decision.steps.length > 0 ? ` (steps ${decision.steps.join(', ')})` : ''}. KEEP if it holds`;
}
</script>

<template>
    <section
        class="lead rack-card"
        :class="{ 'lead--reader': reader }"
        :aria-label="`COORDINATOR ${run.id}: ${decisions.length} ${decisions.length === 1 ? 'decision' : 'decisions'} waiting on you`"
        @click.stop
    >
        <header class="lead__head">
            <span class="lead__run fui-techtext" :title="run.title || run.id">
                DECISIONS · {{ run.id }}<template v-if="reader && run.title"> · {{ run.title }}</template>
            </span>
            <button
                v-if="!reader"
                type="button"
                class="lead__btn lead__btn--quiet"
                title="Every decision waiting on you, whole and at reading size, with the same answers (opens a window)"
                @click.stop="emit('pop_out')"
            >
                POP OUT
            </button>
        </header>
        <div v-for="line in lines" :key="line.decision.key" class="lead__item">
            <div class="lead__line">
                <DecisionText
                    :frozen="frozen"
                    @reveal="reveal(line, $event)"
                    class="lead__title"
                    :title="line.decision.detail || line.decision.title"
                    :text="line.decision.title"
                />
                <DecisionText
                    :frozen="frozen"
                    @reveal="reveal(line, $event)"
                    :class="['lead__stance', { 'lead__stance--blocks': line.stance.blocking }]"
                    :title="stance_title(line)"
                    :text="line.stance.text"
                />
            </div>
            <ExpandableText
                v-if="line.decision.detail.trim()"
                class="lead__detail"
                :text="line.decision.detail"
                :lines="reader ? 0 : DETAIL_LINES"
            >
                <DecisionText :frozen="frozen" @reveal="reveal(line, $event)" :text="line.decision.detail" />
            </ExpandableText>
            <div class="lead__acts">
                <button
                    v-if="line.choices.text && line.choices.keep"
                    type="button"
                    :class="['lead__btn', { 'lead__btn--armed': arm.armed.value === line.question }]"
                    :disabled="frozen"
                    :title="
                        arm.armed.value === line.question
                            ? 'Press again: the assumption holds'
                            : 'The assumption holds — the coordinator goes on as it is'
                    "
                    @click.stop="keep(line)"
                >
                    {{ arm.armed.value === line.question ? 'KEEP?' : 'KEEP' }}
                </button>
                <button
                    v-if="line.choices.text"
                    type="button"
                    class="lead__btn"
                    :disabled="frozen"
                    :aria-expanded="is_open(line.decision, 'answer')"
                    :title="has_draft(line.decision) ? 'Your unsent answer is kept: open it' : 'Answer in your own words'"
                    @click.stop="toggle(line.decision, 'answer')"
                >
                    {{ has_draft(line.decision) ? 'ANSWER · DRAFT' : 'ANSWER' }}
                </button>
                <div v-if="line.rows.length" class="lead__options" role="group" :aria-label="line.decision.title">
                    <div class="lead__legend">
                        <strong>Choose one</strong><span>{{ line.rows.length }} answers</span>
                    </div>
                    <div v-for="(row, index) in line.rows" :key="index" class="lead__option">
                        <button
                            type="button"
                            class="lead__btn--option"
                            :aria-pressed="selected_index(line) === index"
                            :aria-label="`${index + 1}. ${row ?? KEEP_LABEL}`"
                            :disabled="frozen"
                            @click.stop="select_row(line, index)"
                        >
                            {{ selected_index(line) === index ? '✓' : index + 1 }}
                        </button>
                        <DecisionInline :text="row ?? KEEP_LABEL" :frozen="frozen" @reveal="reveal(line, $event)" />
                    </div>
                </div>
                <div :class="{ lead__footer: line.rows.length }" class="lead__controls">
                    <button
                        type="button"
                        class="lead__btn lead__btn--quiet"
                        :disabled="frozen"
                        :aria-expanded="is_open(line.decision, 'defer')"
                        title="Hide it for a while — a blocking decision keeps its steps parked meanwhile"
                        @click.stop="toggle(line.decision, 'defer')"
                    >
                        DEFER
                    </button>
                    <button
                        v-if="line.rows.length"
                        type="button"
                        class="lead__btn lead__btn--send lead__confirm"
                        :title="selected_index(line) < 0 ? undefined : (line.rows[selected_index(line)] ?? KEEP_LABEL)"
                        :disabled="frozen || selected_index(line) < 0"
                        @click.stop="confirm_row(line)"
                    >
                        {{ selected_index(line) < 0 ? 'Confirm answer' : `Confirm #${selected_index(line) + 1}` }}
                    </button>
                </div>
            </div>
            <form v-if="is_open(line.decision, 'answer')" class="lead__answer" @submit.prevent="send_answer(line.decision)">
                <input
                    :ref="set_answer_field"
                    v-model="answer_text"
                    type="text"
                    maxlength="2000"
                    autocomplete="off"
                    :aria-label="`Your answer: ${line.decision.title}`"
                    placeholder="Your answer…"
                    @input="keep_draft(line.decision)"
                    @keydown.esc.stop="open = null"
                />
                <button type="submit" class="lead__btn lead__btn--send" :disabled="frozen || !answer_text.trim()">SEND</button>
            </form>
            <div v-if="is_open(line.decision, 'defer')" class="lead__defer" role="group" :aria-label="`Defer: ${line.decision.title}`">
                <button
                    v-for="preset in presets"
                    :key="preset.key"
                    type="button"
                    class="lead__btn"
                    :disabled="frozen"
                    :title="preset.title"
                    @click.stop="defer(line.decision, preset)"
                >
                    {{ preset.label }}
                </button>
            </div>
        </div>
    </section>
</template>

<style scoped>
.lead {
    flex-direction: column;
    gap: 0.5em;
    padding: 0.5em 0.65em;
    font-size: var(--canvas-card-font, 16px);
    background: var(--rack-surface, #2d3035);
    line-height: 1.45;
}
.lead__head {
    display: flex;
    align-items: center;
    gap: 0.6em;
    min-width: 0;
}
.lead__run {
    flex: 1 1 auto;
    min-width: 0;
    font-size: 0.85em;
    letter-spacing: 0.12em;
    color: var(--rack-muted, #b5bdc6);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
/* In the window the run's title is part of the head, and a title is never cut. */
.lead--reader .lead__run {
    white-space: normal;
    overflow-wrap: anywhere;
}
.lead__item {
    display: flex;
    flex-direction: column;
    gap: 0.4em;
    min-width: 0;
}
.lead__item + .lead__item {
    padding-top: 0.6em;
    border-top: 1px solid rgba(244, 247, 255, 0.08);
}
.lead__line {
    display: flex;
    flex-direction: column;
    gap: 0.2em;
    min-width: 0;
}
.lead__title,
.lead__stance,
.lead__detail {
    min-width: 0;
    white-space: pre-line;
    overflow-wrap: anywhere;
}
/* The question itself: the strongest ink on the card. */
.lead__title {
    font-size: 1.2em;
    font-weight: 600;
    line-height: 1.35;
}
.lead__stance {
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-size: 0.88em;
    letter-spacing: 0.04em;
    color: var(--rack-muted, #b5bdc6);
}
.lead__stance--blocks {
    color: #f8c146;
    letter-spacing: 0.1em;
}
/* The lead's own words, in the card's body ink. */
.lead__detail {
    color: var(--rack-text, #edf0f3);
}
.lead__acts,
.lead__controls,
.lead__defer {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5em;
}
.lead__btn {
    flex: 0 0 auto;
    min-height: 2.5em;
    padding: 0 0.9em;
    white-space: nowrap;
    border-radius: 2px;
    border: 1px solid rgba(244, 247, 255, 0.32);
    background: transparent;
    color: var(--rack-text, #edf0f3);
    font: inherit;
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-size: 0.88em;
    letter-spacing: 0.1em;
    cursor: pointer;
}
.lead__btn:hover:not(:disabled) {
    background: rgba(255, 255, 255, 0.08);
}
.lead__btn:focus-visible {
    outline: 1px solid #42ffa8;
    outline-offset: 2px;
}
.lead__btn:disabled {
    cursor: not-allowed;
    opacity: 0.45;
}
.lead__options {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 0.5em;
    margin-top: 0.5em;
    width: 100%;
}
.lead__legend {
    display: flex;
    justify-content: space-between;
    color: var(--rack-muted, #b5bdc6);
    font-size: 0.875em;
}
.lead__legend strong {
    color: var(--rack-text, #edf0f3);
}
.lead__option {
    position: relative;
    border: 1px solid rgba(244, 247, 255, 0.32);
    display: grid;
    grid-template-columns: 1.65em minmax(0, 1fr);
    align-items: center;
    gap: 0.65em;
    min-height: 3.5em;
    scroll-margin-bottom: 5em;
    padding: 0.625em;
    text-align: left;
    white-space: normal;
    overflow-wrap: anywhere;
    font: inherit;
    font-weight: 500;
    line-height: 1.35;
    letter-spacing: normal;
    background: var(--rack-raised, #383c42);
    border-radius: 8px;
}
/* The numbered button covers the row. Inline Finder buttons sit above it, as siblings. */
.lead__btn--option::after {
    content: '';
    position: absolute;
    inset: 0;
}
.lead__option:hover:has(:enabled) {
    border-color: var(--color-accent-green, #93ffd4);
}
.lead__option:has(:disabled) {
    opacity: 0.45;
}
.lead__btn--option {
    cursor: pointer;
    color: inherit;
    padding: 0;
    display: grid;
    place-items: center;
    aspect-ratio: 1;
    border-radius: 6px;
    border: 1px solid #77808c;
    background: var(--rack-surface, #2d3035);
    font:
        600 0.875em ui-monospace,
        monospace;
}
.lead__option:has([aria-pressed='true']) {
    background: #21463f;
    border-color: var(--color-accent-green, #93ffd4);
    box-shadow: inset 0 0 0 1px var(--color-accent-green, #93ffd4);
}
.lead__btn--option:focus-visible {
    outline: 2px solid #42ffa8;
    outline-offset: 2px;
}
.lead__btn--option[aria-pressed='true'] {
    color: #10151a;
    background: var(--color-accent-green, #93ffd4);
    border-color: transparent;
}
.lead__footer {
    width: 100%;
    position: sticky;
    bottom: 0;
    padding: 0.6em 0;
    border-top: 1px solid #50555e;
    background: var(--rack-surface, #2d3035);
}
.lead__footer .lead__btn {
    min-height: 44px;
    border-radius: 7px;
    padding-inline: 0.6em;
    font: inherit;
    font-weight: 600;
    letter-spacing: normal;
}
.lead__footer .lead__confirm {
    flex: 1 1 auto;
    white-space: normal;
}
.lead__confirm:disabled {
    opacity: 1;
    background: #40464f;
    color: #c1c9d1;
    border-color: transparent;
}
.lead__btn--quiet {
    color: var(--rack-muted, #b5bdc6);
    border-color: rgba(181, 189, 198, 0.3);
}
.lead__btn--armed {
    color: #f8c146;
    background: rgba(248, 193, 70, 0.14);
    border-color: rgba(248, 193, 70, 0.55);
}
.lead__answer {
    display: flex;
    gap: 0.5em;
    min-width: 0;
}
.lead__answer input {
    flex: 1 1 auto;
    min-width: 0;
    min-height: 2.2em;
    padding: 0 0.6em;
    border-radius: 2px;
    border: 1px solid rgba(244, 247, 255, 0.28);
    background: rgba(0, 0, 0, 0.25);
    color: inherit;
    font: inherit;
}
.lead__answer input:focus-visible {
    outline: 1px solid #42ffa8;
    outline-offset: 1px;
}
.lead__btn--send {
    color: #10151a;
    background: var(--color-accent-green, #93ffd4);
    border-color: var(--color-accent-green, #93ffd4);
}
.lead__btn--send:hover:not(:disabled) {
    background: var(--color-accent-green, #93ffd4);
    filter: brightness(1.08);
}
@media (hover: none) {
    .lead__btn,
    .lead__answer input {
        min-height: 44px;
    }
}
</style>
