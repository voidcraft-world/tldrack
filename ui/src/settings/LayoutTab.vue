<template>
    <p class="st-card__about">Quick view shares these choices with the rack in this browser. Canvas placement applies on wide screens.</p>
    <p v-if="!stored" role="alert">Browser storage is unavailable. Changes will only last on this page.</p>
    <div class="st-sketch" :class="canvas_layout" aria-label="Workspace preview">
        <div>{{ RACK_LAYOUT.session_view.labels[session_view] }} {{ session_stats === 'on' ? '· 12' : '' }}</div>
        <div class="st-term">Terminal</div>
        <div v-if="canvas_layout !== 'off'" class="st-canvas">Canvas</div>
    </div>
    <section class="fui-panel st-card">
        <h3>Workspace</h3>
        <label class="st-account"
            >{{ words.session_view.title }}
            <select v-model="session_view" data-setting="browser.session_view">
                <option v-for="(label, key) in RACK_LAYOUT.session_view.labels" :key="key" :value="key">{{ label }}</option>
            </select>
        </label>
        <label class="st-account"
            >{{ words.density.title }}
            <select v-model="density" data-setting="browser.density">
                <option v-for="(label, key) in RACK_LAYOUT.density.labels" :key="key" :value="key">{{ label }}</option>
            </select>
        </label>
        <div class="st-account">
            {{ words.session_stats.title }}
            <SettingSwitch
                data-setting="browser.session_stats"
                :label="words.session_stats.title"
                :on="session_stats === 'on'"
                @set="session_stats = $event ? 'on' : 'off'"
            />
        </div>
        <label class="st-account"
            >{{ words.canvas_placement.title }}
            <select v-model="canvas_layout" data-setting="browser.canvas_placement">
                <option v-for="(label, key) in RACK_LAYOUT.canvas_layout.labels" :key="key" :value="key">{{ label }}</option>
            </select>
        </label>
    </section>
</template>

<script setup lang="ts">
import { RACK_LAYOUT } from '../agent-rack/rack-layout.ts';
import { use_rack_layout } from '../agent-rack/use-rack-layout.ts';
import SettingSwitch from './SettingSwitch.vue';
import { BROWSER_SETTINGS as words } from './browser-settings.ts';

const { stored, density, session_view, session_stats, canvas_layout } = use_rack_layout();
</script>
