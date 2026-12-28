<script setup lang="ts">
/**
 * APPROVE and DISMISS of one draft, wherever it is drawn. What each sends, and what stays when it is refused: owned by
 * `playbooks-client.ts` — see the note there.
 *
 * Approving is one press, as RUN and ACCEPT are. DISMISS is two: nobody has a copy. Both are of the whole draft, so a button on
 * one ghost of several says how many it takes.
 */
import { computed, watch } from 'vue';
import { useArmedAction } from '../composables/useArmedAction.ts';
import type { Proposal } from './proposals.ts';
import { ARM_MS } from './run-view.ts';

const props = defineProps<{
    proposal: Proposal;
    /** On a ghost: the one way to approve what is drawn there. */
    small?: boolean;
}>();
const emit = defineEmits<{ accept: []; join: [save: boolean]; dismiss: [] }>();
const { armed, press, disarm } = useArmedAction(ARM_MS);
const acting = computed(() => props.proposal.acting);
watch([acting, () => props.proposal.key], disarm);

const all = computed(() => {
    const { ghosts, view, running } = props.proposal;
    const count = running ? ghosts.length : view.steps.filter(({ change }) => change).length;
    return props.small && count > 1 ? ` ALL ${count}` : '';
});
const stale = computed(() => props.proposal.draft.moved_to !== null);
</script>

<template>
    <span class="hands">
        <template v-if="!stale && proposal.running">
            <span v-if="!small" class="for">Approve for</span>
            <button v-if="proposal.joined" class="board-btn yes" :disabled="!!acting" @click.stop="emit('join', false)">
                {{ acting === 'join' ? 'ADDING…' : small ? `ADD${all} TO THIS RUN` : 'THIS RUN ONLY' }}
            </button>
            <template v-if="!small">
                <button class="board-btn" :class="{ yes: !proposal.joined }" :disabled="!!acting" @click.stop="emit('accept')">
                    {{ acting === 'accept' ? 'SAVING…' : 'LATER RUNS ONLY' }}
                </button>
                <button v-if="proposal.joined" class="board-btn" :disabled="!!acting" @click.stop="emit('join', true)">BOTH</button>
            </template>
        </template>
        <button v-else-if="!stale" class="board-btn yes" :disabled="!!acting" @click.stop="emit('accept')">
            {{ acting === 'accept' ? 'SAVING…' : `APPROVE${all}` }}
        </button>
        <button class="board-btn" :disabled="!!acting" @click.stop="press('dismiss', () => emit('dismiss'))">
            {{ acting === 'discard' ? 'DISMISSING…' : armed ? 'DISMISS? PRESS AGAIN' : 'DISMISS' }}
        </button>
    </span>
</template>

<style scoped>
.hands {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
}
.for {
    color: var(--muted);
    font-size: 13px;
}
.hands .board-btn {
    padding: 6px 10px;
}
.hands .yes:not(:disabled) {
    color: var(--good);
    border-color: var(--good);
}
</style>
