<script setup lang="ts">
/**
 * The board: every playbook of the bridge, the one that is shown as steps and lines, and its run while there is one. What is
 * read, how an edit is saved, and how RUN and STOP are sent: owned by `playbooks-client.ts` — see the note there.
 *
 * A run is drawn on the board it was started from, and nothing can be edited while it is there. A press on one of its steps
 * opens that step's session on the rack: owned by `agent-rack/rack-focus-ask.ts` — see the note there.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import { VueFlow, useVueFlow, MarkerType, type NodeDragEvent } from '@vue-flow/core';
import '@vue-flow/core/dist/style.css';
import { PLAYBOOK_TITLE_MAX, type PlaybookPosition } from '@tldrack/schemas/playbooks';
import { show_on_rack } from '../agent-rack/rack-focus-ask.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { local_event_source } from '../engine/terminal/local-network-gate.ts';
import PlaybookList from './PlaybookList.vue';
import PlaybookStep from './PlaybookStep.vue';
import RunBar from './RunBar.vue';
import RunStepPanel from './RunStepPanel.vue';
import { attention, room_below } from './run-view.ts';
import StepPanel from './StepPanel.vue';
import { add_step, change_step, connect, remove, rename, to_board, undo, type Editor } from './board-model.ts';
import { create_playbooks_desk, desk_problem } from './playbooks-client.ts';
import { take_addressed_run } from './run-address.ts';

const base_url = (path: string): string => `${bridge_origin()}${path}`;
const desk = create_playbooks_desk({
    base_url,
    on_change: () => (view.value = desk.view()),
    visible: () => !document.hidden,
    // The page takes the board away when the switch goes off.
    enabled: () => true,
    on_failure: () => {},
    events: (on_event) => {
        const stream = local_event_source(base_url('/events'));
        stream?.addEventListener('snapshot', on_event);
        return stream && (() => stream.close());
    },
});
const view = shallowRef(desk.view());
const current = computed(() => view.value.shown);
const run = computed(() => current.value?.run ?? null);
const editor = computed(() => current.value?.editor ?? null);
const body = computed(() => run.value?.body ?? editor.value?.body ?? null);
const locked = computed(() => !!run.value || !!current.value?.acting || !editor.value);
const steps = computed(() => body.value?.steps ?? []);
const progress = computed(() => new Map(run.value?.steps.map((one) => [one.step, one])));
const trouble = computed(() => desk_problem(view.value));
const picked = ref<string>();
const room = computed(() => new Map(steps.value.map((item) => [item.id, room_below(item, steps.value)])));
const step = computed(() => steps.value.find((item) => item.id === picked.value));
const selected = computed(() => progress.value.get(picked.value ?? ''));
const error = ref('');
const graph = computed(() => (body.value ? to_board(body.value) : { nodes: [], edges: [] }));
const line = computed(() => graph.value.edges.find((edge) => edge.id === picked.value));
const title = (id: string) => steps.value.find((item) => item.id === id)?.title ?? id;
const edges = computed(() =>
    graph.value.edges.map((edge) => ({
        ...edge,
        markerEnd: MarkerType.ArrowClosed,
        ariaLabel: title(edge.source) + ' before ' + title(edge.target),
        class: picked.value === edge.id ? 'picked' : '',
        // The SVG group needs lowercase tabindex. Vue Flow's tabIndex alone leaves it out of the tab order.
        domAttributes: { 'data-line': edge.id, tabindex: 0, 'aria-keyshortcuts': 'Delete' },
    }))
);
const { fitView, zoomIn, zoomOut, zoomTo, viewport, project } = useVueFlow();
const dots = computed(() => ({
    backgroundPosition: `${viewport.value.x}px ${viewport.value.y}px`,
    backgroundSize: `${18 * viewport.value.zoom}px ${18 * viewport.value.zoom}px`,
}));
const fit = () => fitView({ padding: '32px', maxZoom: 1 });
let needs_fit = true;

function initialized() {
    if (needs_fit) void fit();
    needs_fit = false;
}

function select(id: string) {
    said.value = '';
    picked.value = id;
    error.value = '';
}

function visit(id: string) {
    select(id);
    void fitView({ nodes: [id], maxZoom: 1, padding: '32px' });
}

// Another playbook, or its run: start at the step that waits for the operator.
watch([() => current.value?.key, () => body.value === null, () => run.value?.id], () => {
    said.value = '';
    const asks = attention(run.value?.steps ?? []).next;
    if (asks || !steps.value.some(({ id }) => id === picked.value)) select(asks ?? steps.value[0]?.id ?? '');
    needs_fit = true;
    void nextTick(fit);
});

/** What came of the last press on a step of a run, or on a session's mark on the rack. */
const said = ref('');
const SAID = {
    shown: (name: string) => `${name} is open on the rack.`,
    opened: () => '',
    gone: (name: string) => `${name} is not on the rack any more.`,
    blocked: (name: string) => `Your browser blocked the rack's window. Allow it for this page, or open ${name} on the rack.`,
};
async function press_step(id: string) {
    select(id);
    const owner = run.value?.id;
    const name = progress.value.get(id)?.session?.name;
    if (!name) return;
    const answer = await show_on_rack(name, { base_url });
    if (owner === run.value?.id && picked.value === id) said.value = SAID[answer](name);
}

/** The rack sent this page to a run: owned by `run-address.ts` — see the note there. */
async function go_to_run() {
    const run = take_addressed_run();
    if (run === null) return;
    said.value = '';
    said.value = (await desk.show_run(run)) ?? '';
}

const change = (next: Editor) => {
    if (current.value) desk.edit(current.value.key, next);
};
function apply(result: Editor | string) {
    if (typeof result === 'string') {
        error.value = result;
        return false;
    }
    change(result);
    error.value = '';
    return true;
}

/** The title as it is typed: owned by `StepPanel.vue` `title` — see the note there. */
const title_text = ref('');
watch(
    () => editor.value?.body.title ?? '',
    (saved) => {
        if (title_text.value.trim() !== saved) title_text.value = saved;
    },
    { immediate: true }
);
function type_title() {
    const text = title_text.value.trim();
    if (text && editor.value && text !== editor.value.body.title) change(rename(editor.value, text));
}

function add(directory: string | null, position?: PlaybookPosition) {
    if (locked.value || !editor.value || !apply(add_step(editor.value, directory, position))) return;
    select(steps.value.at(-1)?.id ?? '');
    needs_fit = !position;
}

function drop(event: DragEvent) {
    const value = event.dataTransfer?.getData('application/x-playbook-step');
    if (!value || (value !== 'you' && !view.value.directories.includes(value))) return;
    const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
    const point = project({ x: event.clientX - rect.left, y: event.clientY - rect.top });
    add(value === 'you' ? null : value, { x: point.x - 120, y: point.y - 48 });
}

function move({ node }: NodeDragEvent) {
    const original = steps.value.find((item) => item.id === node.id);
    if (!original || locked.value || !editor.value) return;
    apply(change_step(editor.value, { ...original, position: node.position }));
    select(node.id);
}

function link(source: string, target: string) {
    if (!locked.value && editor.value && apply(connect(editor.value, source, target))) select(target);
}

function erase() {
    if (!picked.value || locked.value || !editor.value) return;
    apply(remove(editor.value, picked.value));
    select('');
}

function restore() {
    if (locked.value || !editor.value?.previous) return;
    apply(undo(editor.value));
    if (!step.value && !line.value) select('');
}

function shortcut(event: KeyboardEvent) {
    if (locked.value || !(event.target instanceof Element) || event.target.matches('input, textarea, select')) return;
    const focused = event.target.getAttribute('data-line');
    if (event.key === 'Delete' || event.key === 'Backspace') {
        if (focused) select(focused);
        erase();
    } else if (focused && (event.key === 'Enter' || event.key === ' ')) select(focused);
    else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') restore();
    else return;
    event.preventDefault();
}

// Delete can remove the focused step or line. Its following Undo then arrives on the document body.
window.addEventListener('keydown', shortcut);

const now = ref(Date.now() / 1000);
const clock = window.setInterval(() => {
    if (run.value?.state === 'open') now.value = Date.now() / 1000;
}, 1000);
watch(run, () => (now.value = Date.now() / 1000));

/** Nothing is read while nobody looks, and what was typed goes out before the page does. */
function looked_at() {
    if (document.hidden) desk.save_now();
    desk.refresh();
}
function leaving(event: BeforeUnloadEvent) {
    if (!desk.unsaved()) return;
    desk.save_now();
    event.preventDefault();
}
onMounted(() => {
    void go_to_run();
    window.addEventListener('hashchange', go_to_run);
    document.addEventListener('visibilitychange', looked_at);
    window.addEventListener('beforeunload', leaving);
});
onBeforeUnmount(() => {
    window.removeEventListener('keydown', shortcut);
    window.removeEventListener('hashchange', go_to_run);
    document.removeEventListener('visibilitychange', looked_at);
    window.removeEventListener('beforeunload', leaving);
    window.clearInterval(clock);
    desk.dispose();
});

const SAVE_WORDS = { saved: 'Saved', waiting: 'Saving…', saving: 'Saving…', failed: 'Not saved', conflict: 'Not saved' };
const conflict = computed(() => (current.value?.save.status === 'conflict' ? current.value.save : null));
const save_error = computed(() => (current.value?.save.status === 'failed' ? current.value.save.error : ''));
const date = (seconds: number) => new Date(seconds * 1000).toLocaleString();
</script>

<template>
    <div class="workspace">
        <PlaybookList
            :books="view.books"
            :shown="current"
            :directories="view.directories"
            @select="desk.show"
            @add="add"
            @blank="desk.blank"
        />
        <section aria-label="Playbook board">
            <div class="bar">
                <template v-if="current && body">
                    <strong v-if="locked">{{ body.title }}</strong>
                    <input
                        v-else
                        v-model="title_text"
                        class="title"
                        aria-label="Playbook title"
                        :maxlength="PLAYBOOK_TITLE_MAX"
                        @input="type_title"
                        @change="title_text = body.title"
                    />
                    <template v-if="!run">
                        <span class="saved" :class="current.save.status" role="status">{{ SAVE_WORDS[current.save.status] }}</span>
                        <button v-if="save_error" class="board-btn" @click="desk.save_now(current.key)">Retry</button>
                        <button class="board-btn" :disabled="!picked || locked" @click="erase">Delete</button>
                        <button class="board-btn" :disabled="!editor?.previous || locked" @click="restore">Undo</button>
                    </template>
                    <RunBar
                        :book="current"
                        :now="now"
                        :picked="picked"
                        @select="visit"
                        @close="desk.close_sessions(current.key)"
                        @start="desk.start(current.key)"
                        @stop="desk.stop(current.key)"
                        @leave="desk.leave_run(current.key)"
                        @note="desk.note(current.key, $event)"
                    />
                </template>
                <p v-if="save_error" class="wide" role="alert">{{ save_error }} What you wrote is still here.</p>
                <div v-if="conflict" class="wide" role="alert">
                    <p>This playbook was also changed somewhere else. Which one do you want to keep?</p>
                    <button class="board-btn" @click="desk.keep(current!.key, 'mine')">Keep mine, from {{ date(conflict.mine_at) }}</button>
                    <button class="board-btn" @click="desk.keep(current!.key, 'theirs')">
                        Keep the other, from {{ date(conflict.theirs.updated_at) }}
                    </button>
                </div>
                <p v-if="trouble" class="wide" role="alert">{{ trouble }}</p>
            </div>
            <div class="ground" :style="dots" @dragover.prevent @drop.prevent="drop">
                <VueFlow
                    :nodes="graph.nodes"
                    :edges="edges"
                    :delete-key-code="null"
                    :nodes-draggable="!locked"
                    :nodes-connectable="!locked"
                    :elements-selectable="false"
                    :nodes-focusable="false"
                    :min-zoom="0.1"
                    :max-zoom="2"
                    @nodes-initialized="initialized"
                    @node-drag-stop="move"
                    @connect="link($event.source, $event.target)"
                    @edge-click="select($event.edge.id)"
                    @pane-click="select('')"
                >
                    <template #node-step="{ id, data }">
                        <PlaybookStep
                            :step="data"
                            :picked="id === picked"
                            :progress="progress.get(id)"
                            :now="run?.ended_at ?? now"
                            :room="room.get(id) ?? 0"
                            :busy="!!current?.acting"
                            @select="press_step(id)"
                            @done="current && desk.act(current.key, id, 'done')"
                        />
                    </template>
                </VueFlow>
                <p v-if="view.listed && !view.books.length" class="empty">No playbooks yet. Press + New to make one.</p>
                <p v-else-if="editor && !steps.length" class="empty">Drag a directory here to add your first step.</p>
                <p v-if="error" class="error" role="alert">{{ error }}</p>
                <p v-else-if="said" class="error" role="status">{{ said }}</p>
            </div>
            <div class="bar foot">
                <span>{{ run ? 'Layout locked' : 'Drag between dots to connect steps.' }}</span>
                <button class="board-btn" aria-label="Zoom out" @click="zoomOut()">−</button>
                <button class="board-btn" :aria-label="Math.round(viewport.zoom * 100) + '% · Reset zoom'" @click="zoomTo(1)">
                    {{ Math.round(viewport.zoom * 100) }}%
                </button>
                <button class="board-btn" aria-label="Zoom in" @click="zoomIn()">+</button>
                <button class="board-btn" @click="fit()">Fit</button>
            </div>
        </section>
        <RunStepPanel
            v-if="run && current && step && selected"
            :key="run.id + '/' + step.id"
            class="details"
            :step="step"
            :progress="selected"
            :now="run.ended_at ?? now"
            :open="run.state === 'open'"
            :busy="!!current.acting"
            @act="(action, text) => desk.act(current!.key, step!.id, action, text)"
            @visit="press_step(step.id)"
        />
        <StepPanel
            v-else-if="!run && step && current"
            :key="current.key + '/' + step.id"
            class="details"
            :step="step"
            :steps="steps"
            :directories="view.directories"
            :offered="step.kind === 'agent' ? view.skills.get(step.directory) : undefined"
            @look_up="desk.look_up"
            @change="(next, typing) => editor && apply(change_step(editor, next, typing))"
            @after="(source, checked) => (checked ? link(source, picked!) : editor && apply(remove(editor, source + '/' + picked)))"
        />
        <aside v-else class="details">
            <h2>{{ picked ? 'Connection' : 'Step details' }}</h2>
            <p v-if="line">{{ title(line.source) }} → {{ title(line.target) }}</p>
            <p v-else>Pick a step on the board to see its details.</p>
        </aside>
    </div>
</template>

<style scoped>
.workspace {
    display: grid;
    grid-template-columns: clamp(210px, 18vw, 270px) minmax(0, 1fr) clamp(260px, 22vw, 360px);
    height: 100%;
    background: var(--paper);
}
.workspace :deep(aside) {
    overflow: auto;
}
.workspace :deep(h2) {
    font: 600 12px var(--fui-mono);
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: 0.1em;
}
.details :deep(h2),
.details h2 {
    margin: 0;
}
.details {
    padding: 20px;
    border-left: 1px solid var(--line);
}
section {
    min-width: 0;
    grid-template-columns: minmax(0, 1fr);
    overflow-wrap: anywhere;
    display: grid;
    grid-template-rows: auto minmax(0, 1fr) auto;
}
.bar {
    position: relative;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    padding: 12px 16px;
    border-bottom: 1px solid var(--line);
}
.bar strong {
    font-size: 16px;
    margin-right: auto;
}
.title {
    flex: 1 1 160px;
    min-width: 0;
    margin: 0 auto 0 -7px;
    padding: 4px 6px;
    font-family: inherit;
    font-size: 16px;
    font-weight: 700;
    color: inherit;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
}
.title:hover,
.title:focus {
    border-color: var(--line);
}
.saved {
    color: var(--muted);
    font-size: 13px;
}
.failed,
.conflict,
.wide {
    color: var(--warn);
}
.wide {
    flex-basis: 100%;
    margin: 4px 0 0;
}
.wide p {
    margin: 0 0 8px;
}
.wide button {
    margin-right: 8px;
}
.bar button {
    padding: 7px 10px;
}
.foot {
    border-top: 1px solid var(--line);
    border-bottom: none;
}
.foot span {
    margin-right: auto;
    color: var(--muted);
    font-size: 13px;
}
.ground {
    position: relative;
    background-color: var(--ground);
    background-image: radial-gradient(circle 1.25px, var(--line) 90%, transparent);
}
.ground p {
    position: absolute;
    left: 50%;
    transform: translateX(-50%);
    text-align: center;
    pointer-events: none;
}
.empty {
    top: 40%;
    color: var(--muted);
}
.ground .error {
    bottom: 6px;
    background: var(--paper);
    color: var(--warn);
    padding: 12px;
    border: 1px solid;
    border-radius: 4px;
}
.ground :deep(.vue-flow__handle) {
    width: 12px;
    height: 12px;
    border-radius: 50%;
    background: var(--paper);
    border: 2px solid var(--accent);
}
.ground :deep(.vue-flow__handle-right),
.ground :deep(.vue-flow__handle:hover) {
    background: var(--accent);
    box-shadow: 0 0 0 2px var(--paper);
}
.ground :deep(.vue-flow__edge-path),
.ground :deep(.vue-flow__connection-path) {
    stroke: var(--muted);
    stroke-width: 2;
}
.ground :deep(.vue-flow__edge:is(.picked, :hover, :focus) .vue-flow__edge-path) {
    stroke: var(--accent);
    stroke-width: 4;
}
.ground :deep(marker polyline) {
    fill: var(--muted);
    stroke: var(--muted);
}
@media (max-width: 950px) {
    .workspace {
        grid-template-columns: 215px minmax(0, 1fr);
        grid-template-rows: minmax(510px, 70vh) auto;
        height: auto;
    }
    .details {
        grid-column: 1/-1;
        border-top: 1px solid var(--line);
    }
}
@media (max-width: 620px) {
    .workspace {
        display: flex;
        flex-direction: column;
    }
    section {
        height: 540px;
        order: -1;
    }
}
</style>
