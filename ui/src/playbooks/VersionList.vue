<script setup lang="ts">
import { computed, watch } from 'vue';
import type { PlaybookVersion } from '@tldrack/schemas/playbooks';
import type { Book } from './playbooks-client.ts';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { ARM_MS } from './run-view.ts';

const props = defineProps<{ book: Book; versions: PlaybookVersion[] }>();
const emit = defineEmits<{ restore: [rev: number] }>();
const { armed, press, disarm } = useArmedAction(ARM_MS);
const busy = computed(() => !!props.book.acting || props.book.save.status !== 'saved');
watch([busy, () => props.book.rev], disarm);

function field(name: string) {
    if (name === 'parallel') return 'parallel runs';
    if (name === 'learn') return 'after a run';
    if (name === 'usual') return 'usual sub-steps';
    return name.replace('_', ' ');
}
</script>

<template>
    <p v-if="book.state">Bringing back a version leaves the current run unchanged.</p>
    <article v-for="version in versions" :key="version.rev">
        <strong>v{{ version.rev }} · {{ version.by }}</strong>
        <span v-if="version.rev === book.rev"> · Current</span>
        <div class="date">{{ new Date(version.at * 1000).toLocaleString() }}</div>
        <div v-if="version.back_to">Brought back v{{ version.back_to }}</div>
        <div v-else-if="!version.previous">Created playbook</div>
        <div v-else-if="version.run">{{ version.by === 'run' ? 'Updated automatically' : 'Kept from a run' }}</div>
        <div v-if="version.changes.fields.length">Changed {{ version.changes.fields.map(field).join(', ') }}</div>
        <div v-for="step in version.changes.steps" :key="step.step">
            {{ step.title }} · {{ step.fields.length ? step.fields.map(field).join(', ') : step.change }}
        </div>
        <button
            v-if="version.rev < book.rev"
            class="board-btn"
            :disabled="busy"
            @click="press(String(version.rev), () => emit('restore', version.rev))"
        >
            {{ armed === String(version.rev) ? 'BRING BACK? PRESS AGAIN' : 'BRING BACK' }}
        </button>
    </article>
</template>

<style scoped>
article {
    border-top: 1px solid var(--line);
    padding: 14px 0;
}
.date,
p {
    color: var(--muted);
}
.date {
    font-size: 13px;
    margin-bottom: 6px;
}
span {
    color: var(--good);
}
button {
    margin-top: 8px;
    white-space: normal;
}
</style>
