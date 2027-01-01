<script setup lang="ts">
/**
 * Someone's own words, shown WHOLE up to `lines` lines. Past that they are cut at the cap with a
 * fade, and a button under them says how many lines are hidden and opens them in place.
 *
 * WHY NOT A BOX THAT SCROLLS. A scroll box inside a pane that hides its scrollbars looks exactly
 * like text that ends: nothing says there is more below, so a reader answers on half a paragraph.
 * A cut the reader can see, with a count and one press to undo it, cannot be taken for the end.
 * `lines: 0` never cuts: a surface built for reading shows everything.
 *
 * The cap is measured: owned by `hidden-lines.ts` — see the note there. Sizes are in `em`, so the cap
 * follows whatever type size the surface around it sets.
 */
import { computed, ref, watch } from 'vue';

import { LINE, use_hidden_lines } from './hidden-lines.ts';

const props = defineProps<{ text: string; lines: number }>();

const body = ref<HTMLElement | null>(null);
/** Lines past the cap, with the text laid out at this width. 0: it fits. */
const hidden = use_hidden_lines(
    body,
    () => props.lines,
    () => props.text
);
const open = ref(false);
const cut = computed(() => hidden.value > 0 && !open.value);
// A text that changed under an open block starts cut again.
watch(
    () => [props.text, props.lines],
    () => (open.value = false)
);
</script>

<template>
    <div class="xt">
        <p
            ref="body"
            class="xt__body"
            @focusin="open = true"
            :class="{ 'xt__body--cut': cut }"
            :style="{ '--xt-lines': lines, '--xt-line': LINE }"
        >
            <slot>{{ text }}</slot>
        </p>
        <button
            v-if="hidden > 0"
            type="button"
            class="xt__more"
            :aria-expanded="open"
            :title="open ? 'Cut it back to the first lines' : 'Show the whole text here'"
            @click.stop="open = !open"
        >
            {{ open ? 'SHOW LESS' : `SHOW ALL · ${hidden} MORE ${hidden === 1 ? 'LINE' : 'LINES'}` }}
        </button>
    </div>
</template>

<style scoped>
.xt {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 0.35em;
    min-width: 0;
}
/* The newlines the writer wrote are kept. */
.xt__body {
    align-self: stretch;
    min-width: 0;
    margin: 0;
    white-space: pre-line;
    overflow-wrap: anywhere;
    line-height: var(--xt-line);
}
.xt__body--cut {
    max-height: calc(var(--xt-lines) * var(--xt-line) * 1em);
    overflow: hidden;
    mask-image: linear-gradient(to bottom, #000 calc(100% - 2.4em), transparent);
}
.xt__more {
    min-height: 2em;
    padding: 0 0.7em;
    border-radius: 2px;
    border: 1px solid rgba(147, 255, 212, 0.4);
    background: transparent;
    color: var(--color-accent-green, #93ffd4);
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-size: 0.84em;
    letter-spacing: 0.08em;
    cursor: pointer;
}
.xt__more:hover {
    background: rgba(147, 255, 212, 0.1);
}
.xt__more:focus-visible {
    outline: 1px solid #42ffa8;
    outline-offset: 2px;
}
@media (hover: none) {
    .xt__more {
        min-height: 44px;
    }
}
</style>
