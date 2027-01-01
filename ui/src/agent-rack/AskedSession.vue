<script setup lang="ts">
/**
 * In the terminal's place, while the address asks for a session that the rack does not have: which one, what is known of it, and that
 * nothing was opened instead. What each state means: owned by `asked-session.ts` — see the note there.
 *
 * The two ways on are the rack's own: ↺ CLOSED, which can bring a closed session's conversation back, and the search of every
 * conversation. Neither is a link to THE conversation, because the ledger does not know a session by its name.
 */
import type { AskedView } from './asked-session.ts';

defineProps<{ asked: AskedView; closed: boolean }>();
const emit = defineEmits<{ (event: 'open' | 'closed' | 'history'): void }>();
</script>

<template>
    <section class="asked" :class="{ 'asked--late': asked.state === 'looking' }" aria-label="The session this link asks for">
        <div role="status">
            <template v-if="asked.state === 'looking'">
                <h2>Looking for {{ asked.session }}</h2>
                <p>The bridge has not said yet whether it is running.</p>
            </template>
            <template v-else-if="asked.state === 'starting'">
                <h2>{{ asked.session }} is starting</h2>
                <p>It opens here when it is ready.</p>
            </template>
            <template v-else-if="asked.state === 'later'">
                <h2>{{ asked.session }} may be another session now</h2>
                <p>The one this link asks for was not running. A session with that name is running now. It was not opened.</p>
            </template>
            <template v-else>
                <h2>{{ asked.session }} is not running</h2>
                <p>This link asks for a session that the rack does not have. No other session was opened in its place.</p>
            </template>
        </div>
        <div v-if="asked.state === 'later' || asked.state === 'ended'" class="asked__ways">
            <button v-if="asked.state === 'later'" type="button" @click="emit('open')">Open {{ asked.session }}</button>
            <button v-if="closed" type="button" @click="emit('closed')">Recently closed sessions</button>
            <button type="button" @click="emit('history')">Search conversations for this name</button>
        </div>
    </section>
</template>

<style scoped>
.asked {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 20px;
    padding: 24px;
    overflow: auto;
    text-align: center;
    background: var(--rack-base, #181a1d);
    color: var(--fui-text, #e4e7eb);
    font-family: Roboto, sans-serif;
}
/* A list is there in milliseconds as a rule: words that come and go at once only flicker. */
.asked--late {
    animation: asked-in 0s 0.5s both;
}
@keyframes asked-in {
    from {
        visibility: hidden;
    }
}
h2 {
    margin: 0 0 8px;
    font-size: 1.15rem;
    font-weight: 500;
    overflow-wrap: anywhere;
}
p {
    max-width: 46ch;
    margin: 0 auto;
    font-size: 0.9rem;
    line-height: 1.5;
    color: var(--fui-muted, #adb2bc);
}
.asked__ways {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 10px;
}
.asked__ways button {
    max-width: 100%;
    min-height: 36px;
    padding: 6px 14px;
    overflow-wrap: anywhere;
    color: inherit;
    background: transparent;
    border: 1px solid var(--rack-border, #373a40);
    border-radius: 6px;
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
}
.asked__ways button:hover {
    background: #ffffff0d;
}
@media (pointer: coarse) {
    .asked__ways button {
        min-height: 44px;
    }
}
</style>
