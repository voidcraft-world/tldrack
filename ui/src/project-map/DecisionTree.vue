<script setup lang="ts">
import { inject, computed, nextTick, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import { VueFlow, Handle, Position, type Node } from '@vue-flow/core';
import '@vue-flow/core/dist/style.css';
import type { MapRecord, MapSelectReply, MapTreeReply, SourceRef } from '@tldrack/schemas/project-map.ts';
import { layout_branches, source_label, summary, type TracePosition } from './tree-layout.ts';
import TriedRows from './TriedRows.vue';
import { tried_coverage, use_tried } from './tried.ts';
import IdeaActions from './IdeaActions.vue';
import { map_call, MapFailure } from './client.ts';
import { SPACE_LINK } from './space-link.ts';
import { same_selection } from './selection.ts';
import { path_evidence, revision_status, unread_answers } from './evidence.ts';
import EraseButton from './EraseButton.vue';

const props = defineProps<{
    snapshot?: MapTreeReply;
    card: MapRecord;
    page: MapSelectReply;
    resume?: TracePosition;
    checked: ReadonlyMap<string, SourceRef>;
}>();
const emit = defineEmits<{ refresh: []; failed: [error: unknown]; inspect: [source: SourceRef, event: MouseEvent, record: MapRecord] }>();
const pending = new AbortController();
const tree = shallowRef<MapTreeReply>();
const model = computed(() => tree.value && layout_branches(tree.value));
const tried = use_tried(computed(() => (props.snapshot ? undefined : tree.value)));
const other_sources = computed(() => {
    const answer = tried.value;
    if (!model.value || !answer) return [];
    const shown = new Set(model.value.rows.flatMap((item) => item.citations.map((source) => source.id)));
    return [...answer.sources.values()].filter((source) => !source.abandoned && !shown.has(source.id) && answer.by_source.has(source.id));
});
const board = ref<HTMLElement>();
const set_aside = ref<HTMLElement>();
// The path is pinned to the revision of its card, and the bridge does not say of a pinned view what a source is at now. The card's own
// read did, of the same sources. A view of the past has none of it, and the page keeps no check for one.
const read_now = computed(() => new Map(props.page.sources.map((source) => [source.id, source])));
const current = (source: SourceRef) => props.checked.get(source.id) ?? read_now.value.get(source.id) ?? source;
const evidence = computed(() => {
    if (!tree.value || !model.value) return [];
    const beside = new Set(model.value.aside.flatMap(({ source, linked }) => (linked ? [] : [source.id])));
    return path_evidence(
        tree.value.page.sources.filter((source) => !beside.has(source.id)),
        current
    );
});
const unread = computed(() => (tree.value ? unread_answers(tree.value.page) : []));
const space = inject(SPACE_LINK, null);
const focus_id = ref<string>();
function focus_row(id: string, citations: SourceRef[]) {
    focus_id.value = id;
    if (space) {
        space.tree.value = [id, ...citations.map((source) => source.id)];
        space.scene.value?.focus_tree();
    }
}

const expanded = ref(new Set<string>());
const nodes = shallowRef<Node[]>([]);
const edges = computed(() =>
    (model.value?.links ?? []).map((link) => ({
        id: link.id,
        source: link.source,
        target: link.target,
        sourceHandle: link.sourceHandle,
        targetHandle: link.targetHandle,
        type: 'smoothstep',
        style: { stroke: 'var(--rack-muted)', strokeWidth: 2, strokeDasharray: link.suggested ? '6 4' : link.shared ? '2 4' : 'none' },
    }))
);
const buttons = new Map<string, HTMLButtonElement>();
const lanes = ['Alternatives', 'Path', 'Questions'];

function position(): TracePosition {
    if (!tree.value && props.resume) return props.resume;
    return { focus: focus_id.value, expanded: [...expanded.value] };
}
defineExpose({ position });

// The list owns the controls and dimensions. Vue Flow draws links underneath
// at fixed positions, including after a fold, a font change or a resize.
function position_links() {
    const box = board.value;
    if (!box || !model.value || box.clientWidth < 780 || !edges.value.length) {
        nodes.value = [];
        return;
    }
    nodes.value = model.value.rows.flatMap(({ id }) => {
        const item = buttons.get(id)?.parentElement;
        if (!item) return [];
        return {
            id,
            position: { x: item.offsetLeft, y: item.offsetTop },
            style: { width: item.offsetWidth + 'px', height: item.offsetHeight + 'px', opacity: 0 },
            type: 'anchor',
        };
    });
}

const observer = new ResizeObserver(position_links);
onMounted(async () => {
    const { page, card } = props;
    const { signal } = pending;
    try {
        const reply = props.snapshot ?? (await map_call({ op: 'tree', ...page.selection, ref: card.id, rev: page.rev }, signal));
        if (signal.aborted) return;
        if (
            !same_selection(reply.page.selection, page.selection) ||
            reply.page.rev !== page.rev ||
            !reply.page.records.some((r) => r.id === card.id && r.rev === card.rev)
        )
            throw new MapFailure('fault');
        tree.value = reply;
    } catch (error) {
        if (!signal.aborted) emit('failed', error);
        return;
    }
    const path = model.value;
    if (!path) return;
    const saved = props.resume;
    focus_id.value = saved?.focus && path.by_id.has(saved.focus) ? saved.focus : path.rows[0].id;
    if (saved) expanded.value = new Set(saved.expanded.filter((id) => path.by_id.has(id)));
    await nextTick();
    if (!board.value) return;
    observer.observe(board.value);
    for (const button of buttons.values()) if (button.parentElement) observer.observe(button.parentElement);
    buttons.get(focus_id.value)?.focus();
});
onUnmounted(() => {
    pending.abort();
    observer.disconnect();
    if (space) space.tree.value = undefined;
});

function toggle(id: string) {
    if (expanded.value.has(id)) expanded.value.delete(id);
    else expanded.value.add(id);
}

function move(event: KeyboardEvent, index: number) {
    if (!model.value || (event.target as HTMLElement).closest('input,select,textarea,[contenteditable]')) return;
    const { rows } = model.value;
    const id = rows[index].id;
    const last = rows.length - 1;
    const targets: Record<string, number> = { ArrowUp: Math.max(index - 1, 0), ArrowDown: Math.min(index + 1, last), Home: 0, End: last };
    if (Object.hasOwn(targets, event.key)) buttons.get(rows[targets[event.key]].id)?.focus();
    else if (event.key === 'ArrowRight') expanded.value.add(id);
    else if (event.key === 'ArrowLeft' || (event.key === 'Escape' && expanded.value.has(id))) {
        expanded.value.delete(id);
        buttons.get(id)?.focus();
    } else return;
    event.preventDefault();
    event.stopPropagation();
}

function show_record(id: string) {
    expanded.value.add(id);
    buttons.get(id)?.focus();
}
</script>

<template>
    <p v-if="!tree || !model" role="status">Checking path…</p>
    <section v-else class="trace" aria-label="Decision path">
        <h2>{{ card.title }}</h2>
        <div class="guide">
            <strong>Oldest first · {{ model.rows.length }} {{ model.rows.length === 1 ? 'event' : 'events' }}</strong>
            <span>↑ ↓ Browse · Enter Evidence · → Expand · ← Fold</span>
        </div>
        <p v-if="model.rows.length === 1">No linked events found for this result.</p>
        <p v-if="tree.page.absent.length">Some references are outside this view · {{ tree.page.absent.length }} unavailable here.</p>
        <div class="coverage">
            <strong>Sources on this path</strong>
            <span v-for="line in evidence" :key="line">{{ line }}</span>
        </div>
        <div v-if="unread.length" class="coverage">
            <strong>Beyond this path · not read in full</strong>
            <span v-for="line in unread" :key="line">{{ line }}</span>
        </div>
        <div v-if="tried" class="coverage" role="group" aria-label="What was tried">
            <strong>What was tried</strong>
            <span v-for="area in tried.coverage" :key="area.kind">{{ tried_coverage(area) }}</span>
            <span v-if="tried.cut">Only the newest entries are shown.</span>
        </div>
        <button v-if="model.aside.length" class="jump" @click="set_aside?.focus()">
            {{ model.aside.length }} {{ model.aside.length === 1 ? 'step' : 'steps' }} set aside by the lead ↓
        </button>
        <div v-if="edges.length" class="legend">
            <span>Linked</span><span v-if="model.links.some((l) => l.suggested)">Suggested</span
            ><span v-if="model.links.some((l) => l.shared)" class="context">Shared step</span>
        </div>
        <div class="lanes" aria-hidden="true">
            <strong v-for="(lane, i) in lanes" :key="lane">{{ lane }} · {{ model.rows.filter((r) => r.column === i + 1).length }}</strong>
        </div>
        <div ref="board" class="board">
            <VueFlow
                v-if="nodes.length"
                class="links"
                aria-hidden="true"
                inert
                :nodes="nodes"
                :edges="edges"
                :nodes-draggable="false"
                :nodes-connectable="false"
                :elements-selectable="false"
                :nodes-focusable="false"
                :edges-focusable="false"
                :delete-key-code="null"
                :pan-on-drag="false"
                :zoom-on-scroll="false"
                :zoom-on-pinch="false"
                :zoom-on-double-click="false"
                :prevent-scrolling="false"
            >
                <template #node-anchor>
                    <template v-for="side in [Position.Left, Position.Right]" :key="side">
                        <Handle :id="side" type="source" :position="side" />
                        <Handle :id="side" type="target" :position="side" />
                    </template>
                </template>
            </VueFlow>
            <ol>
                <li
                    v-for="(item, index) in model.rows"
                    :key="item.id"
                    :style="{ gridRow: item.row, gridColumn: item.column }"
                    :class="[
                        'lane-' + item.column,
                        {
                            selected: item.selected,
                            linked: space?.scene.value?.sources.some(
                                (id) => id === item.id || item.citations.some((source) => source.id === id)
                            ),
                        },
                    ]"
                    @focusin="focus_row(item.id, item.citations)"
                    @click.capture="focus_row(item.id, item.citations)"
                    @keydown="move($event, index)"
                >
                    <button
                        class="event"
                        :ref="
                            (el) => {
                                if (el) buttons.set(item.id, el as HTMLButtonElement);
                            }
                        "
                        :tabindex="focus_id === item.id ? 0 : -1"
                        :aria-current="item.selected"
                        @click="item.citations.length ? emit('inspect', item.citations[0], $event, item.record) : toggle(item.id)"
                    >
                        <span class="stamp"
                            >{{ lanes[item.column - 1] }} ·
                            {{ item.record.effective_at === null ? 'Undated' : new Date(item.record.effective_at * 1000).toLocaleString() }}
                            · r{{ item.record.rev }}</span
                        >
                        <strong>
                            {{ item.selected ? 'Selected · ' : '' }}
                            {{
                                item.record.kind === 'result'
                                    ? { merge: 'Verified merge', report: 'Saved report', claim: 'Unverified claim' }[item.record.proof.kind]
                                    : item.record.kind + ' · ' + (item.label === 'unknown' ? 'Status unknown' : item.label)
                            }}
                        </strong>
                        <span v-for="link in item.links.filter((l) => l.source === item.id && l.contrary)" :key="link.id"
                            >Contrary to r{{ model.by_id.get(link.target)?.rev }} ·
                            {{ link.suggested ? 'Suggested link' : 'Recorded link' }}</span
                        >
                        <b>{{ item.record.title }}</b>
                        <span>{{ summary(item.record) }}</span>
                        <span v-for="step in item.steps.filter((s) => s.abandoned)" :key="step.id"
                            >{{ source_label(step) }} · Set aside by the lead</span
                        >
                        <span v-if="item.shared.length">Shared · {{ item.shared.join(' / ') }}</span>
                        <span v-for="ground in item.grounds.filter((g) => g.id !== item.id)" :key="ground.id"
                            >Because · {{ ground.reason }}</span
                        >
                        <span class="action">{{
                            item.citations.length
                                ? 'Inspect ' + item.citations[0].locator.kind.replace('_', ' ') + ' ↗'
                                : 'Inspect record · no direct source'
                        }}</span>
                    </button>
                    <button
                        class="fold"
                        :tabindex="focus_id === item.id ? 0 : -1"
                        :aria-expanded="expanded.has(item.id)"
                        @click="toggle(item.id)"
                    >
                        {{ expanded.has(item.id) ? '▾' : '▸' }} Reasons &amp; sources
                        <span v-if="item.citations.some((source) => tried?.by_source.has(source.id))"> · What was tried</span>
                    </button>
                    <div v-if="expanded.has(item.id)" class="details">
                        <p>Observed {{ new Date(item.record.observed_at * 1000).toLocaleString() }}</p>
                        <p v-if="item.record.kind === 'result'">Limits · {{ item.record.limits ?? 'Unknown' }}</p>
                        <p v-else-if="item.record.detail">{{ item.record.detail }}</p>
                        <p v-if="item.record.kind === 'idea' && item.record.owner">Owner · {{ item.record.owner }}</p>
                        <p v-if="item.record.kind === 'idea' && item.record.test">Check · {{ item.record.test }}</p>
                        <template v-for="r in [item.record, ...item.grounds.filter((g) => g.id !== item.id)]" :key="r.id">
                            <button v-if="r !== item.record" @click="show_record(r.id)">Grounds · {{ r.title }} · r{{ r.rev }}</button>
                            <p v-if="r.reason">Reason · {{ r.reason }}</p>
                            <p v-if="r.scope">
                                Scope · {{ [...r.scope.paths, r.scope.conditions, r.scope.revision].filter(Boolean).join(' · ') }}
                            </p>
                            <p v-if="r.revisit">Revisit when · {{ r.revisit }}</p>
                        </template>
                        <template v-for="link in item.links" :key="link.id">
                            <button @click="show_record(link.source === item.id ? link.target : link.source)">
                                <template v-if="link.shared"
                                    >{{ link.label }} ·
                                    {{ model.by_id.get(link.source === item.id ? link.target : link.source)?.title }}</template
                                >
                                <template v-else
                                    >{{ model.by_id.get(link.source)?.title }} → {{ link.label }} →
                                    {{ model.by_id.get(link.target)?.title }}</template
                                >
                            </button>
                            <p v-if="link.reason">{{ link.reason }}</p>
                        </template>
                        <p v-for="gap in item.gaps" :key="gap.id">Citation {{ gap.state }} {{ gap.reason?.replaceAll('_', ' ') }}</p>
                        <template v-for="source in item.citations" :key="source.id">
                            <button @click="emit('inspect', source, $event, item.record)">
                                {{ source_label(source) }} · {{ revision_status(source, current(source)) || 'Check source' }}
                            </button>
                            <TriedRows
                                v-if="tried?.by_source.has(source.id)"
                                :rows="tried.by_source.get(source.id)!"
                                :sources="tried.sources"
                            />
                        </template>
                        <EraseButton
                            :project="item.record.project"
                            :item="item.record"
                            :related="tree.page.edges.filter((edge) => item.links.some((link) => link.id === edge.id))"
                        />
                        <IdeaActions
                            v-if="!snapshot && item.record.kind === 'idea' && page.selection.known_at === null"
                            :project="item.record.project"
                            :idea="item.record"
                            @refresh="emit('refresh')"
                            @failed="emit('failed', $event)"
                        />
                    </div>
                </li>
            </ol>
        </div>
        <section v-if="tried && other_sources.length" class="aside" aria-label="Run and step evidence">
            <h3>Run and step evidence</h3>
            <ul>
                <li v-for="source in other_sources" :key="source.id">
                    <b>
                        <template v-if="source.locator.kind === 'run'">{{ source.locator.run }} · </template>
                        {{ source_label(source) }}
                    </b>
                    <TriedRows :rows="tried.by_source.get(source.id)!" :sources="tried.sources" />
                </li>
            </ul>
        </section>
        <section v-if="model.aside.length" ref="set_aside" class="aside" tabindex="-1" aria-label="Set aside by the lead">
            <h3>Set aside by the lead</h3>
            <p>Steps the lead abandoned in this run. They have no result, and this is not recorded as the operator's decision.</p>
            <ul>
                <li v-for="item in model.aside" :key="item.source.id">
                    <span class="stamp">{{ item.at === null ? 'Undated' : new Date(item.at * 1000).toLocaleString() }}</span>
                    <b>{{ source_label(item.source) }}</b>
                    <p>Reason · {{ item.reason ?? 'None recorded' }}</p>
                    <p>{{ item.linked ? 'Named by a record on this path' : 'Same run · no recorded link to this result' }}</p>
                    <button @click="emit('inspect', item.source, $event, card)">Inspect step ↗</button>
                    <TriedRows
                        v-if="!item.linked && tried?.by_source.has(item.source.id)"
                        :rows="tried.by_source.get(item.source.id)!"
                        :sources="tried.sources"
                    />
                </li>
            </ul>
        </section>
    </section>
</template>

<style scoped>
h2 {
    padding: 12px 16px 0;
}
.legend {
    display: flex;
    gap: 24px;
    padding: 12px 24px 0;
    color: var(--rack-muted);
    font-size: 14px;
}
.legend span::before {
    display: inline-block;
    content: '';
    width: 26px;
    margin: 0 6px 4px 0;
    border-top: 2px dashed;
}
.legend span:first-child::before {
    border-top-style: solid;
}
.legend .context::before {
    border-top-style: dotted;
}
.guide,
.coverage {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 18px;
    padding: 12px 16px;
}
.coverage,
.stamp {
    color: var(--rack-muted);
    font: 13px/1.45 var(--fui-mono);
}
.coverage {
    background: var(--rack-base);
}
.board {
    position: relative;
    isolation: isolate;
}
.board .links {
    position: absolute;
    inset: 0;
    pointer-events: none;
}
.aside {
    padding: 12px 24px 24px;
}
.aside h3,
.aside p {
    margin: 0;
}
.aside ul {
    display: grid;
    gap: 12px;
    margin: 12px 0 0;
    padding: 0;
    list-style: none;
}
.aside li {
    display: grid;
    gap: 6px;
    padding: 14px;
    border-top-style: dotted;
    overflow-wrap: anywhere;
}
.trace .jump,
.trace .aside button {
    width: auto;
    justify-self: start;
    color: var(--fui-accent);
}
.trace .jump {
    margin: 12px 16px 0;
}
.lanes,
ol {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    align-items: start;
    gap: 16px clamp(20px, 4cqw, 48px);
    margin: 0;
    padding: 14px 16px;
    list-style: none;
}
.lanes {
    padding-bottom: 0;
    color: var(--rack-muted);
}
li {
    position: relative;
    min-width: 0;
    background: var(--rack-base);
    border: 1px solid var(--line);
    border-top: 3px solid var(--rack-muted);
}
.lane-1 {
    border-top-style: double;
    border-top-width: 5px;
}
.lane-3 {
    border-top-style: dashed;
}
.linked {
    outline: 2px solid var(--fui-accent);
}
.board li:is(:hover, :focus-within) {
    border-color: var(--color-accent-green);
}
.trace .event:focus-visible {
    outline-offset: -4px;
}
.trace :is(.event, .fold, .details button) {
    min-height: 44px;
}
.selected {
    border-color: var(--fui-accent);
    background: var(--lit);
}
.trace button {
    text-align: left;
    user-select: text;
    font: inherit;
    display: block;
    width: 100%;
    overflow-wrap: anywhere;
}
.trace .event {
    display: grid;
    gap: 6px;
    padding: 14px;
    background: transparent;
    border: none;
}
.event strong {
    text-transform: uppercase;
}
.action,
.event strong {
    font: 700 14px var(--fui-mono);
    color: var(--fui-accent);
}
.trace .fold[aria-expanded] {
    margin: 0;
    border: 0;
    border-top: 1px solid var(--line);
    font-size: 14px;
}
.details {
    padding: 10px;
    white-space: pre-wrap;
}
.details button {
    margin: 6px 0;
    color: var(--fui-accent);
}
@container (max-width:779px) {
    .legend,
    .lanes {
        display: none;
    }
    ol {
        display: flex;
        flex-direction: column;
        align-items: stretch;
        padding: 12px;
    }
}
</style>
