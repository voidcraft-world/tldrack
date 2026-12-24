<script setup lang="ts">
/**
 * PLAYBOOKS: the procedures the operator repeats, on a page of their own. Experimental, behind the bridge's `playbooks`
 * switch (`bridge/tldrack/features.py`), and empty: nothing makes or runs a playbook yet.
 *
 * The address works with the switch off (a bookmark, Settings › Help), so the page says which it is, and where the switch
 * is. A switch flipped while the page is open is noticed without a reload (`agent-rack/use-feature-switch.ts`).
 */
import { PLAYBOOKS_FEATURE, use_feature_switch } from '../agent-rack/use-feature-switch.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { RACK_PAGE, SETTINGS_PAGE } from '../config/pages.ts';
import { tab_hash } from '../settings/settings-tabs.ts';

const page = (name: string): string => new URL(name, window.location.href).href;
const settings = page(SETTINGS_PAGE + tab_hash('features'));

const { on, asked } = use_feature_switch((path) => `${bridge_origin()}${path}`, PLAYBOOKS_FEATURE);
</script>

<template>
    <div class="nv-board playbooks">
        <header class="nv-head fui-panel playbooks__head">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <strong class="fui-techtext playbooks__title">PLAYBOOKS</strong>
            <span class="playbooks__grow"></span>
            <a class="board-btn" :href="page(RACK_PAGE)" title="Back to the rack"
                ><span class="fui-corner tl"></span><span class="fui-corner br"></span>RACK</a
            >
        </header>

        <main>
            <p v-if="on" class="playbooks__line" role="status">No playbooks yet.</p>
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
.playbooks__head {
    position: relative;
}
.playbooks__title {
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
