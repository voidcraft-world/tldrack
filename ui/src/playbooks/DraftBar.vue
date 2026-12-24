<script setup lang="ts">
/**
 * A draft's own line in the bar: whose it is, what it is of, and ACCEPT, EDIT FIRST or DISCARD. What each sends, and what stays
 * when it is refused: owned by `playbooks-client.ts` — see the note there.
 *
 * ACCEPT is one press, because it starts nothing and a version can be brought back. DISCARD is two: nobody has a copy.
 */
import { computed, watch } from 'vue';
import { useArmedAction } from '../composables/useArmedAction.ts';
import type { DraftView } from './draft-view.ts';
import type { Book, BookDraft } from './playbooks-client.ts';
import { ARM_MS } from './run-view.ts';

const props = defineProps<{ book: Book; draft: BookDraft; view: DraftView | null }>();
defineEmits<{ accept: []; discard: []; edit: [editing: boolean] }>();
const { armed, press, disarm } = useArmedAction(ARM_MS);
watch([() => props.book.key, () => props.book.acting, () => props.draft.gone], disarm);

const busy = computed(() => !!props.book.acting || !props.view || props.draft.gone);
const loud = computed(() => (props.view ? props.view.loud.length + props.view.steps.flatMap((step) => step.loud).length : 0));
</script>

<template>
    <div class="line">
        <span class="tag">DRAFT</span>
        <span class="of">
            by {{ draft.by }} ·
            {{ draft.of ? `a change to ${draft.of.title}, version ${draft.of.rev}` : 'a new playbook' }}
            <template v-if="draft.of && view"> · {{ view.counts }}</template>
            <template v-if="draft.edited"> · edited by you</template>
            <b v-if="loud"> · ⚠ {{ loud }} to check</b>
        </span>
        <div class="hands">
            <button class="board-btn" :disabled="busy || draft.moved_to !== null" @click="$emit('accept')">
                {{ book.acting === 'accept' ? 'ACCEPTING…' : draft.edited ? 'ACCEPT AS EDITED' : 'ACCEPT' }}
            </button>
            <button class="board-btn" :disabled="busy" :aria-pressed="draft.editing" @click="$emit('edit', !draft.editing)">
                {{ draft.editing ? 'SEE THE CHANGES' : 'EDIT FIRST' }}
            </button>
            <button class="board-btn" :disabled="busy" @click="press('discard', () => $emit('discard'))">
                {{ book.acting === 'discard' ? 'DISCARDING…' : armed ? 'DISCARD? PRESS AGAIN' : 'DISCARD' }}
            </button>
        </div>
    </div>
    <p v-if="draft.gone" class="hint" role="alert">This draft is not waiting any more: it was accepted or discarded.</p>
    <p v-else-if="draft.moved_to !== null" class="hint" role="alert">
        It cannot be accepted: the playbook is at version {{ draft.moved_to }} now, and this was written for version {{ draft.of?.rev }}.
        Nothing was changed. Discard it, or press DESCRIBE IT for a new one.
        <template v-if="draft.base_rev !== draft.of?.rev">The marks compare it with version {{ draft.base_rev }}.</template>
    </p>
    <p v-if="book.problem" class="hint" role="alert">{{ book.problem }}</p>
</template>

<style scoped>
.line {
    display: flex;
    flex: 1 0 100%;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
}
.hands {
    display: flex;
    gap: 6px;
}
.tag {
    padding: 3px 7px;
    color: var(--paper);
    background: var(--you);
    border-radius: 4px;
    font: 600 12px var(--fui-mono);
}
.of {
    flex: 1 1 300px;
    color: var(--muted);
    font-size: 13px;
}
b,
.hint {
    color: var(--warn);
}
.hint {
    flex-basis: 100%;
    margin: 4px 0 0;
}
</style>
