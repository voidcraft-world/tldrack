<template>
    <p v-if="read?.request" class="lrt-part" :title="REQUEST_TITLE">
        <span class="lrt-head">REQUEST · AS LAYA READ IT</span>{{ read.request }}
    </p>
    <p v-if="read?.facts" class="lrt-part lrt-part--facts" :title="FACTS_TITLE">
        <span class="lrt-head">WHAT THE TURN DID</span>{{ read.facts }}
    </p>
    <AgentMessage :text="read?.reply ?? text" mode="full" />
</template>

<script setup lang="ts">
/**
 * A card's text as Laya read it. A verdict that read the turn in parts (`read`: owned by
 * plugins/laya/laya_bridge/review_data.py `read_of` — see the note there) draws the request and the facts line it
 * read as quiet lines above the reply, so the reply renders as the message it is and never under a `Request:` label
 * of Laya's input. Without `read` (an older bridge, a verdict that did not split it) the text draws whole, as before.
 */
import type { ReviewRead } from '@tldrack/schemas/laya-review.ts';

import AgentMessage from './AgentMessage.vue';

withDefaults(defineProps<{ text: string; read?: ReviewRead | null }>(), { read: null });

const REQUEST_TITLE = 'The request that opened this turn, as much of it as Laya read beside the reply';
const FACTS_TITLE = 'What the turn ran and changed, as Laya read it beside the reply';
</script>

<style scoped>
/* Tokens: owned by laya-review.css — see the note there. */
.lrt-part {
    margin: 0 0 10px;
    padding: 6px 10px;
    border-radius: 3px;
    background: var(--lr-tint);
    color: var(--lr-ink-2);
    font-size: 0.88rem;
    line-height: 1.5;
    overflow-wrap: anywhere;
}
.lrt-part--facts {
    font-family: var(--fui-mono);
    font-size: 0.8rem;
}
.lrt-head {
    display: block;
    margin-bottom: 2px;
    color: var(--lr-ink-3);
    font-family: var(--lr-sans);
    font-size: 0.7rem;
    font-weight: 700;
    letter-spacing: 0.06em;
}
</style>
