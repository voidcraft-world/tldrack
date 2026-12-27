<script setup lang="ts">
/** The archived playbooks, read when this is opened and whenever their number changes. What BRING BACK and DELETE send:
 *  owned by `playbooks-client.ts` — see the note there. */
import { ref, shallowRef, watch } from 'vue';
import type { PlaybookRow } from '@tldrack/schemas/playbooks';
import { useArmedAction } from '../composables/useArmedAction.ts';
import type { PlaybooksDesk } from './playbooks-client.ts';
import { ARM_MS, DELETE_WARNING } from './run-view.ts';

const props = defineProps<{ count: number; desk: PlaybooksDesk }>();
const open = ref(false);
const rows = shallowRef<PlaybookRow[]>([]);
const error = ref('');
/** The one whose press is out. */
const acting = ref<{ id: string; how: 'back' | 'delete' } | null>(null);
const { armed, press, disarm } = useArmedAction(ARM_MS);

async function load() {
    const result = await props.desk.archived_books();
    if (result.kind === 'ok') rows.value = result.reply.playbooks;
    else error.value = result.kind === 'missing' ? 'The archive is unavailable.' : result.error;
}
watch([open, () => props.count], () => {
    error.value = '';
    disarm();
    if (open.value) void load();
});

async function send({ id, rev }: PlaybookRow, how: 'back' | 'delete') {
    disarm();
    acting.value = { id, how };
    error.value = (await (how === 'back' ? props.desk.unarchive(id, rev) : props.desk.remove_archived(id, rev))) ?? '';
    acting.value = null;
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
                <button class="board-btn" :disabled="!!acting" @click="send(row, 'back')">
                    {{ acting?.id === row.id && acting.how === 'back' ? 'BRINGING BACK…' : 'BRING BACK' }}
                </button>
                <button class="board-btn" :disabled="!!acting" @click="press(row.id, () => send(row, 'delete'))">
                    {{
                        acting?.id === row.id && acting.how === 'delete' ? 'DELETING…' : armed === row.id ? 'DELETE? PRESS AGAIN' : 'DELETE'
                    }}
                </button>
                <p v-if="armed === row.id" role="status">{{ DELETE_WARNING }}</p>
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
