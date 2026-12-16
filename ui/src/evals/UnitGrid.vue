<script setup lang="ts">
import { UNIT_TICKS, unit_tick_anchor, type Scale } from './chart-geometry.ts';

defineProps<{ x: Scale; y: Scale; title: string; caption: string }>();
</script>

<template>
    <text class="ev-plot__title" x="0" y="14">{{ title }}</text>
    <g v-for="tick in UNIT_TICKS" :key="tick">
        <line class="ev-grid" :x1="x(0)" :x2="x(1)" :y1="y(tick)" :y2="y(tick)" />
        <line class="ev-grid" :x1="x(tick)" :x2="x(tick)" :y1="y(1)" :y2="y(0)" />
        <text :x="x(0) - 8" :y="y(tick)" dy="0.35em" text-anchor="end">{{ tick }}</text>
        <text :x="x(tick)" :y="y(0) + 20" :text-anchor="unit_tick_anchor(tick)">{{ tick }}</text>
    </g>
    <line class="ev-axis" :x1="x(0)" :y1="y(0)" :x2="x(1)" :y2="y(1)" />
    <slot />
    <text class="ev-plot__title" :x="x(1)" :y="y(0) + 46" text-anchor="end">{{ caption }}</text>
</template>
