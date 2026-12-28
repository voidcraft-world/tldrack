<script setup lang="ts">
import ArtifactCard from './ArtifactCard.vue';
import { ref, shallowRef, watch } from 'vue';
import type { PlaybookRunRow, PlaybookVersion } from '@tldrack/schemas/playbooks';
import type { Book, PlaybooksDesk } from './playbooks-client.ts';
import { going_for } from './board-model.ts';
import VersionList from './VersionList.vue';

const props = defineProps<{ book: Book; desk: PlaybooksDesk }>();
const emit = defineEmits<{ close: [] }>();
const versions = ref(false);
const runs = shallowRef<PlaybookRunRow[]>([]);
const changes = shallowRef<PlaybookVersion[]>([]);
const before = ref<number>();
const error = ref('');
const loading = ref(false);
let request = 0;

async function load() {
    const id = props.book.id;
    if (!id) return;
    const mine = ++request;
    loading.value = true;
    error.value = '';
    const result = versions.value ? await props.desk.versions(id, before.value) : await props.desk.past_runs(id, before.value);
    if (mine !== request) return;
    loading.value = false;
    if (result.kind !== 'ok') {
        error.value = result.kind === 'missing' ? 'History is unavailable.' : result.error;
        return;
    }
    const page = result.reply;
    if ('runs' in page && page.runs.every((run) => run.playbook === id)) runs.value = runs.value.concat(page.runs);
    else if ('versions' in page && page.playbook?.id === id) changes.value = changes.value.concat(page.versions);
    else {
        error.value = 'Could not read this playbook’s history.';
        return;
    }
    before.value = page.next_before ?? undefined;
}

watch(
    [versions, () => (versions.value ? props.book.rev : props.book.last_run?.id)],
    () => {
        before.value = undefined;
        changes.value = [];
        runs.value = [];
        void load();
    },
    { immediate: true }
);

async function show(run: string) {
    if (!props.book.id) return;
    const failure = await props.desk.show_run(run, props.book.id);
    if (failure) error.value = failure;
    else emit('close');
}
</script>

<template>
    <aside aria-label="History" class="history" @keydown.esc="emit('close')">
        <div class="head">
            <h2>History</h2>
            <button class="board-btn" @click="emit('close')">Close</button>
        </div>
        <div class="tabs">
            <button class="board-btn" :aria-pressed="!versions" @click="versions = false">Runs</button>
            <button class="board-btn" :aria-pressed="versions" @click="versions = true">Versions</button>
        </div>
        <VersionList v-if="versions" :versions="changes" :book="book" @restore="desk.bring_back(book.key, $event)" />
        <template v-else>
            <section v-for="run in runs" :key="run.id" class="entry">
                <button class="past" :disabled="!!book.acting" :aria-pressed="run.id === book.run?.id" @click="show(run.id)">
                    <strong>{{ run.title }}</strong>
                    <span>{{ new Date(run.started_at * 1000).toLocaleString() }}</span>
                    <span
                        ><b>{{ run.state }}</b> · {{ going_for(run, run.ended_at ?? run.started_at) }} · v{{ run.playbook_rev }}</span
                    >
                    <span v-if="run.note">{{ run.note }}</span>
                    <span v-if="run.caveats.length">{{ run.caveats.length }} {{ run.caveats.length === 1 ? 'caveat' : 'caveats' }}</span>
                </button>
                <template v-for="step in run.steps" :key="step.step">
                    <ArtifactCard v-if="step.artifact" :label="step.artifact" :progress="step" />
                </template>
            </section>
            <p v-if="!loading && !error && !runs.length">No past runs yet.</p>
        </template>
        <p v-if="error" role="alert">{{ error }}</p>
        <p v-if="loading" role="status">Loading…</p>
        <button v-else-if="before || error" class="board-btn" @click="load">{{ error ? 'Retry' : 'Show older' }}</button>
    </aside>
</template>

<style scoped>
.history {
    overflow-wrap: anywhere;
    line-height: 1.5;
}
.head,
.tabs {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    margin-bottom: 16px;
}
.tabs button {
    flex: 1;
}
.history :deep(button) {
    min-height: 38px;
}
.past {
    display: grid;
    gap: 4px;
    text-align: left;
    padding: 12px;
    width: 100%;
    background: transparent;
    border: 1px solid var(--line);
    border-radius: 5px;
    color: var(--muted);
    font: inherit;
    cursor: pointer;
}
.entry {
    display: grid;
    gap: 3px;
    grid-template-columns: minmax(0, 1fr);
    margin-bottom: 10px;
}
.past strong {
    color: var(--ink);
}
[aria-pressed='true'],
.past:hover {
    background: var(--tint);
    border-color: var(--accent);
}
b,
.tabs [aria-pressed='true'] {
    color: var(--accent);
}
[role='alert'] {
    color: var(--warn);
}
</style>
