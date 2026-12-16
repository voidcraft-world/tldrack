<template>
    <span
        class="sd-cmd"
        :class="{ 'sd-cmd--bare': bare, 'sd-cmd--copied': state === 'copied', 'sd-cmd--failed': state === 'failed' }"
        :title="title ?? command"
    >
        <code v-if="!bare" class="sd-cmd__text">{{ command }}</code>
        <button type="button" class="board-btn" :aria-label="`Copy ${command}`" :title="button_title" @click="copy">
            {{ LABELS[state] }}
        </button>
    </span>
</template>

<script setup lang="ts">
/**
 * A command the page cannot run, kept on screen with its COPY: a fix the bridge has no route for
 * (an install, a restart, a secret made in a terminal). The command is the visible text, so
 * nothing has to be remembered; `title` carries the sentence around it.
 *
 * The write runs inside the press, on the text already on screen: the clipboard's fallback needs
 * the click's user activation (`utils/clipboard-write.ts` owns the two routes). A browser that
 * refuses both says so on the button, and one click on the command selects all of it.
 *
 * `bare` is the COPY alone, for a row that already draws the line as its own words (a line for a
 * settings file, beside the file's name).
 */
import './settings-dense.css';

import { computed, onBeforeUnmount, ref } from 'vue';

import { write_clipboard } from '../utils/clipboard-write.ts';

type CopyState = 'idle' | 'copied' | 'failed';

const props = defineProps<{
    command: string;
    /** The sentence the command came in, for the well's title. Defaults to the command. */
    title?: string;
    /** Draw the button alone: the line is already on screen beside it. */
    bare?: boolean;
    /** Where the line is pasted, for the button's title. Defaults to a terminal. */
    into?: string;
}>();

/** How long the button says what happened before it reads COPY again. */
const SHOWN_MS = 1_800;
const LABELS: Readonly<Record<CopyState, string>> = { idle: 'COPY', copied: 'COPIED ✓', failed: 'NOT COPIED' };

const state = ref<CopyState>('idle');
let timer: number | null = null;

const button_title = computed(() => {
    if (state.value !== 'failed') return `Copy the line, to paste into ${props.into ?? 'a terminal'}`;
    const by_hand = props.bare ? 'Select the line beside this button' : 'Click the line to select it';
    return `This browser refused the clipboard. ${by_hand}, then copy it by hand.`;
});

function stop_timer(): void {
    if (timer !== null) window.clearTimeout(timer);
    timer = null;
}

async function copy(): Promise<void> {
    stop_timer();
    state.value = (await write_clipboard(props.command)) ? 'copied' : 'failed';
    timer = window.setTimeout(() => {
        state.value = 'idle';
        timer = null;
    }, SHOWN_MS);
}

onBeforeUnmount(stop_timer);
</script>
