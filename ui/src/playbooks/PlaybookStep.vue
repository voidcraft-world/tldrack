<script setup lang="ts">
import { Handle, Position } from '@vue-flow/core';
import { mdiRobotOutline, mdiAccountOutline } from '@mdi/js';
import { computed } from 'vue';
import type { PlaybookRunStep, PlaybookStep } from '@tldrack/schemas/playbooks';
import { going_for, needs_text } from './board-model.ts';
import type { StepView } from './draft-view.ts';
import { needs_operator } from './run-view.ts';

defineEmits<{ select: [event: MouseEvent]; done: [] }>();
const props = defineProps<{
    step: PlaybookStep;
    picked: boolean;
    progress?: PlaybookRunStep;
    now: number;
    room: number;
    busy: boolean;
    /** What a draft does to it. */
    draft?: StepView;
    /** The pane that sent the page here works in its directory. */
    marked?: boolean;
}>();
/** Only a run gives a step a state. */
const state = computed(() => props.progress && (props.progress.needs ?? props.progress.state));
const needs = computed(() => props.progress && needs_text(props.progress));
const going = computed(() => props.progress && going_for(props.progress, props.now));
const session = computed(() => props.progress?.session?.name);
const urgent = computed(() => props.progress && needs_operator(props.progress));
const subs = computed(() => props.progress?.sub_steps ?? []);
const shown = computed(() => subs.value.slice(Math.max(0, subs.value.length - props.room)));
const MARKS = { added: 'New', changed: 'Changed', removed: 'Removed' };
const caveats = computed(() => props.progress?.caveats.length ?? 0);
</script>

<template>
    <Handle :style="progress ? { top: '42px' } : undefined" type="target" :position="Position.Left" />
    <button
        class="step"
        :class="[step.kind, draft?.change, { urgent, live: progress }]"
        :aria-pressed="picked"
        :title="session ? 'Open ' + session + ' on the rack' : undefined"
        @click="$emit('select', $event)"
    >
        <span class="card">
            <span class="tags">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="step.kind === 'you' ? mdiAccountOutline : mdiRobotOutline" /></svg>
                {{ step.kind }}
                <span v-if="state" class="state" :class="state">{{ state === 'you' ? 'Needs you' : state }} {{ going }}</span>
                <span v-else-if="draft?.change" class="change">{{ draft.loud.length ? '⚠ ' : '' }}{{ MARKS[draft.change] }}</span>
            </span>
            <strong>{{ step.title }}</strong>
            <span v-if="step.kind === 'agent'" class="meta">
                <span class="path">{{ step.directory }}</span>
                <span v-if="marked" class="your-pane">Your pane</span>
                <span v-if="caveats" class="caveats">⚠ {{ caveats }} {{ caveats === 1 ? 'caveat' : 'caveats' }}</span>
                <span v-if="!room && subs.length">{{ subs.length }} sub-steps</span>
            </span>
            <span v-if="needs" class="question">{{ needs }}</span>
        </span>
        <span v-for="sub in shown" :key="sub.n" class="branch">
            <span class="sub" :class="sub.state"
                ><b>{{ sub.n }}/{{ subs.length }} {{ sub.state }}</b> {{ sub.text }}</span
            >
        </span>
    </button>
    <button
        v-if="progress?.needs === 'you'"
        class="board-btn finish nodrag"
        :disabled="busy"
        :aria-label="'DONE · ' + step.title"
        @click.stop="$emit('done')"
    >
        DONE
    </button>
    <Handle :style="progress ? { top: '42px' } : undefined" type="source" :position="Position.Right" />
</template>

<style scoped>
.step {
    /* Vue Flow lets a press through a step that cannot be dragged, and during a run none can. */
    pointer-events: all;
    background: none;
    border: none;
    padding: 0;
    font: inherit;
    text-align: left;
    cursor: inherit;
    --kind: var(--accent);
}
.card {
    box-sizing: border-box;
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
.step.you {
    --kind: var(--you);
}
.you .card {
    border-radius: 36px;
    padding: 18px 26px;
}
.step:not(.urgent)[aria-pressed='true'] .card,
.step:not(.urgent):hover .card {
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
.change {
    margin-left: auto;
}
.added .card,
.changed .card {
    border: 2px solid var(--good);
}
.changed .card {
    border-color: var(--accent);
}
.removed .card {
    border: 2px dashed var(--warn);
}
.added .change {
    color: var(--good);
}
.changed .change {
    color: var(--accent);
}
.removed .change {
    color: var(--warn);
}
.removed strong {
    text-decoration: line-through;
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
.stopped,
.gone,
.held,
.question {
    color: var(--warn);
}

.live .card {
    cursor: pointer;
    gap: 4px;
    padding: 9px 12px;
    grid-template-columns: minmax(0, 1fr);
}
.live.you .card {
    padding: 14px 22px;
}
.you .question {
    margin: 10px 68px 0 0;
}
.live strong,
.live .path,
.question,
.sub {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    line-height: 18px;
}
.meta {
    white-space: nowrap;
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
}
.caveats {
    color: var(--warn);
    white-space: nowrap;
    font-weight: 600;
}
.live .state {
    font-size: 11px;
    letter-spacing: 0;
    white-space: nowrap;
}
.urgent .card {
    border-color: var(--warn);
    background: color-mix(in srgb, var(--warn) 12%, var(--paper));
    box-shadow: 0 0 0 2px var(--warn);
}
.urgent[aria-pressed='true'] .card {
    outline: 2px solid var(--ink);
    outline-offset: 4px;
}
.urgent .state,
.finish.board-btn {
    border-radius: 4px;
    background: var(--warn);
    color: var(--paper);
    padding: 3px 6px;
}
.urgent .state::before {
    content: '! ';
}
.finish.board-btn {
    pointer-events: all;
    position: absolute;
    right: 20px;
    bottom: 9px;
    padding: 5px 12px;
}
.branch {
    display: block;
    position: relative;
    padding: 6px 0 0 18px;
}
.branch::before {
    content: '';
    position: absolute;
    left: 8px;
    top: 0;
    height: 100%;
    border-left: 1px solid var(--muted);
}
.branch:last-child::before {
    height: 19px;
}
.branch::after {
    content: '';
    position: absolute;
    top: 19px;
    left: 8px;
    width: 10px;
    border-top: 1px solid var(--muted);
}
.sub {
    display: block;
    width: 222px;
    box-sizing: border-box;
    background: var(--paper);
    border: 1px solid var(--line);
    border-radius: 5px;
    padding: 3px 7px;
    font-size: 13px;
    color: var(--ink);
}
.sub b {
    color: var(--muted);
    text-transform: uppercase;
    font: 600 11px var(--fui-mono);
}
.sub.doing b {
    color: var(--accent);
}
.sub.done b {
    color: var(--good);
}
</style>
