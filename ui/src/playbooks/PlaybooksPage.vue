<script setup lang="ts">
/**
 * PLAYBOOKS: the procedures the operator repeats, on a page of their own. Experimental, behind the bridge's `playbooks`
 * switch (`bridge/tldrack/features.py`). The board itself is `PlaybookBoard.vue`, off the first paint, and it is there only
 * while the switch is on.
 *
 * The address works with the switch off (a bookmark, Settings › Help), so the page says which it is, and where the switch
 * is. A switch flipped while the page is open is noticed without a reload (`agent-rack/use-feature-switch.ts`).
 */
import { defineAsyncComponent } from 'vue';
import '../styles/rack-palette.css';
import '../styles/native-view-board.css';
import type { RackSession } from '../engine/terminal/multi-terminal-layout.ts';
import type { RackBoard } from './run-address.ts';
import { PLAYBOOKS_FEATURE, use_feature_switch } from '../agent-rack/use-feature-switch.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { RACK_PAGE, SETTINGS_PAGE } from '../config/pages.ts';
import { tab_hash } from '../settings/settings-tabs.ts';

defineProps<{ target?: RackBoard; sessions?: RackSession[]; heard?: number }>();
const emit = defineEmits<{ close: []; select: [name: string] }>();

const page = (name: string): string => new URL(name, window.location.href).href;
const settings = page(SETTINGS_PAGE + tab_hash('features'));

const { on, asked } = use_feature_switch((path) => `${bridge_origin()}${path}`, PLAYBOOKS_FEATURE);

const PlaybookBoard = defineAsyncComponent(() => import('./PlaybookBoard.vue'));
</script>

<template>
    <div class="nv-board playbooks" :class="{ live: on, inline: target }">
        <header v-if="!target" class="nv-head fui-panel playbooks__head">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <h1 class="fui-techtext playbooks__title">PLAYBOOKS</h1>
            <span class="playbooks__grow"></span>
            <a class="board-btn" :href="page(RACK_PAGE)" title="Back to the rack"
                ><span class="fui-corner tl"></span><span class="fui-corner br"></span>RACK</a
            >
        </header>

        <div v-else class="inline-head">
            <strong>PLAYBOOK</strong>
            <button type="button" class="board-btn" @click="emit('close')">Back to rack</button>
        </div>
        <component :is="target ? 'div' : 'main'" class="content">
            <PlaybookBoard
                v-if="on"
                :key="target?.run ?? target?.playbook"
                :target="target"
                :sessions="sessions"
                :heard="heard"
                @select="emit('select', $event)"
            />
            <p v-else-if="on === false" class="playbooks__line" role="status">
                Playbooks are off. Switch on <b>Playbooks</b> in <a :href="settings">Settings → Features</a>.
            </p>
            <p v-else-if="asked" class="fui-callout fui-callout--warn" role="alert">
                The bridge is not answering. Start it, and this page fills by itself.
            </p>
        </component>
    </div>
</template>

<style scoped>
.playbooks {
    --fui-accent: rgba(157, 218, 255, 0.9);
}
.playbooks.live {
    --paper: var(--rack-surface);
    --ground: var(--rack-base);
    --ink: var(--rack-text);
    --muted: var(--rack-muted);
    --accent: var(--fui-slate);
    --good: var(--color-accent-green);
    --you: var(--fui-workspace);
    --warn: var(--fui-warn);
    --danger: #ff9298;
    --line: color-mix(in srgb, var(--muted) 35%, transparent);
    --tint: color-mix(in srgb, var(--accent) 10%, var(--paper));
    --fui-accent: var(--accent);
    --fui-glass-fill: var(--paper);
    --fui-glass-slate: var(--paper);
    --color-text-slate: var(--ink);
    --fui-text: var(--ink);
    background: var(--ground);
    color: var(--ink);
    font-size: 14px;
    height: 100dvh;
    min-height: 580px;
    padding: 0;
    gap: 0;
}
@media (prefers-color-scheme: light) {
    .playbooks.live:not(.inline) {
        color-scheme: light;
        --paper: #fff;
        --ground: #eff3f7;
        --ink: #18283b;
        --muted: #526579;
        --accent: #095e9c;
        --good: #006a4c;
        --you: #7042aa;
        --warn: #925000;
        --danger: #ae2542;
    }
}
.live .playbooks__head {
    box-shadow: none;
    border-radius: 0;
}
.playbooks.inline {
    height: auto;
    min-height: 0;
    container-type: inline-size;
    background: var(--rack-surface);
}
.inline-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 8px 16px;
    font: 600 12px var(--fui-mono);
    letter-spacing: 0.1em;
    color: var(--rack-muted);
    border-bottom: 1px solid var(--line);
}
.live .content {
    flex: 1;
    min-height: 0;
    overflow: auto;
}
/* The directory of the pane that sent the page here, wherever it is drawn: `run-address.ts`. */
.live :deep(.your-pane) {
    display: inline-block;
    flex: none;
    padding: 1px 6px;
    border: 1px solid var(--good);
    border-radius: 9px;
    color: var(--good);
    font: 600 11px var(--fui-mono);
    text-transform: uppercase;
}
.live :deep(:focus-visible) {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
}
.playbooks__head {
    position: relative;
}
.playbooks__title {
    margin: 0;
    font-size: 0.95rem;
    color: var(--fui-text);
}
.playbooks__grow {
    flex: 1 1 auto;
}
.playbooks a.board-btn {
    text-decoration: none;
}
.playbooks__line {
    margin: 8px 2px;
    max-width: 76ch;
    color: var(--fui-text-dim);
}
.playbooks__line b {
    color: var(--fui-text);
}
.playbooks__line a {
    color: var(--fui-accent);
}
</style>
