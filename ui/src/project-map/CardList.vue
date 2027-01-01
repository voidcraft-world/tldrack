<script setup lang="ts">
/** The cards that turns of a project left, including cards outside the daily digest. */
import { onMounted, onUnmounted, ref, shallowRef } from 'vue';
import type { MapCardRow } from '@tldrack/schemas/map-cards.ts';
import { MAP_LINE_MAX } from '@tldrack/schemas/project-map.ts';
import { is_local_access_blocked } from '../engine/terminal/local-network-gate.ts';
import { card_call, day_edge } from './card-client.ts';
import { MapFailure } from './client.ts';
import type { CardFilter } from './selection.ts';

const props = defineProps<{ project: string; selected: string | null }>();
const emit = defineEmits<{ select: [id: string, rev: number]; failed: [error: unknown] }>();
const filter = defineModel<CardFilter>({ required: true });
const rows = shallowRef<MapCardRow[]>([]);
const next = shallowRef<{ rev: number; before: number }>();
const state = ref<'reading' | 'ready' | 'failed'>('reading');
let rev = 0;
let asked = { ...filter.value };
let pending: AbortController | undefined;

async function read(more = false): Promise<void> {
    pending?.abort();
    pending = new AbortController();
    const { signal } = pending;
    state.value = 'reading';
    if (!more) {
        asked = { ...filter.value };
        rows.value = [];
        next.value = undefined;
    }
    try {
        const reply = await card_call(
            'cards',
            {
                project: props.project,
                title: asked.title.trim() || null,
                evidence: asked.evidence.trim() || null,
                since: day_edge(asked.since, false),
                until: day_edge(asked.until, true),
                ...next.value,
            },
            signal
        );
        if (signal.aborted) return;
        if (more && rev !== reply.rev) throw new MapFailure('fault');
        rev = reply.rev;
        rows.value = [...rows.value, ...reply.cards];
        next.value = reply.next_before === null ? undefined : { rev: reply.rev, before: reply.next_before };
        state.value = 'ready';
    } catch (error) {
        if (signal.aborted) return;
        if (
            is_local_access_blocked(error) ||
            (error instanceof MapFailure && ['off', 'unknown_project', 'unplaced', 'no_session'].includes(error.code))
        )
            emit('failed', error);
        else state.value = 'failed';
    }
}
onMounted(() => read());
onUnmounted(() => pending?.abort());
</script>

<template>
    <form @submit.prevent="read()">
        <label>Title<input v-model="filter.title" :maxlength="MAP_LINE_MAX" /></label>
        <label>From<input v-model="filter.since" type="date" :max="filter.until || undefined" /></label>
        <label>To<input v-model="filter.until" type="date" :min="filter.since || undefined" /></label>
        <label>Evidence ID<input v-model="filter.evidence" :maxlength="MAP_LINE_MAX" placeholder="run, step, turn or commit" /></label>
        <button type="submit">Filter cards</button>
    </form>
    <div class="cards">
        <button
            v-for="card in rows"
            :key="card.id"
            class="map-run"
            :data-shown="card.id"
            :aria-current="card.id === selected"
            @click="emit('select', card.id, rev)"
        >
            <span>{{ new Date((card.effective_at ?? card.observed_at) * 1000).toLocaleDateString() }}</span>
            <strong>{{ card.title }} · {{ card.standing ?? 'words removed' }}</strong>
        </button>
    </div>
    <p v-if="state === 'reading'" role="status">Reading cards…</p>
    <p v-else-if="state === 'failed'" role="alert">Could not read the cards. Check the filter and try again.</p>
    <p v-else-if="!rows.length" role="status">{{ next ? 'No match in the newest records.' : 'No card matches.' }}</p>
    <button v-if="state === 'ready' && next" class="more" @click="read(true)">Older cards</button>
</template>

<style scoped>
form {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 11rem), 1fr));
    align-items: end;
    gap: 8px;
    padding: 0 14px 10px;
}
label {
    display: grid;
    gap: 4px;
    min-width: 0;
}
input {
    box-sizing: border-box;
    width: 100%;
    min-width: 0;
    min-height: 40px;
    padding: 6px 10px;
    border: 1px solid var(--rack-muted);
    border-radius: 4px;
    background: var(--rack-base);
    color: inherit;
    font: inherit;
}
.cards {
    max-height: min(40dvh, 268px);
    overflow: auto;
}
p,
.more {
    margin: 8px 14px;
}
</style>
