<script setup lang="ts">
/**
 * The arrow of a loop: from its last step back to its first, under the cards of every step between them. The lines forward run
 * from dot to dot, and this one keeps clear of both. Its way: owned by `loop_curve` in `board-model.ts`.
 *
 * It follows the cards as Vue Flow has them now, so it moves with a card that is dragged and stays under one that grows.
 */
import { computed } from 'vue';
import { EdgeLabelRenderer, useVueFlow } from '@vue-flow/core';
import LoopMark from './LoopMark.vue';
import { loop_curve, type LoopReadout } from './board-model.ts';

/** `cards`: every card of the loop, by its id on the board. */
const props = defineProps<{ source: string; target: string; cards: string[]; readout: LoopReadout; picked?: boolean; ghost?: boolean }>();
defineEmits<{ select: [] }>();
const { findNode } = useVueFlow();
const boxes = (ids: string[]) =>
    ids.flatMap((id) => {
        const node = findNode(id);
        return node ? [{ ...node.computedPosition, ...node.dimensions }] : [];
    });
const curve = computed(() => {
    const [last, first] = boxes([props.source, props.target]);
    return last && first ? loop_curve(last, first, boxes(props.cards)) : null;
});
</script>

<template>
    <g v-if="curve" class="loop" :class="[readout.tone, { picked, ghost }]">
        <path class="way" :d="curve.path" />
        <path class="tip" :d="`M${curve.tip.x},${curve.tip.y} l6,10 h-12 z`" />
        <path class="vue-flow__edge-interaction" :d="curve.path" fill="none" stroke-opacity="0" stroke-width="20" />
    </g>
    <EdgeLabelRenderer v-if="curve">
        <div
            class="label nodrag nopan"
            aria-hidden="true"
            :style="{ transform: `translate(-50%, -50%) translate(${curve.label.x}px, ${curve.label.y}px)` }"
            @click.stop="$emit('select')"
        >
            <LoopMark :class="{ ghost }" :readout="readout" />
        </div>
    </EdgeLabelRenderer>
</template>

<style scoped>
.loop {
    color: var(--accent);
}
.loop.green {
    color: var(--good);
}
.loop.spent {
    color: var(--warn);
}
.loop.stopped {
    color: var(--muted);
}
.way {
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
}
.tip {
    fill: currentColor;
}
.picked .way,
:global(.vue-flow__edge:is(:hover, :focus) .loop .way) {
    stroke-width: 4;
}
.loop.ghost {
    opacity: 0.6;
}
.ghost .way {
    stroke-dasharray: 6 5;
}
.loop-mark.ghost {
    border-style: dashed;
}
.label {
    position: absolute;
    pointer-events: all;
    cursor: pointer;
}
</style>
