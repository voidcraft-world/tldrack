<script setup lang="ts">
/** The archived playbooks, read when this is opened and whenever their number changes. What BRING BACK sends: owned by
 *  `playbooks-client.ts` — see the note there. */
import { ref, shallowRef, watch } from 'vue';
import type { PlaybookRow } from '@tldrack/schemas/playbooks';
import type { PlaybooksDesk } from './playbooks-client.ts';

const props = defineProps<{ count: number; desk: PlaybooksDesk }>();
const open = ref(false);
const rows = shallowRef<PlaybookRow[]>([]);
const error = ref('');
/** The one that is on its way back. */
const returning = ref<string | null>(null);

async function load() {
    const result = await props.desk.archived_books();
    if (result.kind === 'ok') rows.value = result.reply.playbooks;
    else error.value = result.kind === 'missing' ? 'The archive is unavailable.' : result.error;
}
watch([open, () => props.count], () => {
    error.value = '';
    if (open.value) void load();
});

async function bring_back({ id, rev }: PlaybookRow) {
    returning.value = id;
    error.value = (await props.desk.unarchive(id, rev)) ?? '';
    returning.value = null;
    // What was refused may not be archived any more, or have a newer version.
    if (error.value) void load();
}
</script>

<template>
    <section class="archived" aria-label="Archived playbooks">
        <button class="board-btn" :aria-expanded="open" @click="open = !open">Archived · {{ count }}</button>
        <template v-if="open">
            <div v-for="row in rows" :key="row.id" class="row">
                <strong>{{ row.title }}</strong>
                <button class="board-btn" :disabled="returning !== null" @click="bring_back(row)">
                    {{ returning === row.id ? 'BRINGING BACK…' : 'BRING BACK' }}
                </button>
            </div>
            <p v-if="error" role="alert">{{ error }}</p>
        </template>
    </section>
</template>

<style scoped>
/* A row looks as one of a session that writes: owned by `PlaybookList.vue`. */
.archived {
    margin-top: 14px;
}
p {
    margin: 6px 0 0;
    color: var(--warn);
}
</style>
