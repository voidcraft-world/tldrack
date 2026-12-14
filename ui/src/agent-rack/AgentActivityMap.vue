<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import type { RackSession } from '../engine/terminal/multi-terminal-layout.ts';
import { useRackPrefs } from '../composables/useRackPrefs.ts';
import { activity_key, MAP_SAMPLE_LIMIT } from './activity-history.ts';
import { ACTIVITY_HISTORIES } from './use-activity-history.ts';
import { activity_trail, count_text, STATIONS } from './activity-map-renderer.ts';
import {
    ACTIVITY_LIMITS, activity_limit, activity_map_image, activity_target, activity_view, activity_map, ranked_activity,
    type StationId,
} from './activity-map.ts';

const props = defineProps<{ agent: RackSession; stale?: boolean; compact?: boolean }>();
const histories = inject(ACTIVITY_HISTORIES)!;
const identity = computed(() => activity_key(props.agent));
const history = computed(() => histories.get(identity.value));
const map = computed(() => history.value && activity_view(activity_map(history.value, props.agent), !!props.stale));
const log = ref<HTMLDialogElement | null>(null);
const log_open = ref(false);
const observed_time = new Intl.DateTimeFormat(undefined, { dateStyle: 'short', timeStyle: 'medium' });
const observations = computed(() => history.value?.trail.toReversed() ?? []);
function open_history(): void {
    log_open.value = true;
    log.value?.showModal();
}
const expanded = ref(false);
const dialog = ref<HTMLDialogElement | null>(null);
const full = ref(false);
const storage_key = 'tldrack:activity-limit';
const limit = ref(activity_limit(null));
function load_limit(): void {
    try { limit.value = activity_limit(localStorage.getItem(storage_key)); } catch { /* session only */ }
}
load_limit();
function change_limit(): void {
    expanded.value = false;
    try { localStorage.setItem(storage_key, String(limit.value)); } catch { /* session only */ }
}
function on_storage(event: StorageEvent): void {
    if (event.key === storage_key || event.key === null) load_limit();
}

const rows = computed(() => map.value ? ranked_activity(map.value, expanded.value ? 'all' : limit.value) : []);
const maximum = computed(() => map.value?.board.counts[rows.value[0]] || 1);
const trail = computed(() => map.value ? activity_trail(map.value, 3) : []);
const context = computed(() => map.value?.board.context == null ? null : Math.round(map.value.board.context));
const status = computed(() => {
    if (props.stale) return 'Stale data';
    if (map.value?.state === 'attention') return 'Needs you';
    return map.value?.state === 'busy' ? 'Working' : map.value?.label;
});
const detail = computed(() => {
    const current = map.value;
    if (!current) return '';
    if (props.stale) return 'Waiting for fresh data';
    if (current.state !== 'busy') return '';
    const target = activity_target(props.agent);
    if (target) return current.label + ' · ' + target;
    return current.label === status.value ? '' : current.label;
});

const icons: Record<StationId, string> = {
    files: 'M5 3h9l5 5v13H5zM14 3v6h5M9 13h6M9 17h5',
    shell: 'M3 5h18v14H3zM7 9l3 3-3 3m6 0h4',
    model: 'M12 2l3 7 7 3-7 3-3 7-3-7-7-3 7-3z',
    agents: 'M4 21v-4q0-4 5-4t5 4v4M9 10a3.5 3.5 0 1 0 0-7 3.5 3.5 0 1 0 0 7M15 4a3 3 0 0 1 0 6M16 13q5 0 5 4v4',
    web: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M3 12h18M12 3q-8 9 0 18 8-9 0-18',
    browser: 'M2 4h20v16H2zM2 9h20M6 6.5h.5M10 6.5h.5',
    you: 'M12 11a4 4 0 1 1 0-8 4 4 0 1 1 0 8M5 21v-2a7 5 0 0 1 14 0v2',
    memory: 'M4 5a8 3 0 1 0 16 0 8 3 0 1 0-16 0v14a8 3 0 0 0 16 0V5M4 12a8 3 0 0 0 16 0',
    skills: 'M12 2l10 10-10 10L2 12zM7 12l5 5 5-5',
    hooks: 'M5 4v9q0 5 5 5h10m-4-4 4 4-4 4',
};

const diagram = ref<HTMLImageElement | null>(null);
const viewport = ref({ width: 720, height: 292 });
let resize: ResizeObserver | null = null;
watch(diagram, (next, previous) => {
    if (previous) resize?.unobserve(previous);
    if (next) resize?.observe(next);
});
const prefs = useRackPrefs();
const reduced_motion = ref(false);
let preference: MediaQueryList | null = null;
function motion_changed(): void { reduced_motion.value = preference?.matches ?? false; }
const animate = computed(() => prefs.value.motion && !reduced_motion.value && map.value?.state === 'busy');
watch(identity, () => {
    expanded.value = false;
    dialog.value?.close();
    log.value?.close();
});
const source = computed(() => full.value && map.value ? activity_map_image(
    map.value, Date.now(), animate.value, viewport.value,
) : null);
function open_map(): void {
    full.value = true;
    dialog.value?.showModal();
}
onMounted(() => {
    resize = new ResizeObserver(([entry]) => {
        const width = Math.round(entry.contentRect.width), height = Math.round(entry.contentRect.height);
        if (width > 0 && height > 0 && (width !== viewport.value.width || height !== viewport.value.height)) viewport.value = { width, height };
    });
    preference = window.matchMedia('(prefers-reduced-motion: reduce)');
    motion_changed();
    preference.addEventListener('change', motion_changed);
    window.addEventListener('storage', on_storage);
});
onBeforeUnmount(() => {
    resize?.disconnect();
    preference?.removeEventListener('change', motion_changed);
    window.removeEventListener('storage', on_storage);
});
</script>

<template>
    <section class="activity-map" :class="{ 'activity-map--compact': compact }" aria-label="Live agent activity map">
        <div v-if="map" class="breakdown" :data-state="map.state">
            <header class="meta">
                <span class="name" :title="[map.name, map.board.model].filter(Boolean).join(' · ')"><strong>{{ map.name }}</strong><template v-if="map.board.model"> · {{ map.board.model }}</template></span>
                <span v-if="context !== null" class="context">
                    <span class="gauge" :class="{ high: context > 85 }" aria-hidden="true"><i :style="{ width: context + '%' }" /></span>{{ context }}% context used
                </span>
            </header>
            <div class="task" role="status">
                <strong>{{ status }}</strong>
                <code v-if="detail" :title="detail">{{ detail }}</code>
            </div>
            <ul v-if="rows.length" aria-label="Observed changes by category" title="Changes observed for this session in this tab">
                <li v-for="id in rows" :key="id" :aria-current="id === map.active ? 'true' : undefined"
                    :class="{ entering: animate && id === map.active && !expanded && rows.length > limit }">
                    <span class="category">
                        <svg aria-hidden="true" viewBox="0 0 24 24"><path :d="icons[id]" /></svg>
                        {{ STATIONS[id].label }}
                    </span>
                    <span class="bar" aria-hidden="true"><i :style="{ width: 100 * (map.board.counts[id] ?? 0) / maximum + '%' }" /></span>
                    <strong v-if="id === map.active" class="now">
                        <span v-if="animate" class="signal" aria-hidden="true"><i /><i /><i /></span>NOW
                    </strong>
                    <span class="count" :title="String(map.board.counts[id] ?? 0)">{{ count_text(map.board.counts[id] ?? 0) }}</span>
                </li>
            </ul>
            <footer>
                <span class="trail" aria-label="Recent activity">
                    <template v-for="(id, index) in trail" :key="index">
                        <span v-if="index" aria-hidden="true">→</span>
                        <span :class="{ latest: index === trail.length - 1 && id === map.active }">{{ STATIONS[id].label }}</span>
                    </template>
                </span>
                <div class="tools">
                    <button type="button" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? 'Top ' + limit : 'All 10' }}</button>
                    <button type="button" aria-haspopup="dialog" @click="open_history">History</button>
                    <button type="button" aria-haspopup="dialog" @click="open_map">Full map <span aria-hidden="true">↗</span></button>
                </div>
            </footer>
            <dialog ref="log" class="history" aria-label="Activity history" @close="log_open = false">
                <header><strong>Activity history</strong><button type="button" @click="log?.close()">Close ×</button></header>
                <p class="name" :title="map.name">{{ map.name }}</p>
                <template v-if="log_open">
                    <template v-if="observations.length">
                        <p>Latest {{ observations.length }} observations in this tab, newest first. Keeps up to {{ MAP_SAMPLE_LIMIT }}.</p>
                        <ol tabindex="0" aria-label="Observed activity">
                            <li v-for="({ id, at }, index) in observations" :key="index">
                                <span class="category">
                                    <svg aria-hidden="true" viewBox="0 0 24 24"><path :d="icons[id]" /></svg>
                                    {{ STATIONS[id].label }}
                                </span>
                                <time :datetime="new Date(at).toISOString()">{{ observed_time.format(at) }}</time>
                            </li>
                        </ol>
                    </template>
                    <p v-else>No activity observed in this tab yet.</p>
                </template>
            </dialog>
            <dialog ref="dialog" aria-label="Full activity map" @close="full = false">
                <header><strong>Full activity map</strong><button type="button" @click="dialog?.close()">Close ×</button></header>
                <img v-if="source" ref="diagram" :src="source" :alt="`Activity map: ${map.label}`" />
                <p v-if="stale">Waiting for fresh session data</p>
                <label>Top categories
                    <select v-model="limit" @change="change_limit">
                        <option v-for="n of ACTIVITY_LIMITS" :key="n" :value="n">{{ n }}</option>
                    </select>
                </label>
                <p>Counts include all changes observed for this session in this tab. The current category stays visible below the cutoff.</p>
            </dialog>
        </div>
        <p v-else role="status">Waiting for fresh session data</p>
    </section>
</template>

<style scoped>
.activity-map {
    container-type: inline-size;
    min-width: 0;
    min-height: 0;
    overflow: auto;
    scrollbar-width: none;
    background: #2d3035;
    color: #eff2f6;
    font: 14px/1.45 system-ui, sans-serif;
}
.activity-map--compact { height: 100%; }
.breakdown {
    --accent: #c1c7cf;
    --line: #48505a;
    border: 1px solid var(--line);
    border-radius: 7px;
    min-width: 170px;
}
.breakdown[data-state="busy"] { --accent: #83ddff; }
.breakdown[data-state="attention"] { --accent: #ff9b88; }
.breakdown[data-state="done"] { --accent: #8dedc8; }
.breakdown[data-state="background"] { --accent: #b5baff; }
header, .context, .task, .category, .now, .signal, footer, .trail, .tools { display: flex; align-items: center; gap: 7px; }
header, footer { justify-content: space-between; flex-wrap: wrap; }
.meta { padding: 10px 12px 6px; color: #c1cad3; }
.name { flex: 1 1 130px; }
.name, code { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.name strong { color: #eff2f6; font-size: 15px; }
.gauge, .bar { background: #48515b; border-radius: 2px; height: 6px; overflow: hidden; }
.gauge { width: 54px; height: 5px; }
.gauge i, .bar i { display: block; height: 100%; background: #96a6b6; border-radius: inherit; }
.gauge i { background: #92d4b4; }
.gauge.high i { background: #e6b86a; }
.task { padding: 0 12px 10px; }
.task strong, .latest, li[aria-current] { color: var(--accent); font-weight: 650; }
.task strong { flex: none; }
.task strong::before { content: ''; display: inline-block; width: 8px; height: 8px; margin-right: 7px; border-radius: 50%; background: currentColor; }
code, .now, .count { font-family: var(--fui-mono); font-size: 14px; }
ul { list-style: none; padding: 5px; margin: 0; border-block: 1px solid var(--line); }
li {
    display: grid; align-items: center; grid-template-columns: 103px 1fr 56px 40px;
    gap: 6px; min-height: 30px; padding: 0 8px 0 6px;
    border-left: 3px solid transparent; border-radius: 2px;
}
li[aria-current] { background: color-mix(in srgb, currentColor 11%, transparent); border-color: currentColor; }
li[aria-current] .bar i { background: currentColor; }
.category svg { width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linejoin: round; stroke-linecap: round; }
.count { grid-column: 4; font-weight: 600; text-align: right; }
.now { justify-self: end; gap: 5px; }
.signal { height: 14px; gap: 2px; }
.signal i { width: 2px; height: 6px; background: currentColor; border-radius: 1px; animation: wave 1s ease-in-out infinite alternate; }
.signal i:nth-child(2) { height: 12px; animation-delay: -.6s; }
.signal i:last-child { height: 8px; animation-delay: -.25s; }
.entering { animation: enter .25s ease-out; }
@keyframes enter { from { transform: translateY(-5px); opacity: .25; } }
@keyframes wave { to { transform: scaleY(.45); } }
footer { padding: 6px 10px; gap: 3px 8px; }
.trail { color: #c6cfd8; flex-wrap: wrap; gap: 4px 7px; }
.tools { margin-left: auto; gap: 3px; }
button { color: #d4dee6; font: 600 14px system-ui; background: none; border: 0; border-radius: 5px; cursor: pointer; padding: 6px; }
button[aria-haspopup] { color: #a4f3d6; }
button:hover { background: #3e4851; }
button:focus-visible { outline: 2px solid #a4f3d6; }
dialog { width: min(820px, 96vw); padding: 14px; border: 1px solid #647581; border-radius: 8px; background: #262b30; color: inherit; }
dialog::backdrop { background: #0b0d11c9; }
dialog img { display: block; width: 100%; height: clamp(200px, 62dvh, 420px); margin: 10px 0; }
dialog.history { width: min(450px, 96vw); box-sizing: border-box; }
.history p { margin: 6px 0; color: #c1cad3; }
.history .name { font-weight: 600; color: var(--accent); }
.history ol { padding: 0; margin: 12px 0 0; max-height: 55dvh; overflow: auto; }
.history li { display: flex; flex-wrap: wrap; justify-content: space-between; padding: 6px; border: 0; border-top: 1px solid var(--line); }
.history time { font-variant-numeric: tabular-nums; color: #c1cad3; }
dialog select { margin-left: 6px; padding: 4px 8px; }
p { margin: 8px; }
@container (max-width: 420px) {
    li { grid-template-columns: 90px 1fr 48px 36px; gap: 4px; padding-inline: 4px; }
    .gauge { width: 35px; }
}
@container (max-width: 360px) {
    .gauge { display: none; }
}
@container (max-width: 270px) {
    .task { flex-wrap: wrap; }
    .signal, .category svg { display: none; }
    li { grid-template-columns: 60px 1fr 33px 36px; gap: 2px; }
    .meta, footer, .task { padding-inline: 6px; }
}
@media (pointer: coarse) { button { min-height: 44px; } }
</style>
