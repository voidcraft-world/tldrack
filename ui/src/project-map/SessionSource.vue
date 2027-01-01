<script setup lang="ts">
/** How a card stands and the conversation it came from. Opening it is what asks the bridge to settle the card. */
import { computed, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import type { MapCardSessionReply } from '@tldrack/schemas/map-cards.ts';
import type { Result, SourceRef } from '@tldrack/schemas/project-map.ts';
import { is_local_access_blocked } from '../engine/terminal/local-network-gate.ts';
import { card_call, DOUBTS, SETTLED, WAITS } from './card-client.ts';
import { MapFailure } from './client.ts';

const props = defineProps<{ record: Result }>();
const emit = defineEmits<{
    inspect: [source: SourceRef, event: MouseEvent];
    select: [id: string];
    refresh: [];
    failed: [error: unknown];
}>();
const session = shallowRef<MapCardSessionReply>();
const failed = ref(false);
const pending = new AbortController();
const ending = computed(() => session.value?.ending);
const others = computed(() => session.value?.cards.filter(({ id }) => id !== props.record.id) ?? []);
const time = (at: number) => new Date(at * 1000).toLocaleString();

async function read(): Promise<void> {
    failed.value = false;
    try {
        const reply = await card_call('session', { project: props.record.project, card: props.record.id }, pending.signal);
        if (pending.signal.aborted) return;
        if (reply.card !== props.record.id) throw new MapFailure('fault');
        session.value = reply;
    } catch (error) {
        if (pending.signal.aborted) return;
        if (
            is_local_access_blocked(error) ||
            (error instanceof MapFailure && ['off', 'unknown_project', 'unknown_ref', 'unplaced', 'no_session'].includes(error.code))
        )
            emit('failed', error);
        else failed.value = true;
    }
}
onMounted(read);
onUnmounted(() => pending.abort());
</script>

<template>
    <section class="session" aria-label="Card standing and session">
        <template v-if="!session">
            <p>Turn card · {{ record.card?.standing }}</p>
            <p v-if="!failed" role="status">Checking what this card rests on…</p>
            <p v-else role="alert">Could not check what this card rests on. <button @click="read">Retry</button></p>
        </template>
        <template v-else>
            <p>
                <strong>Turn card · {{ ending?.standing ?? 'words removed' }}</strong>
                {{ ending?.by ? SETTLED[ending.by] : ending?.wait ? WAITS[ending.wait] : '' }}
            </p>
            <p v-if="ending?.doubt" class="doubt" role="alert">{{ DOUBTS[ending.doubt] }} The card is kept as it was.</p>
            <p v-if="ending?.by">Settled means that the work ended. What the card says is still the session's own claim.</p>
            <button v-if="ending && ending.standing !== record.card?.standing" @click="emit('refresh')">Show the updated card</button>
            <h3>Session</h3>
            <p v-if="session.place === null">
                The session ledger {{ session.coverage.state === 'missing' ? 'does not have this turn' : 'is unavailable' }}. Only this card
                can be shown.
            </p>
            <p v-else>
                Turn {{ session.place }} of {{ session.turns
                }}<template v-if="session.asked_at !== null"> · asked {{ time(session.asked_at) }}</template
                ><template v-if="session.ended_at !== null"> · ended {{ time(session.ended_at) }}</template
                ><template v-if="session.resumed"> · resumed {{ session.resumed }}×</template>
            </p>
            <button @click="emit('inspect', session.source, $event)">Open the turn · pin what the card left out</button>
            <template v-if="others.length">
                <p>Other cards of this session{{ session.cut ? ', the nearest ones' : '' }}</p>
                <button v-for="card in others" :key="card.id" class="other" @click="emit('select', card.id)">
                    {{ card.title }} · {{ card.standing ?? 'words removed' }}
                </button>
            </template>
            <p class="limits">Only what a turn put on its own card is here. The rest of the conversation was not searched for ideas.</p>
        </template>
    </section>
</template>

<style scoped>
.session {
    display: grid;
    justify-items: start;
    gap: 8px;
    margin: 12px 0;
    padding: 12px 0;
    border-block: 1px solid var(--line);
}
.session :is(p, h3) {
    margin: 0;
}
h3 {
    font-size: 1rem;
    color: var(--fui-accent);
}
button {
    text-align: left;
}
.doubt {
    border-inline-start: 3px solid currentColor;
    padding: 8px 12px;
    background: var(--rack-base);
}
.limits {
    color: var(--rack-muted);
}
</style>
