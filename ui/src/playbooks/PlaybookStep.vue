<script setup lang="ts">
import { Handle, Position } from '@vue-flow/core';
import { mdiRobotOutline, mdiAccountOutline } from '@mdi/js';
import { computed } from 'vue';
import type { PlaybookStep } from '@tldrack/schemas/playbooks';
import type { Progress } from './board-model.ts';

defineEmits<{ select: [] }>();
const props = defineProps<{ step: PlaybookStep; picked: boolean; progress?: Progress }>();
const state = computed(() => props.progress?.needs ?? props.progress?.state ?? (props.step.after.length ? 'waiting' : 'ready'));
</script>

<template>
    <Handle type="target" :position="Position.Left" />
    <button class="step" @click="$emit('select')" @keydown.delete="$emit('select')" :class="step.kind" :aria-pressed="picked">
        <span class="tags">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="step.kind === 'you' ? mdiAccountOutline : mdiRobotOutline" /></svg>
            {{ step.kind }}
            <span class="state" :class="state">{{ state }}</span>
        </span>
        <strong>{{ step.title }}</strong>
        <span v-if="step.kind === 'agent'" class="path">{{ step.directory }}</span>
        <span v-if="progress?.line" class="question">{{ progress.line }}</span>
        <span v-for="sub in progress?.sub_steps" :key="sub.n" :class="sub.state">
            {{ sub.state === 'done' ? '✓' : '›' }} {{ sub.text }}
        </span>
    </button>
    <Handle type="source" :position="Position.Right" />
</template>

<style scoped>
.step {
    --kind: var(--accent);
    width: 240px;
    display: grid;
    gap: 6px;
    padding: 14px 18px;
    font: inherit;
    text-align: left;
    overflow-wrap: anywhere;
    background: var(--paper);
    color: var(--ink);
    border: 1px solid color-mix(in srgb, var(--muted) 65%, transparent);
    border-radius: 6px;
    box-shadow: 0 4px 10px #0001;
    cursor: inherit;
}
.you {
    --kind: var(--you);
    border-radius: 36px;
    padding: 18px 26px;
}
.step[aria-pressed='true'],
.step:hover {
    border-color: var(--kind);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--kind) 24%, transparent);
}
.tags {
    display: flex;
    align-items: center;
    gap: 6px;
    color: var(--kind);
    font: 600 12px var(--fui-mono);
    text-transform: uppercase;
    letter-spacing: 0.05em;
}
svg {
    width: 18px;
    fill: currentColor;
}
strong {
    font-size: 16px;
    line-height: 1.3;
}
.path {
    color: var(--muted);
    font: 13px var(--fui-mono);
}
.state {
    margin-left: auto;
    color: var(--muted);
}
.state::before {
    content: '● ';
}
.ready,
.running,
.doing {
    color: var(--accent);
}
.done {
    color: var(--good);
}
.asks,
.question {
    color: var(--warn);
}
</style>
