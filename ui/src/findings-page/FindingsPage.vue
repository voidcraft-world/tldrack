<script setup lang="ts">
/**
 * What the rack's agents reported and learned, on a page with room to read it: one tab per section. The rack draws only how
 * much waits here (`agent-rack/ReviewCounts.vue`). What a tab draws: owned by `SectionTab.vue` — see the note there. FINDINGS has the
 * automatic reviews and every report (`AutoReviewsStrip.vue`) above the problems (`ProblemsTab.vue`). Either is there without the
 * other: a report is read with Shared memory off, and the problems are with Adversarial review off.
 *
 * Which tabs there are, and what an address opens: owned by `page-tabs.ts` — see the note there. A switch flipped while
 * the page is open is noticed without a reload (`section-switches.ts`).
 */
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';

import { bridge_origin } from '../config/bridge-origin.ts';
import { RACK_PAGE, SETTINGS_PAGE } from '../config/pages.ts';
import { tab_for_key, tab_hash } from '../settings/settings-tabs.ts';
import {
    ADVERSARIAL_REVIEW,
    SECTION_SWITCHES,
    SHARED_MEMORY,
    finding_in_hash,
    page_view,
    reviews_in_hash,
    tab_in_hash,
    tabs_on,
    type PageTabId,
    type ReviewsAsk,
} from './page-tabs.ts';
import { use_section_switches } from './section-switches.ts';

// Off the first load: the sections and their clients are read once a tab is drawn.
const SectionTab = defineAsyncComponent(() => import('./SectionTab.vue'));
const ProblemsTab = defineAsyncComponent(() => import('./ProblemsTab.vue'));
const AutoReviewsStrip = defineAsyncComponent(() => import('./AutoReviewsStrip.vue'));

const page = (name: string): string => new URL(name, window.location.href).href;
const settings = page(SETTINGS_PAGE + tab_hash('features'));
const tab_id = (id: PageTabId): string => `findings-tab-${id}`;

const { on, asked, reread } = use_section_switches(
    (path) => `${bridge_origin()}${path}`,
    SECTION_SWITCHES.map(({ key }) => key)
);
/** What another section asked LESSONS or MEMORY to show, until the reader moves on. */
const target = ref<string | null>(null);
/** One more for each address of IDEAS, so that the tab starts on it although it is open already. */
const asks = ref(0);
/** What was asked of FINDINGS: a problem, or something of the reviews. `at` is one more for each ask, so the same one twice is two.
 *  They are no part of the tab's key: a link pressed on the rack must not take away what is being written here. */
const problem_ask = shallowRef<{ finding: string; at: number } | null>(null);
const reviews_ask = shallowRef<{ reviews: ReviewsAsk; concern: string | null; at: number } | null>(null);
let ask_count = 0;
function ask_problem(finding: string): void {
    problem_ask.value = { finding, at: ++ask_count };
}
function ask_reviews(reviews: ReviewsAsk, concern: string | null = null): void {
    reviews_ask.value = { reviews, concern, at: ++ask_count };
}
/** The tab that the address names. An address that asks for one thing is read once and then names its tab alone, so the same
 *  link works again. */
function read_address(): PageTabId | null {
    const { hash } = window.location;
    const [finding, reviews] = [finding_in_hash(hash), reviews_in_hash(hash)];
    target.value = null;
    problem_ask.value = null;
    reviews_ask.value = null;
    if (tab_in_hash(hash) === 'ideas') asks.value += 1;
    if (finding !== null) ask_problem(finding);
    if (reviews !== null) ask_reviews(reviews);
    if (finding !== null || reviews !== null) window.history.replaceState(null, '', '#findings');
    return tab_in_hash(hash);
}
const wanted = ref(read_address());
const tabs = computed(() => tabs_on(on.value ?? []));
const view = computed(() => (on.value ? page_view(wanted.value, on.value) : null));
const is_on = (key: string): boolean => on.value?.includes(key) === true;
/** The tab strip's one tab stop: the tab that is open, else the first. */
const tab_stop = computed(() => (view.value && !view.value.off ? view.value.tab.id : tabs.value[0]?.id));

// A tab opened by default is held like one that was asked for: a switch coming on elsewhere never moves the reader.
watch(view, (now) => {
    if (now) wanted.value ??= now.tab.id;
});

function select(id: PageTabId, show: string | null = null): void {
    if (id === 'ideas' && wanted.value === id) return;
    wanted.value = id;
    target.value = id === 'findings' ? null : show;
    problem_ask.value = null;
    reviews_ask.value = null;
    if (id === 'findings' && show !== null) ask_problem(show);
    window.history.replaceState(null, '', `#${id}`);
}
/** The press that asked is gone with its section, so the focus goes to the tab it opened. */
function go(id: PageTabId, show: string): void {
    select(id, show);
    focus_tab(id);
}
function focus_tab(id: PageTabId): void {
    void nextTick(() => document.getElementById(tab_id(id))?.focus());
}
function on_tab_key(event: KeyboardEvent, id: PageTabId): void {
    const next = tab_for_key(id, event.key, tabs.value);
    if (!next) return;
    event.preventDefault();
    select(next);
    focus_tab(next);
}
function on_hash_change(): void {
    wanted.value = read_address() ?? tabs.value[0]?.id ?? null;
}
onMounted(() => window.addEventListener('hashchange', on_hash_change));
onBeforeUnmount(() => window.removeEventListener('hashchange', on_hash_change));
</script>

<template>
    <div class="nv-board findings">
        <header class="nv-head fui-panel findings__head">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <h1 class="fui-techtext findings__title">FINDINGS AND LESSONS</h1>
            <a class="board-btn" :href="page(RACK_PAGE)" title="Back to the rack"
                ><span class="fui-corner tl"></span><span class="fui-corner br"></span>RACK</a
            >
        </header>

        <main>
            <div v-if="tabs.length" class="findings__tabs" role="tablist" aria-label="Sections">
                <button
                    v-for="tab in tabs"
                    :id="tab_id(tab.id)"
                    :key="tab.id"
                    class="findings__tab"
                    type="button"
                    role="tab"
                    :aria-selected="view?.tab.id === tab.id"
                    :aria-controls="view?.tab.id === tab.id ? 'findings-panel' : undefined"
                    :tabindex="tab.id === tab_stop ? 0 : -1"
                    :title="tab.about"
                    @click="select(tab.id)"
                    @keydown="on_tab_key($event, tab.id)"
                >
                    {{ tab.label }}
                </button>
            </div>
            <section v-if="view && !view.off" id="findings-panel" role="tabpanel" :aria-labelledby="tab_id(view.tab.id)" tabindex="0">
                <template v-if="view.tab.id === 'findings'">
                    <h2 class="findings__unseen">{{ view.tab.label }}</h2>
                    <div class="findings__strip">
                        <AutoReviewsStrip
                            :reviews_on="is_on(ADVERSARIAL_REVIEW.key)"
                            :has_findings="is_on(SHARED_MEMORY.key)"
                            :ask="reviews_ask"
                            :settings="settings"
                            @taken="reviews_ask = null"
                            @switched="reread"
                            @show_finding="ask_problem"
                        />
                    </div>
                    <ProblemsTab
                        v-if="is_on(SHARED_MEMORY.key)"
                        :target="null"
                        :ask="problem_ask"
                        :reviews_on="is_on(ADVERSARIAL_REVIEW.key)"
                        :has_lessons="tabs.some(({ id }) => id === 'lessons')"
                        @show_lesson="go('lessons', $event)"
                        @show_review="({ id, concern }) => ask_reviews({ do: 'read', id }, concern)"
                        @gone="reread"
                    />
                    <p v-else class="findings__line" role="status">
                        Bugs are not kept here while <b>{{ SHARED_MEMORY.title }}</b> is off. Switch it on in
                        <a :href="settings">Settings → Features</a>.
                    </p>
                </template>
                <template v-else>
                    <h2 class="findings__section">{{ view.tab.label }}</h2>
                    <p class="findings__line">{{ view.tab.about }}</p>
                    <SectionTab
                        :key="`${view.tab.id} ${asks}`"
                        :tab="view.tab"
                        :target="target"
                        :has_memory="tabs.some(({ id }) => id === 'memory')"
                        @go="go"
                        @gone="reread"
                    />
                </template>
            </section>
            <p v-else-if="view" class="findings__line" role="status">
                {{ view.tab.label }} is off. Switch on
                <template v-for="({ key, title }, index) in view.tab.needs" :key="key"
                    ><template v-if="index"> or </template><b>{{ title }}</b></template
                >
                in <a :href="settings">Settings → Features</a>.
            </p>
            <p v-else-if="on" class="findings__line" role="status">
                Every section of this page is off. Switch one on in <a :href="settings">Settings → Features</a>:
                {{ SECTION_SWITCHES.map(({ title }) => title).join(', ') }}.
            </p>
            <p v-else-if="asked" class="fui-callout fui-callout--warn" role="alert">
                The bridge is not answering. Start it, and this page fills by itself.
            </p>
        </main>
    </div>
</template>

<style scoped>
/* The rack's own colours, so a section looks here as it does there. */
.findings {
    --fui-accent: var(--fui-slate);
    --fui-text: var(--rack-text);
    --fui-text-dim: var(--rack-muted);
    --fui-glass-fill: var(--rack-surface);
    --fui-glass-slate: var(--rack-surface);
    background: var(--rack-base);
    color: var(--rack-text);
}
/* The same paper and ink as the PLAYBOOKS page in light (`playbooks/PlaybooksPage.vue`), under the rack's names. */
@media (prefers-color-scheme: light) {
    .findings {
        --rack-surface: #fff;
        --rack-raised: #e3eaf1;
        --rack-base: #eff3f7;
        --rack-text: #18283b;
        --rack-muted: #526579;
        --fui-slate: #095e9c;
        --fui-warn: #925000;
        --fui-bad: #b3261e;
        --color-accent-green: #006a4c;
        --color-text-slate: var(--rack-text);
    }
}
.findings__head {
    justify-content: space-between;
    box-shadow: none;
}
.findings__title {
    margin: 0;
    font-size: 0.95rem;
    color: var(--fui-text);
}
.findings a.board-btn {
    text-decoration: none;
}
.findings__tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    margin-bottom: 12px;
    border-bottom: 1px solid color-mix(in srgb, var(--rack-muted) 35%, transparent);
}
.findings__tab {
    min-height: 36px;
    padding: 6px 12px;
    border: 0;
    border-bottom: 3px solid transparent;
    background: none;
    color: var(--rack-muted);
    font: 600 0.75rem var(--fui-mono);
    letter-spacing: 0.06em;
    cursor: pointer;
}
.findings__tab:hover {
    color: var(--rack-text);
}
.findings__tab[aria-selected='true'] {
    border-bottom-color: var(--fui-accent);
    background: var(--rack-raised);
    color: var(--rack-text);
}
.findings :focus-visible {
    outline: 2px solid var(--fui-accent);
    outline-offset: 2px;
}
.findings__section {
    margin: 4px 2px;
    font-size: 1.1rem;
}
/* FINDINGS starts with what is on it: its tab names it, and the heading is for a reader of headings. */
.findings__unseen {
    position: absolute;
    width: 1px;
    height: 1px;
    margin: 0;
    overflow: hidden;
    clip-path: inset(50%);
}
/* Its height from the start, so that the problems do not move when it is there. */
.findings__strip {
    min-height: 54px;
    margin-bottom: 12px;
}
.findings__line {
    margin: 8px 2px;
    max-width: 76ch;
    line-height: 1.5;
    color: var(--rack-muted);
}
.findings__line b {
    color: var(--rack-text);
}
.findings__line a {
    color: var(--fui-accent);
}
.findings .fui-callout--warn {
    border-left-color: var(--fui-warn);
    color: var(--fui-warn);
}
</style>
