<script setup lang="ts">
import { computed, ref, nextTick, onBeforeUnmount } from 'vue';
import { VueFlow, useVueFlow, MarkerType, type NodeDragEvent } from '@vue-flow/core';
import '@vue-flow/core/dist/style.css';
import { PLAYBOOK_FORMAT, type PlaybookPosition } from '@tldrack/schemas/playbooks';
import PlaybookList from './PlaybookList.vue';
import PlaybookStep from './PlaybookStep.vue';
import StepPanel from './StepPanel.vue';
import { add_step, change_step, connect, open_book, remove, to_board, undo, type Book, type Editor } from './board-model.ts';

const props = defineProps<{ books: Book[]; directories: string[] }>();
const editors = ref(props.books.map(open_book));
const active = ref(0);
const current = computed(() => editors.value[active.value]);
const steps = computed(() => current.value.body.steps);
const picked = ref(steps.value[0]?.id);
const step = computed(() => steps.value.find((item) => item.id === picked.value));
const error = ref('');
const graph = computed(() => to_board(current.value.body));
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
    picked.value = id;
    error.value = '';
}

function switch_book(index: number) {
    active.value = index;
    const run = current.value.run;
    select(steps.value.find((item) => run?.[item.id].needs === 'asks')?.id ?? steps.value[0]?.id ?? '');
    needs_fit = true;
    void nextTick(fit);
}

function blank() {
    const title = 'New playbook ' + (editors.value.length - props.books.length + 1);
    editors.value.push(open_book({ body: { format: PLAYBOOK_FORMAT, title, summary: '', learn: 'ask', steps: [] } }));
    switch_book(editors.value.length - 1);
}

function apply(result: Editor | string) {
    if (typeof result === 'string') {
        error.value = result;
        return false;
    }
    editors.value[active.value] = result;
    error.value = '';
    return true;
}

function add(directory: string | null, position?: PlaybookPosition) {
    if (current.value.run || !apply(add_step(current.value, directory, position))) return;
    select(steps.value.at(-1)?.id ?? '');
    needs_fit = !position;
}

function drop(event: DragEvent) {
    const value = event.dataTransfer?.getData('application/x-playbook-step');
    if (!value || (value !== 'you' && !props.directories.includes(value))) return;
    const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
    const point = project({ x: event.clientX - rect.left, y: event.clientY - rect.top });
    add(value === 'you' ? null : value, { x: point.x - 120, y: point.y - 48 });
}

function move({ node }: NodeDragEvent) {
    const original = steps.value.find((item) => item.id === node.id);
    if (!original || current.value.run) return;
    apply(change_step(current.value, { ...original, position: node.position }));
    select(node.id);
}

function link(source: string, target: string) {
    if (!current.value.run && apply(connect(current.value, source, target))) select(target);
}

function erase() {
    if (!picked.value || current.value.run) return;
    apply(remove(current.value, picked.value));
    select('');
}

function restore() {
    if (!current.value.previous) return;
    apply(undo(current.value));
    if (!step.value && !line.value) select('');
}

function shortcut(event: KeyboardEvent) {
    if (current.value.run || !(event.target instanceof Element) || event.target.matches('input, textarea, select')) return;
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
onBeforeUnmount(() => window.removeEventListener('keydown', shortcut));
</script>

<template>
    <div class="workspace">
        <PlaybookList :books="editors" :active="active" :directories="directories" @select="switch_book" @add="add" @blank="blank" />
        <section aria-label="Playbook board">
            <div class="bar">
                <strong>{{ current.body.title }}</strong>
                <span v-if="current.run" class="run">SAMPLE RUN</span>
                <template v-else>
                    <button class="board-btn" :disabled="!picked" @click="erase">Delete</button>
                    <button class="board-btn" :disabled="!current.previous" @click="restore">Undo</button>
                </template>
            </div>
            <div class="ground" :style="dots" @dragover.prevent @drop.prevent="drop">
                <VueFlow
                    :nodes="graph.nodes"
                    :edges="edges"
                    :delete-key-code="null"
                    :nodes-draggable="!current.run"
                    :nodes-connectable="!current.run"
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
                        <PlaybookStep :step="data" :picked="id === picked" :progress="current.run?.[id]" @select="select(id)" />
                    </template>
                </VueFlow>
                <p v-if="!steps.length" class="empty">Drag a directory here to add your first step.</p>
                <p v-if="error" role="alert">{{ error }}</p>
            </div>
            <div class="bar foot">
                <span>{{ current.run ? 'Read-only' : 'Drag between dots to connect steps.' }}</span>
                <button class="board-btn" aria-label="Zoom out" @click="zoomOut()">−</button>
                <button class="board-btn" aria-label="Reset zoom" @click="zoomTo(1)">{{ Math.round(viewport.zoom * 100) }}%</button>
                <button class="board-btn" aria-label="Zoom in" @click="zoomIn()">+</button>
                <button class="board-btn" @click="fit()">Fit</button>
            </div>
        </section>
        <StepPanel
            v-if="step"
            :key="active + '/' + step.id"
            class="details"
            :step="step"
            :steps="steps"
            :directories="directories"
            :progress="current.run?.[step.id]"
            @change="apply(change_step(current, $event))"
            @after="(source, checked) => (checked ? link(source, picked) : apply(remove(current, source + '/' + picked)))"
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
    display: grid;
    grid-template-rows: auto minmax(0, 1fr) auto;
}
.bar {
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
.run {
    font: 600 12px var(--fui-mono);
    color: var(--good);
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
[role='alert'] {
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
