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
import { PLAYBOOKS_FEATURE, use_feature_switch } from '../agent-rack/use-feature-switch.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { RACK_PAGE, SETTINGS_PAGE } from '../config/pages.ts';
import { tab_hash } from '../settings/settings-tabs.ts';

const page = (name: string): string => new URL(name, window.location.href).href;
const settings = page(SETTINGS_PAGE + tab_hash('features'));

const { on, asked } = use_feature_switch((path) => `${bridge_origin()}${path}`, PLAYBOOKS_FEATURE);

const PlaybookBoard = defineAsyncComponent(() => import('./PlaybookBoard.vue'));
</script>

<template>
    <div class="nv-board playbooks" :class="{ live: on }">
        <header class="nv-head fui-panel playbooks__head">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <h1 class="fui-techtext playbooks__title">PLAYBOOKS</h1>
            <span class="playbooks__grow"></span>
            <a class="board-btn" :href="page(RACK_PAGE)" title="Back to the rack"
                ><span class="fui-corner tl"></span><span class="fui-corner br"></span>RACK</a
            >
        </header>

        <main>
            <PlaybookBoard v-if="on" />
            <p v-else-if="on === false" class="playbooks__line" role="status">
                Playbooks are off. Switch on <b>Playbooks</b> in <a :href="settings">Settings → Features</a>.
            </p>
            <p v-else-if="asked" class="fui-callout fui-callout--warn" role="alert">
                The bridge is not answering. Start it, and this page fills by itself.
            </p>
        </main>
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
    .playbooks.live {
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
.live main {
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
