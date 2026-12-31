<script setup lang="ts">
/** A single tab stop for the list. Arrow keys browse titles without moving the open detail. Enter opens the focused row. */
import { computed, nextTick, ref, watch } from 'vue';

import { recurring_text } from '../agent-rack/lessons-view.ts';
import CodeText from './CodeText.vue';
import { repository_name } from './fix-rows.ts';
import { ago, run_meta, type Card } from './lesson-cards.ts';
import { at_least, fix_text, one_line } from './problems-view.ts';

type Row = Card | (Pick<Card, 'key' | 'word' | 'hue' | 'line'> & { kind: 'idea'; meta: string });
const props = defineProps<{
    cards: readonly Row[];
    label?: string;
    current: string | null;
    whole: boolean;
}>();
const emit = defineEmits<{ open: [key: string] }>();
const at = computed(() => props.cards.findIndex(({ key }) => key === props.current));
const count = computed(() => at_least(props.cards.length, props.whole));
const PAGE = 100;
const most = ref(PAGE);
const rows = computed(() => props.cards.slice(0, Math.max(at.value + 1, most.value)));
const keys = computed(() => [...new Set(props.cards.flatMap((card) => (card.kind === 'lesson' ? [card.lesson.repository] : [])))]);
function meta(card: Row): string {
    if (card.kind === 'idea') return card.meta;
    if (card.kind === 'run') return run_meta(card.run);
    const { lesson } = card;
    const change = card.stage === 'fixed' ? lesson.applied : null;
    return [
        repository_name(lesson.repository, keys.value),
        change ? fix_text(change.link) : recurring_text(lesson),
        ago(change?.at ?? lesson.updated_at),
    ]
        .filter(Boolean)
        .join(' · ');
}

const box = ref<HTMLElement | null>(null);
const row = (i: number): HTMLElement | null => box.value?.querySelectorAll<HTMLElement>('button')[i] ?? null;
/** The box alone is moved: the page stays where it is. */
function follow(): void {
    const now = row(at.value);
    if (!box.value || !now) return;
    const { offsetTop: top, offsetHeight: height } = now;
    const { scrollTop, clientHeight } = box.value;
    if (top < scrollTop || top + height > scrollTop + clientHeight) box.value.scrollTop = top - (clientHeight - height) / 2;
}
watch(at, () => void nextTick(follow), { immediate: true });

const MOVES: Readonly<Record<string, (i: number, last: number) => number>> = {
    ArrowDown: (i, last) => Math.min(i + 1, last),
    ArrowUp: (i) => Math.max(i - 1, 0),
    ArrowRight: (i, last) => Math.min(i + 1, last),
    ArrowLeft: (i) => Math.max(i - 1, 0),
    Home: () => 0,
    End: (_, last) => last,
};
function move(event: KeyboardEvent, i: number): void {
    const next = MOVES[event.key]?.(i, rows.value.length - 1);
    if (next === undefined) return;
    event.preventDefault();
    row(next)?.focus();
}
</script>

<template>
    <section class="queue" :aria-label="label ?? 'Lessons and runs'">
        <h3 class="queue__at">{{ at < 0 ? count + ' listed' : at + 1 + ' of ' + count }}</h3>
        <div ref="box" class="queue__rows">
            <button
                v-for="(card, i) in rows"
                :key="card.key"
                type="button"
                class="queue__row"
                :data-item="card.key"
                :aria-current="i === at ? 'true' : undefined"
                :tabindex="i === Math.max(at, 0) ? 0 : -1"
                @click="emit('open', card.key)"
                @keydown="move($event, i)"
            >
                <span class="lesson-state" :data-hue="card.hue">{{ card.word }}</span>
                <span class="queue__line"><CodeText :text="one_line(card.line)" /></span>
                <span class="lessons__meta">{{ meta(card) }}</span>
            </button>
            <button v-if="cards.length > rows.length" type="button" class="rack-panel-action" data-act="more-lessons" @click="most += PAGE">
                SHOW MORE · {{ cards.length - rows.length }} NOT SHOWN
            </button>
        </div>
    </section>
</template>

<style scoped>
.queue {
    min-width: 0;
    background: var(--rack-surface);
    border: 1px solid color-mix(in srgb, var(--rack-muted) 35%, transparent);
    border-radius: 6px;
}
.queue__at {
    margin: 0;
    padding: 8px 14px;
    font-size: 14px;
    font-variant-numeric: tabular-nums;
}
.queue__rows {
    position: relative;
    max-height: 62vh;
    overflow-y: auto;
}
.queue__row {
    display: grid;
    grid-template-columns: max-content minmax(0, 1fr);
    align-items: start;
    gap: 5px 10px;
    width: 100%;
    padding: 12px 14px;
    border: 0;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 24%, transparent);
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.queue__row[aria-current] {
    background: var(--rack-raised);
    box-shadow: inset 3px 0 0 var(--fui-accent);
}
.queue__row:focus-visible {
    outline-offset: -3px;
}
.queue__line {
    display: -webkit-box;
    grid-column: 1 / -1;
    grid-row: 2;
    overflow: hidden;
    overflow-wrap: anywhere;
    font-size: 15px;
    font-weight: 550;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
}
.queue__row:hover .queue__line {
    text-decoration: underline;
}
.lessons__meta {
    min-width: 0;
    font-size: 13px;
    text-align: right;
    overflow-wrap: anywhere;
}
@media (max-width: 899.98px) {
    .queue__rows {
        max-height: 25vh;
    }
}
</style>
