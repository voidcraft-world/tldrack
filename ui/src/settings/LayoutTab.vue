<template>
    <p class="st-card__about">Quick view shares these choices with the rack in this browser. Canvas placement applies on wide screens.</p>
    <p v-if="!stored" role="alert">Browser storage is unavailable. Changes will only last on this page.</p>
    <div class="st-sketch" :class="canvas_layout" aria-label="Workspace preview">
        <div>{{ session_view === 'list' ? 'List' : 'Graph' }} {{ session_stats === 'on' ? '· 12' : '' }}</div>
        <div class="st-term">Terminal</div>
        <div v-if="canvas_layout !== 'off'" class="st-canvas">Canvas</div>
    </div>
    <section class="fui-panel st-card">
        <h3>Workspace</h3>
        <label class="st-account"
            >Session view
            <select v-model="session_view">
                <option value="list">List</option>
                <option value="graph">Graph</option>
            </select>
        </label>
        <label class="st-account"
            >Density
            <select v-model="density">
                <option value="comfortable">Comfortable</option>
                <option value="compact">Compact</option>
                <option value="dense">Extra compact</option>
            </select>
        </label>
        <div class="st-account">
            Session stats
            <SettingSwitch label="Session stats" :on="session_stats === 'on'" @set="session_stats = $event ? 'on' : 'off'" />
        </div>
        <label class="st-account"
            >Canvas placement
            <select v-model="canvas_layout">
                <option v-for="(label, key) in CANVAS_PLACEMENTS" :key="key" :value="key">{{ label }}</option>
            </select>
        </label>
    </section>
</template>

<script setup lang="ts">
import { CANVAS_PLACEMENTS } from '../agent-rack/agent-canvas.ts';
import { use_rack_layout } from '../agent-rack/use-rack-layout.ts';
import SettingSwitch from './SettingSwitch.vue';

const { stored, density, session_view, session_stats, canvas_layout } = use_rack_layout();
</script>
