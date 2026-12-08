<template>
    <ul v-if="notes.length" class="sd-notes">
        <li
            v-for="note in notes"
            :key="note.key"
            class="sd-note"
            :class="[`sd-note--${note.tone}`, { 'sd-note--whole': said_aloud(note) }]"
            :role="said_aloud(note) ? 'alert' : 'status'"
            :title="`${note.label}: ${without_code_marks(note.text)}`"
        >
            <span class="sd-note__mark" aria-hidden="true">{{ NOTE_MARKS[note.tone] }}</span>
            <span class="sd-note__label">{{ note.label }}</span>
            <span class="sd-note__text"><BridgeSentence :text="note.text" /></span>
        </li>
    </ul>
</template>

<script setup lang="ts">
/**
 * A card's results, one line each: what a note is, and which ones wrap and interrupt, are owned by
 * `status-notes.ts` — see the note there. Draws nothing for an empty list, so a quiet card has no gap.
 */
import './settings-dense.css';

import BridgeSentence from './BridgeSentence.vue';
import { NOTE_MARKS, said_aloud, type StatusNote } from './status-notes.ts';
import { without_code_marks } from '../update/update-status.ts';

defineProps<{ notes: readonly StatusNote[] }>();
</script>
