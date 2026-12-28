<script setup lang="ts">
/** One draft of a change to the playbook on the board, in a line above it: whose it is, what it does, and what the operator can
 *  do with it. Which steps it draws below: owned by `proposals.ts` — see the note there. */
import { computed } from 'vue';
import ProposalHands from './ProposalHands.vue';
import type { Proposal } from './proposals.ts';

const props = defineProps<{ proposal: Proposal; looking: boolean; /** Its session can still be talked to. */ chat: boolean }>();
defineEmits<{ accept: []; join: [save: boolean]; dismiss: []; look: []; chat: [] }>();
const joins = computed(() => {
    const { joined, running, view } = props.proposal;
    if (!running) return '';
    if (!joined) return 'It has no new step that this run can take, so it can only change later runs.';
    const waits = joined.body.steps.filter(({ id }) => joined.waits.includes(id)).map(({ title }) => title);
    const more = view.steps.some(({ change }) => change === 'changed' || change === 'removed');
    return [
        waits.length ? `${waits.join(', ')} will wait for ${joined.added.length === 1 ? 'it' : 'them'}.` : '',
        more ? 'This run takes only the new steps.' : '',
    ].join(' ');
});
</script>

<template>
    <div class="proposal" role="group" :aria-label="`Proposed by ${proposal.draft.by}`">
        <span class="tag">PROPOSED</span>
        <span class="of">
            by {{ proposal.draft.by }} · {{ proposal.view.counts }}
            <template v-if="proposal.draft.edited"> · edited by you</template>
            <b v-if="proposal.loud"> · ⚠ {{ proposal.loud }} to check</b>
            <template v-if="proposal.draft.moved_to === null && joins.trim()"> · {{ joins }}</template>
        </span>
        <button class="board-btn" :aria-pressed="looking" @click="$emit('look')">REVIEW</button>
        <button v-if="chat" class="board-btn" @click="$emit('chat')">CHAT</button>
        <ProposalHands :proposal="proposal" @accept="$emit('accept')" @join="$emit('join', $event)" @dismiss="$emit('dismiss')" />
        <p v-if="proposal.draft.moved_to !== null" role="alert">
            The playbook is at version {{ proposal.draft.moved_to }} now, and this was written for version {{ proposal.draft.of?.rev }}, so
            it cannot be approved. {{ chat ? 'Ask for it again in the chat' : 'Ask for it again' }}, or dismiss it.
        </p>
        <p v-if="proposal.problem" role="alert">{{ proposal.problem }}</p>
    </div>
</template>

<style scoped>
.proposal {
    display: flex;
    flex: 1 0 100%;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    box-sizing: border-box;
    padding: 8px 10px;
    border: 1px dashed var(--muted);
    border-radius: 5px;
}
.tag {
    color: var(--muted);
    font: 600 12px var(--fui-mono);
}
.of {
    flex: 1 1 240px;
    color: var(--muted);
    font-size: 13px;
    line-height: 1.4;
}
b,
p {
    color: var(--warn);
}
p {
    flex-basis: 100%;
    margin: 2px 0 0;
}
.proposal > .board-btn {
    padding: 6px 10px;
}
.proposal > [aria-pressed='true'] {
    color: var(--accent);
    background: var(--tint);
    border-color: var(--accent);
}
</style>
