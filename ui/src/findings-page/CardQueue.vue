<script setup lang="ts">
/**
 * What waits in LESSONS: "3 of 12", and a numbered square for each card in the hue of its state. Their order: owned by
 * `lesson-cards.ts` — see the note there.
 *
 * TWO HUNDRED OF THEM STAY USABLE. The squares are one stop of the Tab key, and the arrows, Home and End move among them. More than a
 * few rows scroll in a box of their own, which follows the card. From SHOW_STATES on, a button for each state leads to its first card.
 */
import { computed, nextTick, ref, watch } from 'vue';

import { stage_counts, stage_word, type Card, type CardStage } from './lesson-cards.ts';
import { at_least, one_line } from './problems-view.ts';

/** About one row of squares: from there on they are more than can be told apart at a glance. */
const SHOW_STATES = 24;

const props = defineProps<{
    cards: readonly Card[];
    /** The card that is shown. It may be one that does not wait. */
    current: string | null;
    /** All of what waits was read. */
    whole: boolean;
}>();
const emit = defineEmits<{ open: [key: string] }>();

const at = computed(() => props.cards.findIndex(({ key }) => key === props.current));
const states = computed(() => (props.cards.length > SHOW_STATES ? stage_counts(props.cards) : []));
const count = computed(() => at_least(props.cards.length, props.whole));
function open_first(stage: CardStage): void {
    const first = props.cards.find((card) => card.stage === stage);
    if (first) emit('open', first.key);
}

const box = ref<HTMLElement | null>(null);
const square = (i: number): HTMLElement | null => box.value?.querySelectorAll<HTMLElement>('button')[i] ?? null;
/** The box alone is moved: the page stays where it is. */
function follow(): void {
    const now = square(at.value);
    if (!box.value || !now) return;
    const { offsetTop: top, offsetHeight: height } = now;
    const { scrollTop, clientHeight } = box.value;
    if (top < scrollTop || top + height > scrollTop + clientHeight) box.value.scrollTop = top - (clientHeight - height) / 2;
}
watch(at, () => void nextTick(follow), { immediate: true });

const MOVES: Readonly<Record<string, (i: number, last: number) => number>> = {
    ArrowRight: (i, last) => Math.min(i + 1, last),
    ArrowLeft: (i) => Math.max(i - 1, 0),
    Home: () => 0,
    End: (_, last) => last,
};
function move(event: KeyboardEvent, i: number): void {
    const next = MOVES[event.key]?.(i, props.cards.length - 1);
    if (next === undefined) return;
    event.preventDefault();
    square(next)?.focus();
}
</script>

<template>
    <div class="queue">
        <h3 class="queue__at">{{ at < 0 ? `${count} ${cards.length === 1 ? 'waits' : 'wait'} for you` : `${at + 1} of ${count}` }}</h3>
        <div v-if="states.length" class="queue__states" role="group" aria-label="States">
            <button
                v-for="one in states"
                :key="one.stage"
                type="button"
                class="queue__state"
                :data-state="one.stage"
                :data-hue="cards.find(({ stage }) => stage === one.stage)?.hue"
                @click="open_first(one.stage)"
            >
                {{ stage_word(one.stage) }} · {{ one.count }}
            </button>
        </div>
        <div ref="box" class="queue__squares" role="group" aria-label="What waits for you">
            <button
                v-for="(card, i) in cards"
                :key="card.key"
                type="button"
                class="queue__square"
                :data-square="card.key"
                :data-hue="card.hue"
                :aria-current="i === at ? 'true' : undefined"
                :aria-label="`${i + 1}: ${card.word}. ${one_line(card.line, 120)}`"
                :title="`${card.word}: ${one_line(card.line, 200)}`"
                :tabindex="i === Math.max(at, 0) ? 0 : -1"
                @click="emit('open', card.key)"
                @keydown="move($event, i)"
            >
                {{ i + 1 }}
            </button>
        </div>
    </div>
</template>

<style scoped>
.queue {
    margin-bottom: 12px;
}
.queue__at {
    margin: 0 0 8px;
    font-size: 16px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
}
.queue__states {
    display: flex;
    flex-wrap: wrap;
    gap: 2px 14px;
    margin-bottom: 6px;
}
.queue__state {
    min-height: 28px;
    padding: 0;
    border: 0;
    background: none;
    color: var(--lesson-hue);
    font: inherit;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
}
.queue__state:hover {
    text-decoration: underline;
}
/* Three rows, and a part of the next one to say that there is more. */
.queue__squares {
    position: relative;
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    max-height: 124px;
    padding: 3px;
    margin: -3px;
    overflow-y: auto;
}
.queue__square {
    min-width: 30px;
    height: 30px;
    padding: 0 5px;
    border: 2px solid var(--lesson-hue);
    border-radius: 4px;
    background: transparent;
    color: var(--lesson-hue);
    font: inherit;
    font-size: 13px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    cursor: pointer;
}
.queue__square[data-hue='idle'] {
    border-color: var(--rack-muted);
    color: var(--rack-text);
}
.queue__square[aria-current] {
    border-color: var(--lesson-hue);
    background: var(--lesson-hue);
    color: var(--rack-surface);
}
@media (max-width: 599.98px) {
    .queue__state {
        min-height: 44px;
    }
    .queue__squares {
        max-height: 124px;
    }
    .queue__square {
        min-width: 44px;
        height: 44px;
    }
}
</style>
