<script setup lang="ts">
/**
 * PLAYBOOKS: the procedures the operator repeats, on a page of their own. Experimental, behind the bridge's `playbooks`
 * switch (`bridge/tldrack/features.py`). Only the sample board has content, and only in memory.
 *
 * The address works with the switch off (a bookmark, Settings › Help), so the page says which it is, and where the switch
 * is. A switch flipped while the page is open is noticed without a reload (`agent-rack/use-feature-switch.ts`).
 */
import { defineAsyncComponent, h, onBeforeUnmount, ref } from 'vue';
import '../styles/rack-palette.css';
import { PLAYBOOKS_FEATURE, use_feature_switch } from '../agent-rack/use-feature-switch.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { RACK_PAGE, SETTINGS_PAGE } from '../config/pages.ts';
import { tab_hash } from '../settings/settings-tabs.ts';

const page = (name: string): string => new URL(name, window.location.href).href;
const settings = page(SETTINGS_PAGE + tab_hash('features'));

const { on, asked } = use_feature_switch((path) => `${bridge_origin()}${path}`, PLAYBOOKS_FEATURE);

const sample = ref(location.hash === '#sample');
const read_hash = () => {
    sample.value = location.hash === '#sample';
};
window.addEventListener('hashchange', read_hash);
onBeforeUnmount(() => window.removeEventListener('hashchange', read_hash));

const SampleBoard = defineAsyncComponent(async () => {
    const [{ default: Board }, { books, directories }] = await Promise.all([
        import('./PlaybookBoard.vue'),
        import('./sample-playbooks.ts'),
    ]);
    return () => h(Board, { books, directories });
});
</script>

<template>
    <div class="nv-board playbooks" :class="{ sample: on && sample }">
        <header class="nv-head fui-panel playbooks__head">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <strong class="fui-techtext playbooks__title">PLAYBOOKS</strong>
            <span v-if="on && sample" class="sample-note">Sample · Changes aren’t saved</span><span class="playbooks__grow"></span>
            <a class="board-btn" :href="page(RACK_PAGE)" title="Back to the rack"
                ><span class="fui-corner tl"></span><span class="fui-corner br"></span>RACK</a
            >
        </header>

        <main>
            <SampleBoard v-if="on && sample" />
            <p v-else-if="on" class="playbooks__line" role="status">No playbooks yet.</p>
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
.playbooks.sample {
    --paper: var(--rack-surface);
    --ground: var(--rack-base);
    --ink: var(--rack-text);
    --muted: var(--rack-muted);
    --accent: var(--fui-slate);
    --good: var(--color-accent-green);
    --you: var(--fui-workspace);
    --warn: var(--fui-warn);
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
    .playbooks.sample {
        color-scheme: light;
        --paper: #fff;
        --ground: #eff3f7;
        --ink: #18283b;
        --muted: #526579;
        --accent: #095e9c;
        --good: #006a4c;
        --you: #7042aa;
        --warn: #925000;
    }
}
.sample .playbooks__head {
    box-shadow: none;
    border-radius: 0;
}
.sample-note {
    color: var(--muted);
}
.sample main {
    flex: 1;
    min-height: 0;
    overflow: auto;
}
.sample :deep(:focus-visible) {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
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
