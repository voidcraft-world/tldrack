<template>
    <div class="ln">
        <p class="ln-line">{{ notice.summary ?? 'A notice with no summary' }}</p>
        <p v-if="notice.event" class="ln-event">{{ notice.event }}</p>
        <TextFold v-for="f in notice.folds" :key="f.key" :label="f.label" :title="f.title" :text="f.text">
            <AgentMessage v-if="f.key === 'report'" class="ln-report" :text="f.text" mode="full" whole report />
        </TextFold>
    </div>
</template>

<script setup lang="ts">
/**
 * A message the harness typed into the conversation (a hook's checks, a background job, a monitor): what happened on one
 * line, everything else folded under it. How it is read, and why it folds: owned by `machine-notice.ts` — see the note
 * there. An agent's report renders as any agent's message does; output stays verbatim.
 */
import AgentMessage from './AgentMessage.vue';
import TextFold from './TextFold.vue';
import type { MachineNotice } from './machine-notice.ts';

defineProps<{ notice: MachineNotice }>();
</script>

<style scoped>
/* Tokens: owned by laya-review.css — see the note there. Secondary ink: it is context, never the message to grade. */
.ln {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 6px;
    min-width: 0;
    color: var(--lr-ink-2);
}
.ln > * {
    max-width: 100%;
}
.ln-line,
.ln-event {
    margin: 0;
}
.ln-event {
    font: 0.8rem/1.5 var(--fui-mono);
    white-space: pre-wrap;
}
.ln-report {
    margin-top: 6px;
    padding-left: 10px;
    border-left: 2px solid var(--lr-well-line);
}
</style>
