<script setup lang="ts">
/**
 * MESSAGES: what the rack's sessions sent to each other (`tldrack tell`), newest first, to read and nothing to press. The wire and
 * what each state means: owned by `schemas/src/session-tells.ts` — see the note there.
 *
 * It asks only while its tab is shown and the page is looked at. A list that was read stays through one read that failed: a bridge
 * that restarts misses one. After the second the page says so, above what it has.
 */
import { ref, shallowRef } from 'vue';

import {
    SESSION_TELLS_ROUTE,
    TELLS_SHOWN_MAX,
    session_tells_reply_schema,
    type SessionTellsReply,
} from '@tldrack/schemas/session-tells.ts';

import { create_plugin_poller, fetch_or_absent, fetch_plugin_state, type PluginPoller } from '../agent-rack/plugin-poller.ts';
import MessageRow from './MessageRow.vue';
import { poll_while_mounted } from './poll-while-mounted.ts';
import { base_url } from './use-section.ts';

const emit = defineEmits<{ gone: [] }>();

const TELLS_POLL_MS = 5_000;

interface Read {
    /** The last answer. */
    reply: SessionTellsReply | null;
    /** `missed`: one read failed since. `failed`: more did, or there was no answer yet. `absent`: this bridge has no messages. */
    trouble: 'missed' | 'failed' | 'absent' | null;
}

const read = shallowRef<Read | null>(null);
const now_ms = ref(Date.now());

const poller: PluginPoller<Read> = create_plugin_poller<Read>({
    fetch: async (do_fetch) => {
        const reply = await fetch_or_absent(
            (asked) =>
                fetch_plugin_state(base_url, SESSION_TELLS_ROUTE, (body) => session_tells_reply_schema.safeParse(body).data ?? null, asked),
            do_fetch
        );
        now_ms.value = Date.now();
        if (reply) return { reply, trouble: null };
        if (reply === null) return { reply: null, trouble: 'absent' };
        const last = poller.state();
        return { reply: last?.reply ?? null, trouble: last?.reply && last.trouble === null ? 'missed' : 'failed' };
    },
    signature: (state) => JSON.stringify(state),
    on_change: () => {
        read.value = poller.state();
        if (read.value?.reply?.enabled === false) emit('gone');
    },
    wanted: () => !document.hidden,
    poll_interval_ms: TELLS_POLL_MS,
});
poll_while_mounted(poller);
</script>

<template>
    <div class="messages">
        <p v-if="read === null" class="messages__line" role="status">reading…</p>
        <p v-else-if="read.trouble === 'absent'" class="messages__line" role="status">This bridge is older and has no messages.</p>
        <p v-else-if="read.trouble === 'failed'" class="messages__line messages__line--failed" role="alert">
            The messages cannot be read. Trying again.
        </p>
        <template v-if="read?.reply">
            <p v-if="!read.reply.enabled" class="messages__line" role="status">Session messages is off.</p>
            <p v-else-if="!read.reply.tells.length" class="messages__line" role="status">No messages yet.</p>
            <ul v-else class="messages__list" aria-label="Messages, newest first">
                <MessageRow v-for="tell in read.reply.tells" :key="tell.id" :tell="tell" :now_ms="now_ms" />
            </ul>
            <p v-if="read.reply.tells.length === TELLS_SHOWN_MAX" class="messages__line">The newest {{ TELLS_SHOWN_MAX }}.</p>
        </template>
    </div>
</template>

<style scoped>
.messages {
    margin-top: 12px;
}
.messages__line {
    margin: 8px 2px;
    color: var(--rack-muted);
}
.messages .messages__line--failed {
    margin-bottom: 12px;
    padding-left: 10px;
    border-left: 3px solid var(--fui-warn);
    color: var(--fui-warn);
}
.messages__list {
    margin: 0;
    padding: 0;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 35%, transparent);
    border-radius: 6px;
    background: var(--rack-surface);
    list-style: none;
}
</style>
