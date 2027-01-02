<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef } from 'vue';
import { MAP_LINE_MAX, MAP_PAGE_MAX, type MapSearchReply } from '@tldrack/schemas/project-map.ts';
import { map_call, MapFailure } from './client.ts';
import { record_words } from './record-words.ts';

const props = defineProps<{
    project: string;
    known_at: number | null;
    selected: string | null;
    features?: { id: string; name: string }[];
}>();
const emit = defineEmits<{
    feature: [id: string];
    select: [id: string, event: MouseEvent, rev?: number, at?: number];
    failed: [error: unknown];
}>();
const text = ref('');
const kind = ref('');
const page = shallowRef<MapSearchReply>();
const matching_features = computed(() =>
    text.value.trim() ? props.features?.filter((f) => f.name.toLocaleLowerCase().includes(text.value.trim().toLocaleLowerCase())) : []
);
const busy = ref(false);
const matches = computed(() => page.value?.records.filter((r) => !kind.value || kind.value === r.kind) ?? []);
let pending: AbortController | undefined;

function reset() {
    pending?.abort();
    page.value = undefined;
    busy.value = false;
}
onBeforeUnmount(reset);

async function search(previous?: MapSearchReply) {
    if (!text.value.trim() || document.hidden) return;
    reset();
    pending = new AbortController();
    const { signal } = pending;
    busy.value = true;
    const { project, known_at } = props;
    try {
        const before = previous?.next_before ?? undefined;
        const result = await map_call(
            { op: 'search', project, known_at, text: text.value.trim(), limit: MAP_PAGE_MAX, before, rev: previous?.rev },
            signal
        );
        if (signal.aborted || document.hidden) return;
        const records = [...(previous?.records ?? []), ...result.records];
        if (
            result.project.id !== project ||
            result.known_at !== known_at ||
            (previous && result.rev !== previous.rev) ||
            (before && ((result.next_before ?? 0) >= before || result.records.some((r) => r.rev >= before))) ||
            new Set(records.map((r) => r.id)).size !== records.length
        )
            throw new MapFailure('fault');
        page.value = { ...result, records };
    } catch (error) {
        if (!signal.aborted) emit('failed', error);
    } finally {
        if (!signal.aborted) busy.value = false;
    }
}
</script>

<template>
    <form role="search" @submit.prevent="search()">
        <label
            >{{ features?.length ? 'Features, cards, paths and ideas' : 'Cards, paths and ideas' }}
            <input type="search" v-model="text" @input="reset" :maxlength="MAP_LINE_MAX" required />
        </label>
        <button :disabled="!text.trim() || busy">Search project</button>
        <label
            >Show
            <select v-model="kind">
                <option value="">All records</option>
                <option value="result">Results</option>
                <option value="decision">Decisions</option>
                <option value="idea">Ideas</option>
            </select>
        </label>
    </form>
    <button v-for="f in matching_features" :key="f.id" class="map-run" @click="emit('feature', f.id)">Feature · {{ f.name }}</button>
    <p v-if="busy" role="status">Searching indexed records…</p>
    <template v-else-if="page">
        <p role="status">{{ matches.length }} of {{ page.records.length }} loaded matches · {{ page.unread }} unread runs excluded</p>
        <button
            v-for="item in matches"
            :key="item.id"
            class="map-run"
            :data-shown="item.id"
            :aria-current="selected === item.id"
            @click="emit('select', item.id, $event, known_at === null ? undefined : page.rev, known_at ?? undefined)"
        >
            <span>{{ record_words(item) }}</span>
            <strong
                >{{ item.title }}<small v-if="item.scope?.paths.length">{{ item.scope.paths.join(' · ') }}</small></strong
            >
        </button>
        <button v-if="page.next_before" @click="search(page)">Search older records</button>
    </template>
</template>

<style scoped>
form {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: end;
    margin: 0 14px;
}
label {
    display: grid;
    min-width: 0;
    gap: 4px;
}
input {
    min-width: 0;
    background: var(--rack-base);
    border: 1px solid var(--line);
    color: inherit;
    font: inherit;
    padding: 6px;
}
input,
button,
select {
    box-sizing: border-box;
    min-height: 44px;
}
p {
    padding: 0 14px;
}
</style>
