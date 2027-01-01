<script setup lang="ts">
/**
 * The "…" of a bar: what is wanted now and then, out of sight until it is pressed. Its contents are drawn only while it is open. It
 * closes on Escape, on a press outside it, and when the keyboard leaves it, and gives the focus back where it took it.
 *
 * It is a button that shows more buttons, and says so (`aria-expanded`). It is no `menu`: a pick of a number is in it too.
 */
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue';

import { mdiDotsHorizontal } from '../config/icons.ts';
import PathIcon from './PathIcon.vue';

defineProps<{
    /** Something in it is not as it is by default. */
    marked?: boolean;
}>();
const is_open = defineModel<boolean>('open', { default: false });

const root = ref<HTMLElement | null>(null);
const button = ref<HTMLButtonElement | null>(null);
const focus = (): void => button.value?.focus();
function close(): void {
    is_open.value = false;
    // The item that was pressed goes away with the rest.
    void nextTick(focus);
}
defineExpose({ close, focus });

function pressed_outside(event: Event): void {
    if (is_open.value && !root.value?.contains(event.target as Node)) is_open.value = false;
}
/** To nowhere is a button that was disabled under the focus, or another window: the operator is still here. */
function left(event: FocusEvent): void {
    if (event.relatedTarget && !root.value?.contains(event.relatedTarget as Node)) is_open.value = false;
}
onMounted(() => document.addEventListener('pointerdown', pressed_outside));
onBeforeUnmount(() => document.removeEventListener('pointerdown', pressed_outside));
</script>

<template>
    <div ref="root" class="more" @keydown.esc="is_open && close()" @focusout="left">
        <button
            ref="button"
            type="button"
            class="rack-panel-action more__button"
            :class="{ 'more__button--marked': marked }"
            aria-label="More"
            title="More"
            :aria-expanded="is_open"
            data-act="more"
            @click="is_open = !is_open"
        >
            <PathIcon :path="mdiDotsHorizontal" />
        </button>
        <div v-if="is_open" class="more__items" role="group" aria-label="More"><slot></slot></div>
    </div>
</template>

<style scoped>
.more {
    position: relative;
}
.problems .more__button {
    width: 36px;
    min-height: 36px;
    padding: 0;
}
.problems .more__button[aria-expanded='true'],
.problems .more__button--marked {
    border-color: var(--fui-accent);
    background: var(--rack-raised);
}
.more__items {
    position: absolute;
    z-index: 3;
    top: calc(100% + 5px);
    right: 0;
    box-sizing: border-box;
    width: 250px;
    max-width: calc(100vw - 28px);
    padding: 5px;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 45%, transparent);
    border-radius: 6px;
    background: var(--rack-surface);
    box-shadow: 0 10px 28px rgb(0 0 0 / 18%);
}
@media (max-width: 599.98px) {
    .problems .more__button {
        width: 44px;
        min-height: 44px;
    }
}
</style>
