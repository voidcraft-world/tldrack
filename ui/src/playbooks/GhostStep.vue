<script setup lang="ts">
/** A step that a draft would add, on the board where it would be. It is grey, dashed and see-through, because nothing of it is
 *  there yet, and it says what an agent would be told: that is what the operator approves. Owned by `proposals.ts`. */
import { mdiAccountOutline, mdiRobotOutline } from '@mdi/js';
import { Handle, Position } from '@vue-flow/core';
import LoopMark from './LoopMark.vue';
import ProposalHands from './ProposalHands.vue';
import type { Ghost, Proposal } from './proposals.ts';

defineProps<{ ghost: Ghost; proposal: Proposal; width: number; picked: boolean }>();
defineEmits<{ look: []; accept: []; join: [save: boolean]; dismiss: [] }>();
</script>

<template>
    <Handle type="target" :position="Position.Left" :connectable="false" />
    <div class="ghost" :class="[ghost.step.kind, { picked }]" :style="{ width: width + 'px' }">
        <button class="look" :aria-pressed="picked" :aria-label="`Proposed step: ${ghost.step.title}`" @click="$emit('look')">
            <span class="tags">
                <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path :d="ghost.step.kind === 'you' ? mdiAccountOutline : mdiRobotOutline" />
                </svg>
                {{ ghost.step.kind }} <span class="by">proposed by {{ proposal.draft.by }}</span>
            </span>
            <strong>{{ ghost.step.title }}</strong>
            <template v-if="ghost.step.kind === 'agent'">
                <span class="path">{{ ghost.step.directory }}</span>
                <span class="told">{{ ghost.step.instruction || 'It has no instruction yet.' }}</span>
            </template>
            <LoopMark v-if="ghost.loop" :readout="ghost.loop" />
        </button>
        <ProposalHands small :proposal="proposal" @accept="$emit('accept')" @join="$emit('join', $event)" @dismiss="$emit('dismiss')" />
    </div>
    <Handle type="source" :position="Position.Right" :connectable="false" />
</template>

<style scoped>
.ghost {
    /* As in `PlaybookStep.vue`: Vue Flow lets a press through a card that cannot be dragged. */
    pointer-events: all;
    box-sizing: border-box;
    display: grid;
    gap: 10px;
    padding: 14px 18px;
    color: var(--muted);
    background: color-mix(in srgb, var(--paper) 45%, transparent);
    border: 2px dashed var(--muted);
    border-radius: 6px;
}
.ghost.you {
    padding: 18px 26px;
    border-radius: 36px;
}
.ghost:hover,
.ghost.picked {
    background: color-mix(in srgb, var(--paper) 80%, transparent);
    border-color: var(--accent);
}
.look {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 6px;
    padding: 0;
    color: inherit;
    font: inherit;
    text-align: left;
    overflow-wrap: anywhere;
    background: none;
    border: none;
    cursor: pointer;
}
.tags {
    display: flex;
    align-items: center;
    gap: 6px;
    font: 600 12px var(--fui-mono);
    text-transform: uppercase;
    letter-spacing: 0.05em;
}
.by {
    margin-left: auto;
    text-align: right;
    text-transform: none;
    letter-spacing: 0;
}
svg {
    flex: none;
    width: 18px;
    fill: currentColor;
}
strong {
    font-size: 16px;
    line-height: 1.3;
}
.path {
    font: 13px var(--fui-mono);
}
.told {
    display: -webkit-box;
    overflow: hidden;
    font-size: 13px;
    line-height: 1.4;
    white-space: pre-line;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 3;
}
</style>
