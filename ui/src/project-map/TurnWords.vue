<script setup lang="ts">
/** What was said in one turn, for the operator to pin a point that its card left out. Nothing here is stored, and choosing a message
 *  only says where the pin comes from: its words stay out of the draft. */
import { onUnmounted, ref, shallowRef } from 'vue';
import type { MapTurnWordsReply } from '@tldrack/schemas/map-cards.ts';
import { card_call } from './card-client.ts';

const props = defineProps<{ project: string; source: string; chosen: number | null }>();
const emit = defineEmits<{ choose: [seq: number] }>();
const names = { human: 'Prompt', agent: 'Agent', machine: 'System', peer: 'Other agent' } as const;
const words = shallowRef<MapTurnWordsReply>();
const reading = ref(false);
const failed = ref(false);
const pending = new AbortController();

async function read(): Promise<void> {
    if (reading.value) return;
    reading.value = true;
    failed.value = false;
    try {
        const reply = await card_call('words', { project: props.project, source: props.source }, pending.signal);
        if (!pending.signal.aborted) words.value = reply;
    } catch {
        if (!pending.signal.aborted) failed.value = true;
    } finally {
        reading.value = false;
    }
}
onUnmounted(() => pending.abort());
</script>

<template>
    <section aria-label="Messages of this turn">
        <button v-if="!words" :disabled="reading" @click="read">
            {{ reading ? 'Reading messages…' : 'Read the messages of this turn' }}
        </button>
        <p v-if="failed" role="alert">Could not read the messages. Try again.</p>
        <template v-if="words">
            <p v-if="!words.messages.length">
                {{
                    ['covered', 'partial'].includes(words.coverage.state)
                        ? 'No messages in this turn.'
                        : 'The session ledger has no messages of this turn.'
                }}
            </p>
            <p v-else>
                {{ words.cut ? 'The last messages of this turn. ' : '' }}Choose the message that holds the point, then pin it in your own
                words.
            </p>
            <ol>
                <li v-for="message in words.messages" :key="message.seq">
                    <button :aria-pressed="chosen === message.seq" @click="emit('choose', message.seq)">
                        {{ names[message.role] }} · message {{ message.seq }}{{ chosen === message.seq ? ' · chosen' : '' }}
                    </button>
                    <pre>{{ message.text }}{{ message.cut ? '…' : '' }}</pre>
                </li>
            </ol>
        </template>
    </section>
</template>

<style scoped>
ol {
    margin: 0;
    padding: 0;
    list-style: none;
}
pre {
    font: 14px/1.6 var(--fui-mono);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    margin: 4px 0 14px;
    padding: 12px;
    background: var(--rack-base);
    user-select: text;
}
button[aria-pressed='true'] {
    font-weight: 700;
    outline: 2px solid var(--fui-accent);
}
</style>
