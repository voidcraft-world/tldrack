<template>
    <!-- A press here is the fold's own: the row or card around it may toggle on one. -->
    <details v-if="!bare" class="am-paste" @click.stop @keydown.enter.stop>
        <summary class="am-paste__head" :title="title">{{ label }}</summary>
        <slot>
            <pre class="am-paste__text">{{ text }}</pre>
        </slot>
    </details>
    <div v-else class="am-paste__head am-paste__head--line" :title="title">{{ label }}</div>
</template>

<script setup lang="ts">
/**
 * A block of text folded to one quiet mono line, closed by default: a paste in a message (`AgentMessage.vue`) and the
 * parts of a harness message (`LayaNotice.vue`). A native `<details>`, so the keyboard and find-in-page work. Opened, it
 * is the text verbatim in a well that scrolls inside itself, or the default slot. `bare`: the line alone, where a press
 * belongs to what is around it.
 *
 * `.am-paste__text` is a name others hold: `recent-model.ts` `OWN_SCROLLERS` leaves the arrow keys to it.
 */
withDefaults(defineProps<{ label: string; title: string; text?: string; bare?: boolean }>(), { text: '', bare: false });
</script>

<style scoped>
/* Tokens: owned by laya-review.css — see the note there. */
.am-paste__head {
    display: inline-block;
    max-width: 100%;
    padding: 0 8px;
    border: 1px solid var(--lr-well-line);
    border-radius: 2px;
    color: var(--lr-ink-2);
    font: 0.72rem/1.6 var(--fui-mono);
    letter-spacing: 0.04em;
}
summary.am-paste__head {
    list-style: none;
    cursor: pointer;
    user-select: none;
}
summary.am-paste__head::-webkit-details-marker {
    display: none;
}
summary.am-paste__head::before {
    content: '▸ ';
}
.am-paste[open] > summary.am-paste__head::before {
    content: '▾ ';
}
summary.am-paste__head:hover {
    color: var(--lr-ink);
    border-color: var(--lr-rule);
}
summary.am-paste__head:focus-visible {
    outline: 2px solid var(--fui-accent);
    outline-offset: 1px;
}
/* `.am-paste` raises it over the markdown `pre` rule of the message around it (`AgentMessage.vue`). */
.am-paste > pre.am-paste__text {
    max-height: 24rem;
    margin: 0.35em 0 0;
    padding: 8px 10px;
    overflow: auto;
    overscroll-behavior: contain;
    border: 1px solid var(--lr-well-line);
    border-radius: 3px;
    background: var(--lr-well);
    color: var(--lr-ink-2);
    font: 0.8rem/1.5 var(--fui-mono);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
</style>
