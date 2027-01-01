<script setup lang="ts">
/**
 * The agent canvas pane: frames the `agent-canvas` bridge plugin's page for the
 * focused session. Feature owner: `plugins/agent-canvas/README.md`.
 *
 * THIS PANE FETCHES NOTHING of the canvas. The page it frames polls its own bridge, and tells
 * the rack what it holds over `postMessage` (`kit.js` `hello`). That hello is
 * also the plugin's liveness signal — no hello within `HELLO_TIMEOUT_MS` reads
 * as "plugin not running", which is the structural gate: no plugin, no canvas,
 * and the pane says why rather than framing the bridge's 404 JSON.
 *
 * The grip on the pane's LEADING edge (top when under the list, left when a
 * column) resizes it; the window owns the size, clamps it and persists it.
 */
import { computed, defineAsyncComponent, h, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import ForYouCard from './ForYouCard.vue';
import LeadMerges from './LeadMerges.vue';
import type { LeadRun } from './lead-client.ts';
import { RACK_SWITCHES, use_rack_switches } from './use-feature-switch.ts';
import { MAP_BLOCKED, open_project_map, session_run } from './map-open.ts';
import AgentArtifactShelf from './AgentArtifactShelf.vue';
import CanvasResizableSection from './CanvasResizableSection.vue';
import CanvasDetailsRow from './CanvasDetailsRow.vue';
import { parse_canvas_artifacts, type CanvasArtifacts } from './canvas-artifacts.ts';
import type { OfficeAction, OfficeRack } from '../engine/terminal/agent-office-link.ts';
import type { RackSession } from '../engine/terminal/multi-terminal-layout.ts';
import { work_done_shown } from '../config/terminal-status-flags.ts';
import { is_service_row } from '../engine/terminal/service-sessions.ts';
import { set_office_enabled, useRackPrefs } from '../composables/useRackPrefs.ts';
import { PLANS_PAGE, PLAYBOOKS_PAGE, TRAINING_PAGE } from '../config/pages.ts';
import { PLAYBOOKS_WINDOW } from '../playbooks/run-address.ts';
import { show_laya_review } from '../laya-review/open.ts';
import {
    LEAD_DECISIONS_SLOT_ID,
    NEXT_STEP_SLOT_ID,
    PLAN_SLOT_ID,
    SETTINGS_REQUESTS_SLOT_ID,
    canvas_slot_id,
    parse_canvas_hello,
    type CanvasHello,
    type CanvasLayout,
} from './agent-canvas.ts';
import type { GripValue } from './rack-window-geometry.ts';

const ResultDigest = defineAsyncComponent(() => import('./ResultDigest.vue'));
const AgentActivityMap = defineAsyncComponent(() => import('./AgentActivityMap.vue'));
/** Its chunk is asked for late (`scene_on`), so it can be gone or refused by then: one more try, then a line that says so. The
 *  switch off and on again asks for it anew. */
const AgentOfficeView = defineAsyncComponent({
    loader: () => import('../agent-office/AgentOfficeView.vue'),
    onError: (_error, retry, fail, attempts) => (attempts < 2 ? setTimeout(retry, 1000) : fail()),
    errorComponent: () => h('p', { class: 'canvas__note', role: 'status' }, '3D VIEW DID NOT LOAD · switch it off and on to try again'),
});
/**
 * The office is this pane's one expensive section: its chunk carries three.js, and once mounted it
 * draws a WebGL frame on every animation frame for as long as it is on screen. `prefs.office` off
 * (the canvas toggle or settings page, per browser) therefore removes the SECTION, not just its pixels: the async
 * component above is never rendered, so the chunk is never requested, and no grip or empty band is
 * left because the section owns both. Flipping the switch in another tab mounts or unmounts it
 * here with no reload (`composables/useRackPrefs.ts`). The pop-out office window is unaffected:
 * opening it is its own decision.
 */
const prefs = useRackPrefs();
const office_on = computed(() => prefs.value.office);
/** The view itself, in its section. `scene_held` is the window's "not yet" while its terminal starts (`terminal-first.ts` owns
 *  why); the section is there at its full height meanwhile, so nothing moves when the view comes. The operator's own press, on
 *  3D view here or on Office in the tools (`expanded`), is never held. */
const scene_asked = ref(false);
const scene_on = computed(() => office_on.value && (!props.scene_held || scene_asked.value || props.expanded === true));
function toggle_office(): void {
    scene_asked.value = true;
    set_office_enabled(!office_on.value);
}
/** TRAINING: Laya's retrain and results, in its own window, beside this page on whatever origin served it
 *  (`config/pages.ts`). It finds the bridge the way every sibling page does (`rack-remote.ts` `resolve_page_bridge`). */
function open_training(): void {
    window.open(new URL(TRAINING_PAGE, window.location.href).href, 'tldrack-training');
}
/** PLANS: every plan the rack knows, with the buttons to write, convert and lead one, in its own window like
 *  TRAINING. Here and not in the session list: the list of plans is a place to go, not a row to watch. */
function open_plans(): void {
    window.open(new URL(PLANS_PAGE, window.location.href).href, 'tldrack-plans');
}
/** PLAYBOOKS: the procedures the operator repeats, in its own window like PLANS. */
function open_playbooks(): void {
    window.open(new URL(PLAYBOOKS_PAGE, window.location.href).href, PLAYBOOKS_WINDOW);
}
/** REVIEW: Laya's verdicts to grade, in the one REVIEW window the rack's LABEL buttons also use. The address, and why
 *  a window already open is not moved: owned by `laya-review/open.ts` — see the note there. A blocked popup is the one
 *  way a press fails, so the button says so until the next press. */
const review_blocked = ref(false);
function open_review(): void {
    review_blocked.value = show_laya_review() === 'blocked';
}

const props = defineProps<{
    quiet?: boolean;
    expanded?: boolean;
    /** The 3D view waits: `scene_on` below. */
    scene_held?: boolean;
    src: string | null;
    agent?: RackSession | null;
    lead_run?: LeadRun | null;
    for_you_rev?: string;
    rack: OfficeRack | null;
    stale?: boolean;
    session: string | null;
    layout: Exclude<CanvasLayout, 'off'>;
    /** This pane's size and its limits, for the grip to announce. The window owns all three. */
    grip: GripValue;
    /** The bridge origin the page is served from — the only origin whose
     *  messages are believed, alongside the source-window check. */
    bridge_origin: string;
}>();

const { playbooks_on, project_map_on } = inject(RACK_SWITCHES, () => use_rack_switches((path) => props.bridge_origin + path), true);
const map_blocked = ref(false);
const result_scope = computed(() => {
    const row = props.agent;
    if (!project_map_on.value || props.stale || !row || row.session !== props.session || is_service_row(row)) return null;
    const run = session_run(row);
    const ended = row.lead?.last_run && !row.lead.run;
    if (!ended && (!work_done_shown(row.state, !!row.work_done, !row.live) || row.open_work || row.stop_failure || row.asks_settings))
        return null;
    return row.lineage || run ? JSON.stringify([row.session, row.lineage?.id, run, row.repo, row.cwd, props.bridge_origin]) : null;
});
const reading = ref(false);
watch(result_scope, () => (reading.value = false));

const emit = defineEmits<{
    (event: 'focus'): void;
    (event: 'select', session: string): void;
    (event: 'find', session: string, text: string): void;
    /** A verb from the office's right-click menu (`agent-office/office-menu.ts`). */
    (event: 'office_action', action: OfficeAction, session: string): void;
    /** A REPO press: the request's JSON, which the rack's owner parses (`agent-rack/repo-owner.ts`). */
    (event: 'office_repo', value: string): void;
    /** A drag or nudge: the size the operator is asking for, in CSS px; null = reset. */
    (event: 'resize', wanted_px: number | null): void;
    (event: 'dragging', active: boolean): void;
}>();

/** How long a framed page has to say hello before the pane calls it offline.
 *  The page polls once a second and says hello on its first answer. */
const HELLO_TIMEOUT_MS = 4000;
/** While offline, try the page again this often — a plugin enabled by a bridge
 *  restart then appears without anyone touching the rack. */
const OFFLINE_RETRY_MS = 15000;

const frame = ref<HTMLIFrameElement | null>(null);
const pane = ref<HTMLElement | null>(null);
const hello = ref<CanvasHello | null>(null);
const artifact_shelf = ref<CanvasArtifacts | null>(null);
const artifacts_visible = computed(() => !!artifact_shelf.value?.artifacts.length || !!artifact_shelf.value?.error);
const offline = ref(false);
/** Bumped to remount the iframe for a retry. */
const attempt = ref(0);
const dragging = ref(false);
const map_open = ref(true);
try {
    map_open.value = localStorage.getItem('tldrack:activity-map') !== 'off';
} catch {
    /* default */
}
const map_available = computed(() => props.agent?.live && !is_service_row(props.agent));
const map_visible = computed(() => !!(map_open.value && map_available.value && props.agent));
const document_visible = computed(
    () => !props.src || offline.value || !hello.value || hello.value.has_content || artifact_shelf.value === null
);
function toggle_map(): void {
    map_open.value = !map_open.value;
    try {
        localStorage.setItem('tldrack:activity-map', map_open.value ? 'on' : 'off');
    } catch {
        /* session only */
    }
}

let hello_timer: ReturnType<typeof setTimeout> | null = null;
let retry_timer: ReturnType<typeof setTimeout> | null = null;

function clear_timers(): void {
    if (hello_timer) clearTimeout(hello_timer);
    if (retry_timer) clearTimeout(retry_timer);
    hello_timer = retry_timer = null;
}

function arm(): void {
    clear_timers();
    hello.value = null;
    artifact_shelf.value = null;
    offline.value = false;
    if (!props.src) return;
    hello_timer = setTimeout(() => {
        offline.value = true;
        retry_timer = setTimeout(() => {
            attempt.value += 1;
            arm();
        }, OFFLINE_RETRY_MS);
    }, HELLO_TIMEOUT_MS);
}

watch(() => props.src, arm);

function on_message(event: MessageEvent): void {
    if (!frame.value || event.source !== frame.value.contentWindow) return;
    if (event.origin !== props.bridge_origin.replace(/\/+$/, '')) return;
    const parsed = parse_canvas_hello(event.data);
    if (!parsed || parsed.session !== props.session) return;
    hello.value = parsed;
    artifact_shelf.value = parse_canvas_artifacts(event.data.shelf);
    frame.value.contentWindow?.postMessage(
        {
            type: 'tldrack-canvas-artifacts',
            session: props.session,
            external: artifact_shelf.value !== null,
        },
        event.origin
    );
    if (hello_timer) {
        clearTimeout(hello_timer);
        hello_timer = null;
    }
    offline.value = false;
}

onMounted(() => {
    window.addEventListener('message', on_message);
    arm();
});
onBeforeUnmount(() => {
    window.removeEventListener('message', on_message);
    clear_timers();
});

const question = computed<string | null>(() => hello.value?.question ?? null);
const horizontal = computed<boolean>(() => props.layout === 'under');

function section_dragging(active: boolean): void {
    dragging.value = active;
    emit('dragging', active);
}

// ── the grip ────────────────────────────────────────────────────────────────
function wanted_from(event: PointerEvent): number | null {
    const box = pane.value?.getBoundingClientRect();
    if (!box) return null;
    return horizontal.value ? box.bottom - event.clientY : box.right - event.clientX;
}
function on_grip_down(event: PointerEvent): void {
    dragging.value = true;
    emit('dragging', true);
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    event.preventDefault();
}
function on_grip_move(event: PointerEvent): void {
    if (!dragging.value) return;
    const wanted = wanted_from(event);
    if (wanted !== null) emit('resize', wanted);
}
function on_grip_up(event: PointerEvent): void {
    if (!dragging.value) return;
    dragging.value = false;
    emit('dragging', false);
    const grip = event.currentTarget as HTMLElement;
    if (grip.hasPointerCapture(event.pointerId)) grip.releasePointerCapture(event.pointerId);
}
/** Keyboard twin of the drag — a pointer gesture is never the sole trigger. */
function nudge(delta: number): void {
    const box = pane.value?.getBoundingClientRect();
    if (!box) return;
    emit('resize', (horizontal.value ? box.height : box.width) + delta);
}
</script>

<template>
    <section ref="pane" class="canvas" :class="[`canvas--${layout}`, { 'canvas--dragging': dragging }]" aria-label="Agent canvas">
        <div
            v-if="!expanded"
            class="canvas__grip"
            role="separator"
            :aria-orientation="horizontal ? 'horizontal' : 'vertical'"
            aria-label="Resize the canvas"
            :aria-valuenow="grip.now"
            :aria-valuemin="grip.min"
            :aria-valuemax="grip.max"
            :aria-valuetext="`${grip.now} pixels`"
            tabindex="0"
            title="Drag to resize · double-click to reset"
            @pointerdown="on_grip_down"
            @pointermove="on_grip_move"
            @pointerup="on_grip_up"
            @pointercancel="on_grip_up"
            @dblclick="emit('resize', null)"
            @keydown.up.prevent="horizontal && nudge(16)"
            @keydown.down.prevent="horizontal && nudge(-16)"
            @keydown.left.prevent="!horizontal && nudge(16)"
            @keydown.right.prevent="!horizontal && nudge(-16)"
        ></div>
        <div
            class="canvas__content"
            tabindex="0"
            :aria-label="office_on ? '3D office, artifacts, activity map and canvas content' : 'Artifacts, activity map and canvas content'"
        >
            <span v-if="question" class="fui-tag fui-tag--warn canvas__ask" :title="`The agent is asking: ${question}`">
                🙋 {{ question }}
            </span>
            <div class="canvas__office" :class="{ 'canvas__office--on': office_on }">
                <div class="canvas__tools" role="group" aria-label="View controls">
                    <!-- Always in the row, so the buttons beside it never shift: with no live agent open it is off and says why. -->
                    <button
                        class="fui-control canvas__view-toggle"
                        type="button"
                        :disabled="!map_available"
                        :aria-pressed="map_open"
                        :title="
                            !map_available
                                ? 'The activity map is one live agent’s: open one in the list to see it'
                                : office_on
                                  ? 'Show or hide the compact activity map below the 3D office'
                                  : 'Show or hide the compact activity map'
                        "
                        @click="toggle_map"
                    >
                        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 5l6-3 6 3 6-3v17l-6 3-6-3-6 3zM9 2v17M15 5v17" /></svg>
                        MAP
                    </button>
                    <button
                        class="fui-control canvas__view-toggle"
                        type="button"
                        :aria-pressed="office_on"
                        :title="office_on ? 'Hide the 3D office' : 'Show the 3D office'"
                        @click="toggle_office"
                    >
                        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M12 2l9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10" /></svg>
                        3D view
                    </button>
                    <button
                        class="fui-control canvas__view-toggle"
                        type="button"
                        title="Laya training: start a retrain, watch it, and read any model's results (opens a window)"
                        @click="open_training"
                    >
                        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 3v18h18M6 15l5-6 4 3 6-8" /></svg>
                        TRAINING
                    </button>
                    <button
                        class="fui-control canvas__view-toggle"
                        type="button"
                        title="Plans: every plan the rack knows. Open one, start a coordinator on it, or ask a session to write or convert one (opens a window)"
                        @click="open_plans"
                    >
                        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M9 4H5v17h14V4h-4M9 2h6v5H9zM9 12h6M9 16h4" /></svg>
                        PLANS
                    </button>
                    <button
                        v-if="project_map_on"
                        class="fui-control canvas__view-toggle"
                        type="button"
                        title="Open the project map in a separate window"
                        @click.stop="map_blocked = !open_project_map($event, session_run(agent))"
                    >
                        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M14 3h7v7M21 3 10 14M10 5H4v15h15v-6" /></svg>
                        PROJECT MAP
                    </button>
                    <button
                        v-if="playbooks_on"
                        class="fui-control canvas__view-toggle"
                        type="button"
                        title="Playbooks: the procedures you repeat (opens a window)"
                        @click="open_playbooks"
                    >
                        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 4h8v6H3zM13 14h8v6h-8zM7 10v7h6" /></svg>
                        PLAYBOOKS
                    </button>
                    <button
                        class="fui-control canvas__view-toggle"
                        type="button"
                        :title="
                            review_blocked
                                ? 'The browser blocked the REVIEW window: allow popups for this page, then press again'
                                : 'Laya review: grade the local model’s verdicts. Brings an open REVIEW window forward where it stands (opens a window)'
                        "
                        @click="open_review"
                    >
                        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0zM8 12l3 3 5-6" /></svg>
                        REVIEW
                    </button>
                </div>
                <p v-if="project_map_on && map_blocked" class="canvas__note" role="alert">{{ MAP_BLOCKED }}</p>
                <CanvasResizableSection
                    v-if="office_on"
                    section="office"
                    label="3D office"
                    default_height="clamp(360px, 100cqw, 720px)"
                    @dragging="section_dragging"
                >
                    <AgentOfficeView
                        v-if="scene_on"
                        compact
                        :quiet="quiet"
                        @focus="emit('focus')"
                        embedded
                        :rack="rack"
                        :stale="stale"
                        @select="emit('select', $event)"
                        @action="(action, session) => emit('office_action', action, session)"
                        @repo="(value: string) => emit('office_repo', value)"
                    />
                </CanvasResizableSection>
            </div>
            <!-- A waiting decision belongs above the pooled checklist. Empty Teleport slots take no space. -->
            <div :id="canvas_slot_id(SETTINGS_REQUESTS_SLOT_ID, layout)" class="canvas__next" />
            <div :id="canvas_slot_id(LEAD_DECISIONS_SLOT_ID, layout)" class="canvas__next" />
            <ForYouCard
                v-if="for_you_rev"
                :revision="for_you_rev"
                :origin="bridge_origin"
                :rack="rack"
                :stale="stale"
                @select="emit('select', $event)"
                @dragging="section_dragging"
                @find="(session, text) => emit('find', session, text)"
            />
            <div v-if="result_scope && agent" class="canvas__next">
                <button class="fui-control canvas__view-toggle" type="button" :aria-expanded="reading" @click="reading = !reading">
                    {{ reading ? '▾' : '▸' }} Result digest
                </button>
                <ResultDigest v-if="reading" :key="result_scope" :lineage="agent.lineage?.id" :run="session_run(agent)" />
            </div>
            <LeadMerges v-if="lead_run" :key="lead_run.id" :run="lead_run" @dragging="section_dragging" />
            <CanvasResizableSection
                v-show="artifacts_visible || map_visible"
                section="details"
                label="Artifacts and activity map"
                :default_height="map_visible ? 'auto' : 'clamp(280px, 75cqw, 420px)'"
                @dragging="section_dragging"
            >
                <CanvasDetailsRow :map_visible="map_visible" :artifacts_visible="artifacts_visible" @dragging="section_dragging">
                    <template #map><AgentActivityMap v-if="map_visible && agent" compact :agent="agent" :stale="stale" /></template>
                    <template #artifacts>
                        <AgentArtifactShelf
                            v-if="artifacts_visible && artifact_shelf"
                            :shelf="artifact_shelf"
                            :bridge_origin="bridge_origin"
                        />
                    </template>
                </CanvasDetailsRow>
            </CanvasResizableSection>
            <div :id="canvas_slot_id(PLAN_SLOT_ID, layout)" class="canvas__next" />
            <div :id="canvas_slot_id(NEXT_STEP_SLOT_ID, layout)" class="canvas__next" />
            <CanvasResizableSection
                v-show="document_visible"
                section="document"
                label="Canvas content"
                default_height="clamp(240px, 70cqw, 480px)"
                @dragging="section_dragging"
            >
                <p v-if="!src" class="canvas__note">NO AGENT FOCUSED</p>
                <p
                    v-else-if="offline"
                    class="canvas__note"
                    title="Add plugins/agent-canvas to ~/.config/tldrack/plugins.json, then restart the bridge"
                >
                    CANVAS OFFLINE · <span class="canvas__why">agent-canvas plugin not answering</span>
                </p>
                <iframe
                    v-if="src"
                    v-show="!offline"
                    :key="`${src}#${attempt}`"
                    ref="frame"
                    class="canvas__frame"
                    title="Agent canvas"
                    sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-downloads"
                    referrerpolicy="origin"
                    :src="src"
                />
            </CanvasResizableSection>
        </div>
    </section>
</template>

<style scoped>
/* Flush cell: no `.fui-panel`, whose drop shadow would smear onto the terminal. */
.canvas {
    position: relative;
    display: flex;
    flex-direction: column;
    min-height: 0;
    min-width: 0;
    background: var(--rack-surface);
    font-size: 12px;
}
.canvas--under {
    border-top: 1px solid rgba(147, 255, 212, 0.18);
}
.canvas--column {
    border-left: 1px solid rgba(147, 255, 212, 0.18);
}

.canvas__office {
    position: relative;
}
.canvas__tools {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    padding: 6px 8px;
}
.canvas__view-toggle {
    flex: none;
    min-height: 32px;
    pointer-events: auto;
    text-transform: uppercase;
}
.canvas__view-toggle svg {
    width: 15px;
    height: 15px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-linejoin: round;
}
.canvas__view-toggle[aria-pressed='true']:enabled {
    --fui-edge: var(--color-accent-green);
    color: var(--fui-edge);
}
.canvas__view-toggle:disabled {
    opacity: 0.5;
    cursor: not-allowed;
}
@container (max-width: 490px) {
    .canvas__tools {
        gap: 4px;
    }
    .canvas__view-toggle {
        padding-inline: 5px;
        gap: 4px;
        font-size: 11px;
        letter-spacing: 0.035em;
    }
}
@media (pointer: coarse) {
    .canvas__view-toggle {
        min-height: 44px;
    }
}
.canvas__ask {
    display: block;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
/* No `:empty` styling: Teleport keeps its own (empty) anchor text nodes in the target, so the slot
   is never `:empty` even with no card. The card carries its own edge and fill.

   Decision text grows with the canvas width, from 16px in the sidebar to 18px in a wide pane. */
.canvas__next {
    --canvas-card-font: clamp(16px, 12px + 1cqw, 18px);
    flex: 0 0 auto;
    min-width: 0;
}
/* The cards and views share a strip; the framed reader keeps its document scroll and dialogs. */
.canvas__content {
    flex: 1 1 auto;
    min-height: 0;
    min-width: 0;
    overflow: auto;
    scrollbar-width: none;
    container-type: inline-size;
}
.canvas__content::-webkit-scrollbar {
    display: none;
}
.canvas__frame {
    display: block;
    width: 100%;
    height: 100%;
    border: 0;
    background: var(--rack-surface);
}
.canvas--dragging :deep(iframe),
.canvas--dragging :deep(canvas) {
    pointer-events: none;
}
.canvas__note {
    margin: auto;
    padding: 12px;
    text-align: center;
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-size: 0.72rem;
    letter-spacing: 0.12em;
    color: rgba(150, 195, 175, 0.85);
}
.canvas__why {
    text-transform: none;
    letter-spacing: 0;
    font-family: inherit;
}

/* The grip: a 9 px hit target over the leading edge, painted as a 1 px line —
   the same treatment as `.rack-window__grip`. */
.canvas__grip {
    position: absolute;
    z-index: 2;
    touch-action: none;
}
.canvas--under .canvas__grip {
    left: 0;
    right: 0;
    top: -4px;
    height: 9px;
    cursor: row-resize;
}
.canvas--column .canvas__grip {
    top: 0;
    bottom: 0;
    left: -4px;
    width: 9px;
    cursor: col-resize;
}
.canvas__grip::after {
    content: '';
    position: absolute;
    background: transparent;
    transition: background 120ms ease;
}
.canvas--under .canvas__grip::after {
    inset: 4px 0;
}
.canvas--column .canvas__grip::after {
    inset: 0 4px;
}
.canvas__grip:hover::after,
.canvas__grip:focus-visible::after,
.canvas--dragging .canvas__grip::after {
    background: rgba(147, 255, 212, 0.55);
}
.canvas__grip:focus-visible {
    outline: none;
}
</style>
