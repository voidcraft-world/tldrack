<template>
    <div class="nv-board lr st">
        <header class="st-head">
            <h1>Settings</h1>
            <span class="st-origin" :title="origin">{{ origin_label }}</span>
            <a v-if="links[0]" class="board-btn" :href="links[0].href" @click="back_to_rack">← Back to rack</a>
        </header>
        <div class="st-window">
            <aside class="st-side">
                <div class="st-brand">
                    <svg viewBox="0 0 32 32" aria-hidden="true">
                        <path d="M2 3h28v7H2zM2 13h21v7H2zM2 23h14v7H2zM26 13h4v7h-4zm-7 10h11v7H19z" />
                    </svg>
                    TLDRack
                </div>
                <label class="st-search">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6" /></svg>
                    <input
                        ref="search"
                        v-model="query"
                        type="search"
                        placeholder="Find a setting"
                        aria-label="Find a setting"
                        @keydown.enter.prevent="open_first"
                        @keydown.esc="query = ''"
                    />
                </label>
                <select
                    class="st-mobile"
                    :value="tab"
                    aria-label="Settings section"
                    @change="select(tab_from_hash(($event.target as HTMLSelectElement).value))"
                >
                    <option v-for="item in SETTINGS_TABS" :key="item.id" :value="item.id">{{ item.label }}</option>
                </select>
                <div
                    class="st-nav"
                    :class="{ 'is-searching': query.trim() }"
                    role="tablist"
                    aria-label="Settings"
                    aria-orientation="vertical"
                >
                    <template v-for="(entry, i) in visible" :key="entry.id">
                        <span v-if="entry.group !== visible[i - 1]?.group" class="st-group" aria-hidden="true">{{ entry.group }}</span>
                        <button
                            :id="tab_id(entry.id)"
                            type="button"
                            role="tab"
                            :aria-selected="tab === entry.id"
                            :aria-controls="tab === entry.id ? 'st-panel' : undefined"
                            :tabindex="entry.id === focus_tab ? 0 : -1"
                            :title="entry.title"
                            @click="select(entry.id)"
                            @keydown="on_tab_key($event, entry.id)"
                        >
                            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="icons[entry.id]" /></svg>{{ entry.label }}
                        </button>
                    </template>
                </div>
                <p v-if="!visible.length" role="status">{{ reading ? 'Searching switches…' : 'No matches. Try “font” or “launch”.' }}</p>
            </aside>
            <main id="st-panel" class="st-panel" role="tabpanel" :aria-label="current.label" tabindex="0">
                <div>
                    <div class="st-group">{{ scope }}</div>
                    <h2 class="st-heading">{{ current.label }}</h2>
                </div>
                <SettingsRequestCard
                    v-if="asked"
                    class="st-asks"
                    :view="asked"
                    restart_href="#plugins"
                    @press="(value) => requests?.act(value)"
                />
                <BridgeDown
                    v-if="bridge.down.value && current.group !== 'This browser' && tab !== 'help'"
                    :failure="bridge.down.value"
                    @retry="bridge.retry()"
                />
                <ProfilesTab v-if="tab === 'profiles'" @models="show_models" />
                <section v-else-if="tab === 'help'" class="fui-panel st-card">
                    <a
                        v-for="link in links.slice(1)"
                        :key="link.href"
                        class="st-tool"
                        :href="link.href"
                        :target="'tldrack-' + link.label.split(' ').pop()?.toLowerCase()"
                    >
                        <strong>{{ link.label }} ↗</strong><span>{{ link.title }}</span>
                    </a>
                    <h3>Keyboard shortcuts</h3>
                    <p>
                        Press / to search and Enter to open the first match. Use arrow keys to move between sections and Escape to clear
                        search.
                    </p>
                </section>
                <component v-else :is="panels[tab]" :key="tab" v-bind="tab === 'models' ? { profile_id: selected_profile } : {}" />
            </main>
        </div>
    </div>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import { bridge_origin } from '../config/bridge-origin.ts';
import { unlock_local_access } from '../engine/terminal/local-network-gate.ts';
import LaunchModelsCard from './LaunchModelsCard.vue';
import DirectoriesTab from './DirectoriesTab.vue';
import BridgeDown from './BridgeDown.vue';
import type { SettingsRequestsOwner, SettingsRequestsView } from '../agent-rack/settings-requests-client.ts';
import { fetch_features, PLUGINS_GROUP } from './features-client.ts';
import { provide_page_bridge } from './page-bridge.ts';
import {
    LAST_TAB,
    SETTINGS_TABS,
    matching_tabs,
    page_links,
    tab_for_key,
    tab_from_hash,
    tab_hash,
    type SettingsTabId,
    type SwitchTitles,
} from './settings-tabs.ts';

const icons = {
    directories: 'M2 6V4h8l2 3h10v13H2ZM2 10h20',
    profiles: 'M15 20v-2a6.5 5 0 0 0-13 0v2M12 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0M16 4a3 3 0 0 1 0 6m1 4q5 0 5 6',
    models: 'M12 2 3 7v10l9 5 9-5V7ZM3 7l9 5 9-5M12 12v10',
    layout: 'M3 4h18v16H3ZM9 4v16m6-16v16M3 11h6',
    'terminal-fx': 'M2 12h5l3-8 4 16 3-8h5M18 3v6m-3-3h6',
    appearance: 'M3 5h18v14H3ZM6 9l3 3-3 3m6 0h5',
    setup: 'M21 6a6 6 0 0 1-7 8L6 22l-4-4 8-8a6 6 0 0 1 8-7l-4 4 3 3Z',
    features: 'M3 6h5m4 0h9M3 12h11m4 0h3M3 18h3m4 0h11M8 4h4v4H8ZM14 10h4v4h-4ZM6 16h4v4H6Z',
    plugins: 'M4 4h5a3 3 0 0 1 6 0h5v5a3 3 0 0 1 0 6v5h-6a3 3 0 0 0-6 0H4V4Z',
    help: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 4 3q-1 .5-1 2m0 3v.1',
};
/** Read right after the first paint, opened or not: they need no bridge, so they must open when it is down, and it serves them. */
const appearance_tab = () => import('./AppearanceTab.vue');
const layout_tab = () => import('./LayoutTab.vue');
const panels = {
    setup: defineAsyncComponent(() => import('./SetupTab.vue')),
    features: defineAsyncComponent(() => import('./FeaturesTab.vue')),
    plugins: defineAsyncComponent(() => import('./PluginsTab.vue')),
    models: LaunchModelsCard,
    directories: DirectoriesTab,
    appearance: defineAsyncComponent(appearance_tab),
    'terminal-fx': defineAsyncComponent(() => import('./TerminalFxTab.vue')),
    layout: defineAsyncComponent(layout_tab),
};
const ProfilesTab = defineAsyncComponent(() => import('./ProfilesTab.vue'));
const SettingsRequestCard = defineAsyncComponent(() => import('../agent-rack/SettingsRequestCard.vue'));
const bridge = provide_page_bridge();
const origin = bridge_origin();
const origin_label = origin.replace(/^https?:\/\//, '');
const links = page_links(window.location.href);
const query = ref('');
const search = ref<HTMLInputElement>();
/** What agents ask to change, and the report of this browser's settings: owned by `agent-rack/settings-requests-client.ts`. */
const asked = shallowRef<SettingsRequestsView>();
let requests: SettingsRequestsOwner | undefined;
let left = false;
/** After the first paint: most openings have no request, and the report can wait. */
async function watch_requests(): Promise<void> {
    const { create_settings_requests_owner } = await import('../agent-rack/settings-requests-client.ts');
    if (left) return;
    const owner = create_settings_requests_owner({
        base_url: (path) => origin + path,
        told: false,
        on_change: () => (asked.value = owner.view()),
    });
    requests = owner;
}
// A restart that this page sees. One between two reads: `settings-requests-client.ts` notices it.
watch(bridge.restarts, () => requests?.renewed());
const selected_profile = ref('');
const tab_id = (id: SettingsTabId): string => 'st-tab-' + id;
const tab = ref<SettingsTabId>(requested_tab());
const switches = ref<SwitchTitles>({});
const reading = shallowRef<Promise<void>>();
const visible = computed(() => matching_tabs(query.value, switches.value));

// The panels are lazy. Read their switch names once per search, even if neither has opened.
watch([() => !!query.value.trim(), bridge.asks], ([searching]) => {
    if (searching && !reading.value) reading.value = read_switch_titles();
});

async function read_switch_titles(): Promise<void> {
    const result = bridge.note(await fetch_features());
    reading.value = undefined;
    if (!result.ok) return;
    const titles: SwitchTitles = {};
    for (const { group, title } of result.data.features) {
        const id = group === PLUGINS_GROUP ? 'plugins' : 'features';
        (titles[id] ??= []).push(title);
    }
    switches.value = titles;
}

const current = computed(() => SETTINGS_TABS.find((item) => item.id === tab.value) ?? SETTINGS_TABS[0]);
const scope = computed(() => {
    if (current.value.group === 'Launch') return 'Launch · All devices';
    if (tab.value === 'features') return 'Browser & bridge';
    if (tab.value === 'help') return 'Navigation';
    return current.value.group === 'System' ? 'Bridge · All devices' : 'This browser';
});
const focus_tab = computed(() => (visible.value.some((item) => item.id === tab.value) ? tab.value : visible.value[0]?.id));

function select(id: SettingsTabId, clear = true): void {
    if (clear) query.value = '';
    if (id !== 'models') selected_profile.value = '';
    tab.value = id;
    try {
        window.history.replaceState(null, '', tab_hash(id));
        localStorage.setItem(LAST_TAB, id);
    } catch {
        /* The selection still lasts this visit. */
    }
}
function show_models(id: string): void {
    selected_profile.value = id;
    select('models');
}
async function open_first(): Promise<void> {
    const requested = query.value;
    if (!visible.value.length) await reading.value;
    if (query.value !== requested || !visible.value.length) return;
    select(visible.value[0].id);
    void nextTick(() => document.getElementById('st-panel')?.focus());
}
function on_tab_key(event: KeyboardEvent, id: SettingsTabId): void {
    const next = tab_for_key(id, event.key, visible.value);
    if (!next) return;
    event.preventDefault();
    select(next, false);
    void nextTick(() => document.getElementById(tab_id(next))?.focus());
}
/** The open tab reads the bridge again once a press has moved something there. */
const decided = computed(() => asked.value?.requests.filter(({ request }) => request.state === 'decided').length ?? 0);
watch(decided, (now, before) => {
    if (now > before) bridge.retry();
});
function requested_tab(): SettingsTabId {
    let hash = window.location.hash;
    if (!hash) {
        try {
            hash = localStorage.getItem(LAST_TAB) ?? '';
        } catch {
            /* Storage is optional. */
        }
    }
    return tab_from_hash(hash);
}
function on_hash_change(): void {
    select(requested_tab());
}
function back_to_rack(event: MouseEvent): void {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    try {
        const opener = window.opener;
        if (!opener || opener.closed || opener.location.origin !== location.origin) return;
        if (!links.length) return;
        const rack = new URL(links[0].href);
        if (![rack.pathname, new URL('.', rack).pathname].includes(opener.location.pathname)) return;
        opener.focus();
        event.preventDefault();
        window.close();
    } catch {
        /* The link works even after the opener navigates away. */
    }
}
function on_key(event: KeyboardEvent): void {
    if (
        event.key !== '/' ||
        event.metaKey ||
        event.altKey ||
        event.ctrlKey ||
        (event.target instanceof HTMLElement && event.target.closest('input, textarea, select, [contenteditable]'))
    )
        return;
    event.preventDefault();
    search.value?.focus();
}
onMounted(() => {
    unlock_local_access();
    on_hash_change();
    void watch_requests();
    void Promise.allSettled([appearance_tab(), layout_tab()]);
    window.addEventListener('hashchange', on_hash_change);
    window.addEventListener('keydown', on_key);
});
onBeforeUnmount(() => {
    left = true;
    requests?.dispose();
    window.removeEventListener('hashchange', on_hash_change);
    window.removeEventListener('keydown', on_key);
});
</script>
