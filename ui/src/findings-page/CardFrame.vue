<script setup lang="ts">
/**
 * One card of LESSONS: its state on top, what it says, and the buttons under it, each with its key. A form can take the place of the
 * buttons (`foot`). What can be pressed, and what a key stands for: owned by `lesson-cards.ts` — see the notes there.
 */
import type { Card, CardAct, CardPress } from './lesson-cards.ts';

defineProps<{
    card: Card;
    /** What is said after its state. */
    beside?: string;
    presses: readonly CardPress[];
    /** The button that its first press armed. */
    armed: CardAct | null;
    /** What cannot be pressed now. */
    off: (act: CardAct) => boolean;
}>();
const emit = defineEmits<{ press: [act: CardAct] }>();
/** What gets the focus is not left under the buttons, which stay in sight. Not on a click: the page would move under it. */
function in_sight({ target }: FocusEvent): void {
    const at = target as HTMLElement;
    if (at.closest('.card__body') && (at.id === 'lesson-card-title' || at.matches(':focus-visible')))
        at.scrollIntoView?.({ block: 'nearest' });
}
/** `said`: why a press was refused, or cannot be made. It is by the buttons, which stay in sight. */
defineSlots<{ default: () => unknown; said?: () => unknown; foot?: () => unknown }>();
</script>

<template>
    <article class="card" :data-card="card.key" :data-stage="card.stage" aria-labelledby="lesson-card-title" @focusin="in_sight">
        <div class="card__body">
            <p id="lesson-card-state" class="card__state lesson-state" :data-hue="card.hue">
                {{ card.word }}<span v-if="beside" class="card__beside">{{ beside }}</span>
            </p>
            <slot />
        </div>
        <footer v-if="$slots.foot || presses.length" class="card__foot">
            <!-- It is there from the start, so that what is put in it is read out. -->
            <div class="card__said" role="status"><slot name="said" /></div>
            <slot name="foot">
                <button
                    v-for="one in presses"
                    :key="one.act"
                    type="button"
                    class="card__press"
                    :class="{
                        'card__press--main': one.main,
                        'card__press--armed': armed === one.act,
                        'card__press--skip': one.act === 'skip',
                    }"
                    :data-act="one.act"
                    :title="one.about"
                    :aria-keyshortcuts="one.key"
                    :disabled="off(one.act)"
                    @click="emit('press', one.act)"
                >
                    {{ one.text }}{{ armed === one.act ? '? PRESS AGAIN' : '' }}<kbd v-if="one.key" aria-hidden="true">{{ one.key }}</kbd>
                </button>
            </slot>
        </footer>
    </article>
</template>

<style scoped>
.card {
    border: 1px solid color-mix(in srgb, var(--rack-muted) 45%, transparent);
    border-radius: 6px;
    background: var(--rack-surface);
}
.card__body {
    padding: 22px 26px 12px;
}
.card__state {
    margin: 0 0 14px;
}
.card__beside {
    color: var(--rack-muted);
    font-weight: 400;
}
.card__beside::before {
    content: '·';
    margin: 0 6px;
}
/* A long lesson is decided about without scrolling to its end. */
.card__foot {
    position: sticky;
    bottom: 0;
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    padding: 12px 26px;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 35%, transparent);
    border-radius: 0 0 6px 6px;
    background: var(--rack-surface);
}
.card__said {
    display: flex;
    flex: 1 0 100%;
    flex-direction: column;
    gap: 6px;
    font-size: 15px;
    overflow-wrap: anywhere;
}
/* It takes no line while it says nothing, and stays for a screen reader. */
.card__said:not(:has(p)) {
    position: absolute;
}
.card__said > :deep(p) {
    margin: 0;
}
/* As high as the buttons under it (`in_sight`). */
.card__body :deep(:is(h3, textarea, summary, a, button)) {
    scroll-margin-bottom: 170px;
}
.card__foot :deep(.card__press) {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 12px;
    min-height: 44px;
    padding: 6px 18px;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 70%, transparent);
    border-radius: 4px;
    background: transparent;
    color: var(--rack-text);
    font: inherit;
    font-size: 15px;
    font-weight: 600;
    letter-spacing: 0.05em;
    cursor: pointer;
}
.card__foot :deep(.card__press:hover:not(:disabled)) {
    background: var(--rack-raised);
}
.card__foot :deep(.card__press--main) {
    background: var(--color-accent-green, #93ffd4);
    border-color: transparent;
    color: var(--rack-base);
}
.card__foot :deep(.card__press--main:hover:not(:disabled)) {
    background: color-mix(in srgb, var(--color-accent-green, #93ffd4) 85%, var(--rack-base));
}
.card__foot :deep(.card__press--armed),
.card__foot :deep(.card__press--armed:hover:not(:disabled)) {
    background: transparent;
    border-color: var(--fui-warn);
    color: var(--fui-warn);
}
.card__foot :deep(.card__press--skip) {
    margin-left: auto;
}
.card__foot :deep(.card__press:disabled) {
    cursor: not-allowed;
    opacity: 0.45;
}
kbd {
    min-width: 12px;
    padding: 1px 5px;
    border: 1px solid currentColor;
    border-radius: 3px;
    font: 600 13px var(--fui-mono);
    text-align: center;
    text-transform: uppercase;
}
/* A phone has no keys to show, and every button is as wide as a thumb needs. */
@media (max-width: 599.98px) {
    .card__body {
        padding: 16px 14px 8px;
    }
    .card__foot {
        position: static;
        padding: 10px 14px;
    }
    .card__foot :deep(.card__press) {
        flex: 1 1 40%;
        padding: 6px 10px;
    }
    kbd {
        display: none;
    }
}
</style>
