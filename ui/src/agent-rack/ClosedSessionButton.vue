<script setup lang="ts">
import { mdiStar } from '../config/icons.ts';
import type { ClosedRowView, RestorableRowView } from './closed-client.ts';
import { held_label, held_title, hold_blocks, stalled_title, type LeadHold, type LeadStalled } from './lead-client.ts';

defineProps<{
    row: ClosedRowView | RestorableRowView;
    busy: boolean;
    disabled: boolean;
    stalled?: LeadStalled;
    held?: LeadHold;
    now: number;
}>();
</script>

<template>
    <button
        type="button"
        :class="['closed', { 'closed--busy': busy }]"
        :disabled="disabled || !row.ok"
        :title="row.title"
        :aria-label="row.title"
    >
        <span class="closed__glyph" aria-hidden="true">{{ busy ? '…' : row.resumable ? '↺' : '+' }}</span>
        <span class="closed__name">
            <span v-if="stalled" class="fui-tag fui-tag--warn closed__stall" :title="stalled_title(stalled, now)">COORDINATOR STALLED</span
            ><span
                v-if="held"
                :class="['fui-tag', 'closed__stall', { 'fui-tag--warn': hold_blocks(held) }]"
                :title="held_title(held, now)"
                >{{ held_label(held, now) }}</span
            ><svg v-if="'starred' in row && row.starred" class="closed__star" viewBox="0 0 24 24" aria-hidden="true">
                <path :d="mdiStar" /></svg
            >{{ row.name }}</span
        >
        <span v-if="row.place" class="closed__place">{{ row.place }}</span>
        <span class="closed__ago">{{ row.ago }}</span>
    </button>
</template>

<style scoped>
.closed {
    display: grid;
    grid-template-columns: 1.2em minmax(0, 1fr) auto auto;
    align-items: center;
    column-gap: 10px;
    width: 100%;
    min-height: 28px;
    padding: 2px 6px;
    background: transparent;
    border: 1px solid transparent;
    color: inherit;
    font: inherit;
    font-size: 13px;
    text-align: left;
    cursor: pointer;
}
.closed:hover:not(:disabled),
.closed:focus-visible {
    border-color: rgba(147, 255, 212, 0.4);
    background: rgba(147, 255, 212, 0.06);
}
.closed:disabled {
    cursor: default;
    opacity: 0.45;
}
.closed--busy:disabled {
    opacity: 1;
}
.closed__glyph {
    color: var(--color-accent-green, #93ffd4);
    text-align: center;
}
.closed__name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.closed__place {
    opacity: 0.55;
    font-size: 11.5px;
    max-width: 14ch;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.closed__ago {
    opacity: 0.55;
    font-size: 11.5px;
    font-variant-numeric: tabular-nums;
}
/* Inside the name cell, ahead of the name: the grid keeps its four columns and the ellipsis cuts the name, never the tag. */
.closed__stall {
    margin-right: 6px;
}
.closed__star {
    width: 12px;
    height: 12px;
    margin-right: 5px;
    vertical-align: -1px;
    fill: var(--rack-star);
}
</style>
