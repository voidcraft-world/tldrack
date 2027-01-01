<script setup lang="ts">
/**
 * The board: every playbook of the bridge, the one that is shown as steps and lines, and its run while there is one. What is
 * read, how an edit is saved, and how RUN and STOP are sent: owned by `playbooks-client.ts` — see the note there.
 *
 * What an agent proposes for the playbook that is shown is drawn on that same board, and the operator talks to it below:
 * owned by `proposals.ts` and `PlaybookChat.vue`.
 *
 * On the rack the session list replaces PlaybookList. A step selects its details, where the operator can switch to
 * the live session. From the separate editor a step asks the rack to switch directly (`agent-rack/rack-focus-ask.ts`).
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import {
    mdiTrashCanOutline,
    mdiUndo,
    mdiRedo,
    mdiHistory,
    mdiMessageTextOutline,
    mdiFormatListBulleted,
    mdiViewDashboardOutline,
    mdiSelectMultiple,
    mdiContentCopy,
    mdiContentPaste,
    mdiAutoFix,
    mdiLockOutline,
    mdiCallSplit,
    mdiFitToScreenOutline,
    mdiViewGridOutline,
} from '@mdi/js';
import ToolButton from './ToolButton.vue';
import { VueFlow, useVueFlow, MarkerType, Position, type NodeChange, type NodeDragEvent } from '@vue-flow/core';
import '@vue-flow/core/dist/style.css';
import {
    PLAYBOOK_TITLE_MAX,
    playbook_loops,
    type PlaybookAgain,
    type PlaybookPosition,
    type PlaybookStep as Step,
} from '@tldrack/schemas/playbooks';
import { focus_text, show_on_rack } from '../agent-rack/rack-focus-ask.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { watch_domain } from '../engine/terminal/change-hints.ts';
import { local_event_source } from '../engine/terminal/local-network-gate.ts';
import DescribePlaybook from './DescribePlaybook.vue';
import DraftBar from './DraftBar.vue';
import DraftPanel from './DraftPanel.vue';
import GhostStep from './GhostStep.vue';
import LoopArrow from './LoopArrow.vue';
import PlaybookChat from './PlaybookChat.vue';
import ProposalHands from './ProposalHands.vue';
import ProposalLine from './ProposalLine.vue';
import { proposals, touched } from './proposals.ts';
import { draft_view, removed_steps } from './draft-view.ts';
import PlaybookList from './PlaybookList.vue';
import PlaybookStep from './PlaybookStep.vue';
import RunHistory from './RunHistory.vue';
import LearnedPanel from './LearnedPanel.vue';
import RunBar from './RunBar.vue';
import RunStepPanel from './RunStepPanel.vue';
import RunTiming from './RunTiming.vue';
import StarterOffer from './StarterOffer.vue';
import { attention, room_below } from './run-view.ts';
import { starter_title, type Starter } from './starters.ts';
import StepPanel from './StepPanel.vue';
import {
    add_step,
    board_axis,
    STEP_WIDTH,
    step_width,
    after_run,
    parallel_runs,
    change_step,
    connect,
    remove,
    rename,
    to_board,
    undo,
    redo,
    can_redo,
    duplicate,
    for_directory,
    going_for,
    insert,
    LOOP_DEPTH,
    loop_arrows,
    loop_of,
    loop_readout,
    loop_text,
    move_steps,
    paste,
    repeat_choices,
    repeat_from,
    tidy,
    wrap_board,
    type Editor,
} from './board-model.ts';
import { create_playbooks_desk, desk_problem } from './playbooks-client.ts';
import type { RackSession } from '../engine/terminal/multi-terminal-layout.ts';
import { directory_holding, take_address } from './board-address.ts';
import type { RackBoard } from './run-address.ts';

/** `heard`: the rack's count of the `playbooks` hints (`RackPayload.playbooks_heard`), undefined while it hears nothing. */
const props = defineProps<{ target?: RackBoard; sessions?: RackSession[]; heard?: number }>();
const emit = defineEmits<{ select: [name: string] }>();
const base_url = (path: string): string => `${bridge_origin()}${path}`;
const desk = create_playbooks_desk({
    base_url,
    on_change: () => (view.value = desk.view()),
    visible: () => !document.hidden,
    // The page takes the board away when the switch goes off.
    enabled: () => true,
    on_failure: () => {},
    events: (on_event) => {
        // The rack already owns the stream, and counts its hints. What it heard before this is told once, as an opened stream is.
        if (props.target)
            return watch(
                () => props.heard,
                () => on_event(),
                { immediate: true }
            );
        const stream = local_event_source(base_url('/events'));
        return stream && watch_domain(stream, 'playbooks', on_event);
    },
});
const view = shallowRef(desk.view());
// Never offer controls for the default book while the requested run loads or if that read fails.
const current = computed(() => {
    const { shown } = view.value;
    const target = props.target;
    if (target && (shown?.id !== target.playbook || (target.run && shown.run?.id !== target.run))) return null;
    return shown;
});
const run = computed(() => current.value?.run ?? null);
const editor = computed(() => current.value?.editor ?? null);
const body = computed(() => run.value?.body ?? editor.value?.body ?? null);
const draft = computed(() => current.value?.draft ?? null);
/** Null until both the draft and what it changes were read. */
const draft_marks = computed(() => (draft.value?.base !== undefined && body.value ? draft_view(draft.value.base, body.value) : null));
/** It is only looked at: EDIT FIRST was not pressed. */
const reading = computed(() => !!draft.value && (!draft.value.editing || draft.value.gone));
const locked = computed(() => !!props.target || !!run.value || !!current.value?.acting || !editor.value || reading.value);
const steps = computed(() => body.value?.steps ?? []);
const progress = computed(() => new Map(run.value?.steps.map((one) => [one.step, one])));
const trouble = computed(() => desk_problem(view.value));
const room = computed(() => new Map(steps.value.map((item) => [item.id, room_below(item, steps.value)])));
const selection = ref<string[]>([]);
const picked = computed(() => (selection.value.length === 1 ? selection.value[0] : undefined));
const history_open = ref(false);
const multiple = ref(false);
const list = ref(false);
const showing_list = computed(() => list.value && !reading.value && (!run.value || !!props.target));
const clipboard = shallowRef<Step[]>([]);
const selected = computed(() => steps.value.filter((item) => selection.value.includes(item.id)));
const step = computed(() => steps.value.find((item) => item.id === picked.value));
// A finished run is immutable. Match its steps to the live rack, even after a rename or a close.
const live_steps = computed(() => {
    const names = new Map<string, string>();
    for (const { live, playbook, session } of props.sessions ?? []) {
        if (live && playbook && playbook.run === run.value?.id) names.set(playbook.step, session);
    }
    return names;
});
const step_index = computed(() => steps.value.findIndex((item) => item.id === picked.value));
function adjacent_step(offset: number) {
    const count = steps.value.length;
    select(steps.value[(step_index.value + offset + count) % count]?.id ?? '');
}
const run_step = computed(() => {
    const item = progress.value.get(picked.value ?? '');
    if (!props.target || !item?.session) return item;
    return { ...item, session: { ...item.session, name: live_steps.value.get(item.step) ?? null } };
});
const error = ref('');
/** The control of the step's panel that `error` is about. It is said there: on a phone the board is out of sight. */
const refused_at = ref<'again' | 'after'>();
const refused = computed(() => (error.value && refused_at.value ? { at: refused_at.value, why: error.value } : undefined));
const graph = computed(() => (body.value ? to_board(body.value) : { nodes: [], edges: [] }));
/** By step, what the draft does to it. */
const marks = computed(() => new Map(draft_marks.value?.steps.map((one) => [one.step.id, one])));
const cards = computed(() => [
    ...graph.value.nodes.map((node) => ({ ...node, selected: !locked.value && selection.value.includes(node.id) })),
    // What it removes is on the board while it is only looked at: there is nothing in it to edit.
    ...(reading.value && draft_marks.value ? removed_steps(draft_marks.value) : []).map((data) => ({
        id: data.id,
        type: 'step',
        position: { ...data.position },
        data,
        selected: false,
    })),
]);
const proposed = computed(() => (!props.target && current.value && !draft.value ? proposals(current.value, view.value.drafts) : []));
const proposed_marks = computed(() => (run.value ? new Map<string, never>() : touched(proposed.value)));
const joined = computed(() => new Set(run.value?.added?.map(({ step }) => step)));
/** The draft whose changes are in the details column, and the step of it that is picked. */
const looking = ref<{ key: string; step?: string } | null>(null);
const reviewed = computed(() => proposed.value.find(({ key }) => key === looking.value?.key));
function look(key: string, id?: string) {
    if (looking.value?.key === key && id === undefined) {
        looking.value = null;
        return;
    }
    select('');
    looking.value = { key, step: id };
}
const widths = ref(new Map<string, number>());
const width_key = computed(() => 'tldrack:playbook-widths:' + (current.value?.id ?? current.value?.key));
watch(
    width_key,
    (key) => {
        widths.value = new Map();
        try {
            const entries = Object.entries(JSON.parse(localStorage.getItem(key) ?? '{}'));
            for (const [id, value] of entries) {
                if (typeof value === 'number') widths.value.set(id, step_width(value));
            }
        } catch {
            // The board also works without browser storage.
        }
    },
    { immediate: true }
);
function resize(id: string, width: number) {
    if (width === STEP_WIDTH) widths.value.delete(id);
    else widths.value.set(id, width);
}
function save_widths() {
    if (!current.value?.id && !draft.value) return;
    try {
        localStorage.setItem(width_key.value, JSON.stringify(Object.fromEntries(widths.value)));
    } catch {
        // Keep the current view.
    }
}
const axis = computed(() =>
    board_axis(
        cards.value.map(({ data }) => data),
        widths.value
    )
);
const wrapped = ref(false);
const heights = ref(new Map<string, number>());
function measure_cards(changes: NodeChange[]) {
    for (const change of changes) {
        if (change.type === 'dimensions' && change.dimensions) heights.value.set(change.id, change.dimensions.height);
    }
}
const loops = computed(() => playbook_loops(steps.value));
const loop_lines = computed(() => loop_arrows(steps.value));
/** By its last step, what a loop says on a card: in a run each one, else the one that has no arrow to say it. */
const loop_marks = computed(
    () =>
        new Map(
            loops.value.filter(({ step, from }) => run.value || step === from).map((loop) => [loop.step, loop_readout(loop, run.value)])
        )
);
const run_loop = computed(() => (run.value && picked.value ? loop_of(picked.value, run.value) : undefined));
const choices = computed(() => (!locked.value && picked.value && body.value ? repeat_choices(body.value, picked.value) : []));
const { fitView, zoomIn, zoomOut, zoomTo, viewport, project, dimensions } = useVueFlow();
const padding = 32;
/** What a loop's arrow takes under the lowest card, its mark included. */
const lane = computed(() => (loop_lines.value.length || proposed.value.some(({ loops: some }) => some.length) ? LOOP_DEPTH + 12 : 0));
const layout = computed(() => {
    if (!wrapped.value) return null;
    const { width, height } = dimensions.value;
    return wrap_board(steps.value, widths.value, heights.value, {
        width: Math.max(1, width - padding * 2),
        height: Math.max(1, height - padding * 2 - lane.value),
    });
});
const nodes = computed(() => [
    ...cards.value.map((card) => {
        const place = layout.value?.get(card.id);
        return {
            ...card,
            position: place?.position ?? { x: axis.value.display(card.position.x), y: card.position.y },
            sourcePosition: place?.reverse ? Position.Left : Position.Right,
            targetPosition: place?.reverse ? Position.Right : Position.Left,
        };
    }),
    ...proposed.value.flatMap((proposal) =>
        proposal.ghosts.map((ghost) => ({
            id: ghost.id,
            type: 'ghost',
            position: { x: axis.value.display(ghost.step.position.x), y: ghost.step.position.y },
            data: { ghost, proposal },
            draggable: false,
            connectable: false,
        }))
    ),
]);
const line = computed(() => graph.value.edges.find((edge) => edge.id === picked.value));
const loop_line = computed(() => loop_lines.value.find(({ id }) => id === picked.value));
const by_id = computed(() => new Map(steps.value.map((step) => [step.id, step])));
const title = (id: string) => by_id.value.get(id)?.title ?? id;
const left = (id: string) => by_id.value.get(id)?.position.x ?? 0;
const edges = computed(() => [
    ...graph.value.edges.map((edge) => ({
        ...edge,
        type: layout.value || left(edge.source) >= left(edge.target) ? 'smoothstep' : 'default',
        markerEnd: MarkerType.ArrowClosed,
        ariaLabel: title(edge.source) + ' before ' + title(edge.target),
        class: picked.value === edge.id ? 'picked' : '',
        // The SVG group needs lowercase tabindex. Vue Flow's tabIndex alone leaves it out of the tab order.
        domAttributes: { 'data-line': edge.id, tabindex: 0, 'aria-keyshortcuts': 'Delete' },
    })),
    ...loop_lines.value.map(({ loop, ...arrow }) => {
        const readout = loop_readout(loop, run.value);
        return {
            ...arrow,
            type: 'loop',
            data: { cards: loop.steps, readout, ghost: false },
            ariaLabel: `${title(arrow.source)} back to ${title(arrow.target)}, ${readout.text}`,
            domAttributes: { 'data-line': arrow.id, tabindex: 0, 'aria-keyshortcuts': 'Delete' },
        };
    }),
    ...proposed.value.flatMap(({ edges: lines, loops: arrows }) => [
        ...lines.map((edge) => ({ ...edge, markerEnd: MarkerType.ArrowClosed, class: 'ghost-line', focusable: false })),
        ...arrows.map(({ cards, readout, ...arrow }) => ({
            ...arrow,
            type: 'loop',
            data: { cards, readout, ghost: true },
            focusable: false,
        })),
    ]),
]);
/** A press on a line. One of a ghost is not there yet, and where nothing can be edited a loop's arrow leads to its last step. */
function select_line(id: string) {
    const loop = locked.value ? loop_lines.value.find((arrow) => arrow.id === id) : undefined;
    if (!id.startsWith('ghost/')) select(loop?.source ?? id);
}
const dots = computed(() => ({
    backgroundPosition: `${viewport.value.x}px ${viewport.value.y}px`,
    backgroundSize: `${18 * viewport.value.zoom}px ${18 * viewport.value.zoom}px`,
}));
const fit = () => fitView({ padding: { x: `${padding}px`, top: `${padding}px`, bottom: `${padding + lane.value}px` }, maxZoom: 1 });
watch(
    [wrapped, dimensions, widths, heights, () => steps.value.length, showing_list],
    ([on], [was]) => {
        if ((on || was) && !showing_list.value) void nextTick(fit);
    },
    { deep: true }
);
let needs_fit = true;
/** The chat or a proposal's line is about to take room from the board, or give it back. A window that is resized keeps its zoom. */
let resizing = false;
watch(
    () => dimensions.value.height,
    () => {
        if (resizing) void fit();
        resizing = false;
    }
);

function initialized() {
    if (needs_fit) void fit();
    needs_fit = false;
}

function select(id: string) {
    history_open.value = false;
    looking.value = null;
    selection.value = id ? [id] : [];
    said.value = '';
    error.value = '';
}

function toggle(id: string) {
    const ids = selected.value.map((item) => item.id);
    selection.value = ids.includes(id) ? ids.filter((key) => key !== id) : [...ids, id];
    error.value = '';
}

function visit(id: string) {
    select(id);
    void fitView({ nodes: [id], maxZoom: 1, padding: '32px' });
}

// Another playbook, or its run: start at the step that waits for the operator.
watch([() => current.value?.key, () => body.value === null, () => run.value?.id], () => {
    history_open.value = false;
    multiple.value = false;
    wrapped.value = false;
    heights.value.clear();
    said.value = '';
    error.value = '';
    const initial =
        props.target?.step ??
        attention(run.value?.steps ?? []).next ??
        (props.target && run.value?.state === 'done' ? run.value.steps.findLast((item) => item.state === 'done')?.step : undefined);
    if (initial || !steps.value.some(({ id }) => id === picked.value)) select(initial ?? steps.value[0]?.id ?? '');
    needs_fit = true;
    void nextTick(fit);
});

// A step that was just proposed can be anywhere on the board.
watch(
    () => proposed.value.reduce((count, { ghosts }) => count + ghosts.length, 0),
    (count, before) => {
        if (count > before) needs_fit = resizing = true;
    }
);

/** What came of the last press on a step of a run, or on a session's mark on the rack. */
const said = ref('');
async function press_step(id: string, event?: MouseEvent) {
    if (!locked.value && (multiple.value || event?.shiftKey || event?.metaKey || event?.ctrlKey)) return toggle(id);
    select(id);
    if (props.target) return;
    const owner = run.value?.id;
    const session = progress.value.get(id)?.session;
    const name = session?.name;
    if (!name) return;
    const answer = await show_on_rack(name, { base_url, lineage: session.lineage });
    if (owner === run.value?.id && picked.value === id) said.value = focus_text(answer, name);
}

function visit_session(id: string) {
    if (!props.target) return press_step(id);
    const name = live_steps.value.get(id);
    if (name) emit('select', name);
}
watch(
    () => props.target,
    (target) => {
        if (target?.step) select(target.step);
    }
);

/** ASK: open under the board. It stays open from one playbook to the next, on the sessions of the one that is shown. */
const chatting = ref(false);
const chat_session = ref<string | null>(null);
const chats = computed(() => {
    const id = current.value?.id ?? null;
    return id === null ? [] : view.value.writers.filter(({ playbook }) => playbook === id);
});
const can_chat = computed(() => !props.target && !!current.value?.id && !draft.value && !current.value.historical);
/** What was written and not sent, by playbook. */
const asked = ref<Record<string, string>>({});
const chat_name = computed(() =>
    chats.value.some(({ state }) => state === 'asks')
        ? 'CHAT · ANSWERS WANTED'
        : chats.value.length
          ? `CHAT · ${chats.value.length}`
          : 'ASK FOR A CHANGE'
);
/** Where its next session starts, unless the operator picks another: beside the pane they came from, or where its steps work. */
const chat_directories = computed(() => {
    const saved = view.value.directories;
    const first = [marked.value, ...steps.value.map((one) => (one.kind === 'agent' ? one.directory : null))].find(
        (path) => path !== null && saved.includes(path)
    );
    return first ? [first, ...saved.filter((path) => path !== first)] : saved;
});
/** The name that the session of a draft has now, while it is one of the chats. */
function chat_of(draft: { by: string; by_lineage: string }): string | undefined {
    return chats.value.find(({ session, lineage }) => (lineage ? lineage === draft.by_lineage : session === draft.by))?.session;
}
function show_proposal(key: string) {
    history_open.value = false;
    if (looking.value?.key !== key) look(key);
}
function open_chat(name?: string) {
    chat_session.value = name ?? chats.value.find(({ state }) => state === 'asks')?.session ?? chats.value[0]?.session ?? null;
    chatting.value = true;
}
watch(
    () => current.value?.key,
    () => {
        if (chatting.value) open_chat();
    }
);
watch(chatting, () => (resizing = true));
/** One that writes a new playbook has no board yet, so it opens on the rack. */
function open_writer({ session, playbook }: { session: string; playbook: string | null }) {
    const book = view.value.books.find(({ id }) => id !== null && id === playbook);
    if (!book) return open_session(session);
    desk.show(book.key);
    void nextTick(() => open_chat(session));
}

async function show_active(id: string) {
    said.value = (await desk.show_run(id)) ?? '';
}

const describing = ref(false);
/** What was written there. It outlives the form, so closing it loses nothing. */
const about = ref('');
async function open_session(name: string) {
    said.value = focus_text(await show_on_rack(name, { base_url }), name);
}

/** Where the pane works that sent this page here. */
const pane_directory = ref<string | null>(null);
/** The directory that is marked as that pane's: a saved one, or one that a step of this playbook names. */
const marked = computed(() =>
    directory_holding(pane_directory.value, [
        ...view.value.directories,
        ...steps.value.flatMap((one) => (one.kind === 'agent' ? [one.directory] : [])),
    ])
);

/** The rack or a terminal sent this page somewhere: owned by `board-address.ts` — see the note there. */
async function go_to_address() {
    const address = props.target ? { playbook: props.target.playbook, run: props.target.run ?? null, directory: null } : take_address();
    if (!address) return;
    said.value = '';
    if (address.run !== null) {
        said.value = (await desk.show_run(address.run)) ?? '';
        return;
    }
    pane_directory.value = address.directory;
    if (address.playbook !== null) said.value = (await desk.show_playbook(address.playbook)) ?? '';
}

const change = (next: Editor) => {
    if (current.value) desk.edit(current.value.key, next);
};
function apply(result: Editor | string, at?: 'again' | 'after') {
    refused_at.value = at;
    if (typeof result === 'string') {
        error.value = result;
        return false;
    }
    if (result !== editor.value) change(result);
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

/** No playbook at all, or one with no step yet: the board offers the starters. */
const unstarted = computed(() => (current.value ? !locked.value && !steps.value.length : view.value.listed && !view.value.books.length));
function begin(starter: Starter, added: Step[]) {
    if (!current.value) desk.blank();
    if (locked.value || !editor.value) return;
    const taken = view.value.books.map((book) => book.title);
    if (!apply(insert(editor.value, added, starter_title(starter, editor.value.body.title, taken)))) return;
    select(steps.value[0].id);
    needs_fit = true;
}

function duplicate_book() {
    if (!editor.value || locked.value) return;
    const copy = duplicate(
        editor.value.body,
        view.value.books.map((book) => book.title)
    );
    desk.blank();
    change(copy);
}

function repeat(id: string, directory: string) {
    if (locked.value || !editor.value || !apply(for_directory(editor.value, id, directory))) return;
    select(steps.value.at(-1)?.id ?? '');
    needs_fit = true;
}

function drop(event: DragEvent, id?: string) {
    const value = event.dataTransfer?.getData('application/x-playbook-step');
    if (!value || (value !== 'you' && !view.value.directories.includes(value))) return;
    if (id) {
        if (value !== 'you') repeat(id, value);
        return;
    }
    const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
    const point = project({ x: event.clientX - rect.left, y: event.clientY - rect.top });
    add(value === 'you' ? null : value, { x: axis.value.saved(point.x - STEP_WIDTH / 2), y: point.y - 48 });
}

function move({ node }: NodeDragEvent) {
    const original = steps.value.find((item) => item.id === node.id);
    if (!original || locked.value || !editor.value) return;
    if (!selection.value.includes(node.id)) select(node.id);
    // The moving card takes its extra width along with it.
    const stationary = board_axis(
        steps.value.filter(({ id }) => id !== node.id),
        widths.value
    );
    apply(
        move_steps(editor.value, selection.value, {
            x: stationary.saved(node.position.x) - original.position.x,
            y: node.position.y - original.position.y,
        })
    );
}

function run_after(source: string, checked: boolean) {
    const target = picked.value;
    if (locked.value || !editor.value || !target) return;
    apply(checked ? connect(editor.value, source, target) : remove(editor.value, source + '/' + target), 'after');
}

function set_loop(id: string, again?: PlaybookAgain) {
    if (!locked.value && editor.value) apply(repeat_from(editor.value, id, again), 'again');
}

function link(source: string, target: string) {
    if (!locked.value && editor.value && apply(connect(editor.value, source, target))) select(target);
}

function erase() {
    if (!selection.value.length || locked.value || !editor.value) return;
    if (apply(remove(editor.value, selection.value))) select('');
}

function restore(forward: boolean) {
    if (locked.value || !editor.value) return;
    apply(forward ? redo(editor.value) : undo(editor.value));
    if (!line.value && !loop_line.value) selection.value = selected.value.map((item) => item.id);
}

function copy() {
    clipboard.value = selected.value;
    said.value = `Copied ${clipboard.value.length}.`;
    error.value = '';
}

function paste_steps() {
    if (locked.value || !editor.value || !clipboard.value.length || !apply(paste(editor.value, clipboard.value))) return;
    selection.value = steps.value.slice(-clipboard.value.length).map((item) => item.id);
    said.value = '';
    needs_fit = true;
}

function arrange() {
    const { width, height } = dimensions.value;
    if (editor.value) apply(tidy(editor.value, width && height ? width / height : undefined));
    void nextTick(fit);
}

const arrows: Record<string, PlaybookPosition> = {
    ArrowLeft: { x: -16, y: 0 },
    ArrowRight: { x: 16, y: 0 },
    ArrowUp: { x: 0, y: -16 },
    ArrowDown: { x: 0, y: 16 },
};

function shortcut(event: KeyboardEvent) {
    if (
        locked.value ||
        !editor.value ||
        !(event.target instanceof Element) ||
        event.target.closest('input, textarea, select, form, .history, .chat, .proposal, .ghost, [role=separator], [contenteditable]')
    )
        return;
    const focused = event.target.getAttribute('data-line') ?? event.target.closest('[data-step]')?.getAttribute('data-step');
    const key = event.key.toLowerCase();
    const command = event.ctrlKey || event.metaKey;
    if (key === 'delete' || key === 'backspace') {
        if (focused && !selection.value.includes(focused)) select(focused);
        erase();
    } else if (command && (key === 'z' || key === 'y')) restore(key === 'y' || event.shiftKey);
    else if (command && key === 'c' && selected.value.length && !window.getSelection()?.toString()) copy();
    else if (command && key === 'v' && clipboard.value.length) paste_steps();
    else if (command && key === 'a') selection.value = steps.value.map((item) => item.id);
    else if (focused && event.target.hasAttribute('data-line') && (key === 'enter' || key === ' ')) select(focused);
    else if (Object.hasOwn(arrows, event.key) && selected.value.length && !command && !event.altKey)
        apply(move_steps(editor.value, selection.value, arrows[event.key]));
    else return;
    event.preventDefault();
    event.stopPropagation();
}

// Delete can remove the focused step or line. Its following Undo then arrives on the document body.
if (!props.target) window.addEventListener('keydown', shortcut, true);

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
    void go_to_address();
    if (!props.target) window.addEventListener('hashchange', go_to_address);
    document.addEventListener('visibilitychange', looked_at);
    window.addEventListener('beforeunload', leaving);
});
onBeforeUnmount(() => {
    window.removeEventListener('keydown', shortcut, true);
    window.removeEventListener('hashchange', go_to_address);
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
    <div class="workspace" :class="{ embedded: target }">
        <PlaybookList
            v-if="!target"
            :books="view.books"
            :drafts="view.drafts"
            :writers="view.writers"
            :archived="view.archived"
            :desk="desk"
            :shown="current"
            :directories="view.directories"
            :marked="marked"
            :describing="describing"
            @describe="describing = !describing"
            @open="open_writer"
            @select="desk.show"
            @run="show_active"
            @add="add"
            @blank="desk.blank"
            @duplicate="duplicate_book"
        />
        <section aria-label="Playbook board" :class="{ wrapped: wrapped && !showing_list }">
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
                    <template v-if="!target && !run && !reading">
                        <span v-if="!draft" class="saved" :class="current.save.status" role="status">{{
                            SAVE_WORDS[current.save.status]
                        }}</span>
                        <button v-if="save_error" class="board-btn" @click="desk.save_now(current.key)">Retry</button>

                        <ToolButton :icon="mdiUndo" label="Undo" :disabled="!editor?.previous || locked" @click="restore(false)" />
                        <ToolButton
                            :icon="mdiRedo"
                            label="Redo"
                            :disabled="!editor || !can_redo(editor) || locked"
                            @click="restore(true)"
                        />
                    </template>
                    <ToolButton
                        v-if="!target && current.id"
                        :icon="mdiHistory"
                        label="History"
                        :aria-pressed="history_open"
                        @click="history_open = !history_open"
                    />
                    <ToolButton
                        v-if="can_chat"
                        :icon="mdiMessageTextOutline"
                        :label="chat_name"
                        :caption="!!chats.length"
                        :class="{ wanted: chats.some(({ state }) => state === 'asks') }"
                        :aria-pressed="chatting"
                        @click="chatting ? (chatting = false) : open_chat()"
                    />
                    <template v-if="target && run">
                        <button class="board-btn" :aria-pressed="!list" @click="list = false">Board</button>
                        <button class="board-btn" :aria-pressed="list" @click="list = true">Results</button>
                    </template>
                    <RunBar
                        v-if="!draft"
                        :session_count="target ? live_steps.size : undefined"
                        :book="current"
                        :now="now"
                        :picked="picked"
                        :marked="marked"
                        @select="visit"
                        @close="desk.close_sessions(current.key)"
                        @start="desk.start(current.key)"
                        @stop="desk.stop(current.key)"
                        @leave="desk.leave_run(current.key)"
                        @note="desk.note(current.key, $event)"
                    />
                </template>
                <DraftBar
                    v-if="current && draft"
                    :book="current"
                    :draft="draft"
                    :view="draft_marks"
                    @accept="desk.accept(current.key)"
                    @discard="desk.discard(current.key)"
                    @edit="desk.edit_draft(current.key, $event)"
                />
                <ProposalLine
                    v-for="proposal in proposed"
                    :key="proposal.key"
                    :proposal="proposal"
                    :looking="reviewed?.key === proposal.key"
                    :chat="chat_of(proposal.draft) !== undefined"
                    @accept="desk.accept(proposal.key)"
                    @join="desk.join(proposal.key, $event)"
                    @dismiss="desk.discard(proposal.key)"
                    @look="look(proposal.key)"
                    @chat="open_chat(chat_of(proposal.draft))"
                />
                <p v-if="save_error" class="wide" role="alert">{{ save_error }} What you wrote is still here.</p>
                <div v-if="conflict" class="wide" role="alert">
                    <p>This playbook was also changed somewhere else. Which one do you want to keep?</p>
                    <button class="board-btn" @click="desk.keep(current!.key, 'mine')">Keep mine, from {{ date(conflict.mine_at) }}</button>
                    <button class="board-btn" @click="desk.keep(current!.key, 'theirs')">
                        Keep the other, from {{ date(conflict.theirs.updated_at) }}
                    </button>
                </div>
                <p v-if="trouble" class="wide" role="alert">{{ trouble }}</p>
                <DescribePlaybook
                    v-if="describing"
                    v-model:about="about"
                    :books="view.books"
                    :directories="view.directories"
                    :describe="desk.describe"
                    @close="describing = false"
                    @open="open_session"
                />
            </div>
            <div v-if="!target && editor && !run && !reading" class="bar tools">
                <ToolButton
                    :icon="list ? mdiViewDashboardOutline : mdiFormatListBulleted"
                    :label="list ? 'Board' : 'List'"
                    :aria-pressed="list"
                    @click="list = !list"
                />
                <ToolButton
                    :icon="mdiSelectMultiple"
                    label="Select multiple"
                    :aria-pressed="multiple"
                    :disabled="locked"
                    @click="multiple = !multiple"
                />
                <ToolButton :icon="mdiContentCopy" label="Copy" :disabled="locked || !selected.length" @click="copy" />
                <ToolButton :icon="mdiContentPaste" label="Paste" :disabled="locked || !clipboard.length" @click="paste_steps" />
                <ToolButton
                    :icon="mdiTrashCanOutline"
                    label="Delete"
                    hint="Delete selection"
                    class="danger"
                    :disabled="!selection.length || locked"
                    @click="erase"
                />
                <ToolButton
                    :icon="mdiAutoFix"
                    label="Tidy"
                    caption
                    class="secondary"
                    hint="Tidy · Arrange steps by dependency and fit the board"
                    :disabled="locked || !steps.length"
                    @click="arrange"
                />
                <div class="modes" role="group" aria-label="Concurrent runs">
                    <ToolButton
                        :icon="mdiLockOutline"
                        label="One at a time"
                        caption
                        :aria-pressed="!editor.body.parallel"
                        :disabled="locked"
                        @click="editor.body.parallel && change(parallel_runs(editor, false))"
                    />
                    <ToolButton
                        :icon="mdiCallSplit"
                        label="Parallel"
                        caption
                        class="secondary"
                        hint="Allow multiple runs to work in the same directories"
                        :aria-pressed="!!editor.body.parallel"
                        :disabled="locked"
                        @click="!editor.body.parallel && change(parallel_runs(editor, true))"
                    />
                </div>
                <div class="learning" role="group" aria-label="After a run">
                    <strong>After a run</strong>
                    <button
                        v-for="mode in ['ask', 'auto'] as const"
                        :key="mode"
                        class="board-btn"
                        :title="
                            mode === 'ask'
                                ? 'Choose what to keep after each run'
                                : 'Automatically add recurring caveats and repeated sub-steps'
                        "
                        :aria-pressed="editor.body.learn === mode"
                        :disabled="locked"
                        @click="editor.body.learn !== mode && change(after_run(editor, mode))"
                    >
                        {{ mode === 'ask' ? 'I CHOOSE' : 'UPDATE ITSELF' }}
                    </button>
                </div>
            </div>
            <div class="ground" :style="dots" @dragover.prevent @drop.prevent="drop($event)">
                <ol v-if="showing_list" aria-label="Playbook steps">
                    <li v-for="(item, index) in steps" :key="item.id">
                        <button
                            :data-step="item.id"
                            :aria-pressed="selection.includes(item.id)"
                            @click="press_step(item.id, $event)"
                            @drop.stop.prevent="drop($event, item.id)"
                        >
                            <strong>{{ item.title }}</strong>
                            <template v-if="run">
                                · {{ run.steps[index].state }}
                                <small>{{ going_for(run.steps[index], run.ended_at ?? now) }}</small>
                                <span v-if="run.steps[index].result">{{ run.steps[index].result }}</span>
                            </template>
                            <template v-else> · {{ item.kind === 'agent' ? item.directory : 'You' }}</template>
                            <span v-if="!run && item.after.length">After {{ item.after.map(title).join(', ') }}</span>
                            <span v-for="loop in loops.filter((one) => one.step === item.id)" :key="loop.step"
                                >↻ {{ run ? loop_readout(loop, run).text : loop_text(loop, steps) }}</span
                            >
                        </button>
                    </li>
                </ol>
                <VueFlow
                    v-show="!showing_list"
                    :nodes="nodes"
                    :select-nodes-on-drag="false"
                    :edges="edges"
                    :delete-key-code="null"
                    :nodes-draggable="!locked"
                    :nodes-connectable="!locked"
                    :elements-selectable="false"
                    :nodes-focusable="false"
                    :min-zoom="0.1"
                    :max-zoom="2"
                    @nodes-initialized="initialized"
                    @nodes-change="measure_cards"
                    @node-drag-stop="move"
                    @connect="link($event.source, $event.target)"
                    @edge-click="select_line($event.edge.id)"
                    @pane-click="select('')"
                >
                    <template #node-step="{ id, data, sourcePosition }">
                        <div :data-step="id" @drop.stop.prevent="drop($event, id)">
                            <PlaybookStep
                                :step="data"
                                :inspect="!!target"
                                :reverse="sourcePosition === Position.Left"
                                :step_number="wrapped ? steps.findIndex((item) => item.id === id) + 1 : undefined"
                                :width="widths.get(id) ?? STEP_WIDTH"
                                :zoom="viewport.zoom"
                                @resize="resize(id, $event)"
                                @resized="save_widths"
                                :picked="selection.includes(id)"
                                :progress="progress.get(id)"
                                :now="run?.ended_at ?? now"
                                :room="room.get(id) ?? 0"
                                :busy="!!current?.acting"
                                :draft="draft?.of ? marks.get(id) : undefined"
                                :loop="loop_marks.get(id)"
                                :marked="data.kind === 'agent' && data.directory === marked"
                                :proposed="proposed_marks.get(id)"
                                :joined="joined.has(id)"
                                @select="press_step(id, $event)"
                                @done="current && desk.act(current.key, id, 'done')"
                            />
                        </div>
                    </template>
                    <template #edge-loop="arrow">
                        <LoopArrow
                            :source="arrow.source"
                            :target="arrow.target"
                            :cards="arrow.data.cards"
                            :readout="arrow.data.readout"
                            :ghost="arrow.data.ghost"
                            :picked="picked === arrow.id"
                            @select="select_line(arrow.id)"
                        />
                    </template>
                    <template #node-ghost="{ data }">
                        <GhostStep
                            :ghost="data.ghost"
                            :proposal="data.proposal"
                            :width="STEP_WIDTH"
                            :picked="looking?.key === data.proposal.key && looking?.step === data.ghost.of"
                            @look="look(data.proposal.key, data.ghost.of)"
                            @accept="desk.accept(data.proposal.key)"
                            @join="desk.join(data.proposal.key, $event)"
                            @dismiss="desk.discard(data.proposal.key)"
                        />
                    </template>
                </VueFlow>
                <StarterOffer
                    v-if="!target && unstarted"
                    :key="current?.key"
                    :directories="view.directories"
                    :marked="marked"
                    :look_up="desk.look_up"
                    @make="begin"
                >
                    {{
                        current
                            ? 'Drag a directory here to add your first step, or start with one of these.'
                            : 'No playbooks yet. Start with one of these, press + New for an empty one, or DESCRIBE IT to have one written.'
                    }}
                </StarterOffer>
                <p v-if="target && !body && !said && !trouble" class="error" role="status">Loading playbook…</p>
                <p v-if="error && !refused" class="error" role="alert">{{ error }}</p>
                <p v-else-if="said" class="error" role="status">{{ said }}</p>
            </div>
            <div class="bar foot">
                <span>{{
                    target
                        ? 'Select a step to see its details.'
                        : run || reading
                          ? 'Layout locked'
                          : list
                            ? 'Choose a step to edit what it runs after.'
                            : 'Drag between dots to connect steps.'
                }}</span>
                <template v-if="!showing_list">
                    <ToolButton
                        v-if="(target || run) && steps.length > 1"
                        :icon="mdiViewGridOutline"
                        label="Wrap"
                        caption
                        :aria-pressed="wrapped"
                        :hint="wrapped ? 'Restore the original layout' : 'Wrap steps into rows and fit the board'"
                        @click="wrapped = !wrapped"
                    />
                    <button class="board-btn" aria-label="Zoom out" @click="zoomOut()">−</button>
                    <button class="board-btn" :aria-label="Math.round(viewport.zoom * 100) + '% · Reset zoom'" @click="zoomTo(1)">
                        {{ Math.round(viewport.zoom * 100) }}%
                    </button>
                    <button class="board-btn" aria-label="Zoom in" @click="zoomIn()">+</button>
                    <ToolButton :icon="mdiFitToScreenOutline" label="Fit" @click="fit()" />
                </template>
            </div>
            <PlaybookChat
                v-if="chatting && can_chat"
                :key="current!.key"
                v-model:session="chat_session"
                :about="asked[current!.key] ?? ''"
                :book="current!"
                :chats="chats"
                :proposals="proposed.map(({ key, draft }) => ({ key, by: chat_of(draft) }))"
                :directories="chat_directories"
                :desk="desk"
                @update:about="asked[current!.key] = $event"
                @open="open_session"
                @look="show_proposal"
                @resize="resizing = true"
                @close="chatting = false"
            />
        </section>
        <RunHistory
            v-if="history_open && current?.id"
            :key="current.key"
            class="details"
            :book="current"
            :desk="desk"
            @close="history_open = false"
        />
        <div v-else-if="reviewed" class="details run-details">
            <ProposalHands
                :proposal="reviewed"
                @accept="desk.accept(reviewed.key)"
                @join="desk.join(reviewed.key, $event)"
                @dismiss="desk.discard(reviewed.key)"
            />
            <DraftPanel :view="reviewed.view" :fresh="false" :picked="looking?.step" @select="look(reviewed.key, $event)" />
        </div>
        <div v-else-if="run && current" :key="run.id + run.state" class="details run-details">
            <nav v-if="target && step && steps.length > 1" aria-label="Step navigation">
                <h2>Step {{ step_index + 1 }} of {{ steps.length }}</h2>
                <button class="board-btn" aria-label="Previous step" @click="adjacent_step(-1)">←</button>
                <button class="board-btn" aria-label="Next step" @click="adjacent_step(1)">→</button>
            </nav>
            <LearnedPanel
                v-if="run.state !== 'open' && (!target || run.learned.length || run.taught.length)"
                :book="current"
                :run="run"
                :desk="desk"
            />
            <RunStepPanel
                v-if="step && run_step"
                :key="step.id"
                :step="step"
                :progress="run_step"
                :loop="run_loop"
                :now="run.ended_at ?? now"
                :open="run.state === 'open'"
                :busy="!!current.acting"
                @act="(action, text) => desk.act(current!.key, step!.id, action, text)"
                @visit="visit_session(step.id)"
            />
            <RunTiming v-if="target" :run="run" :now="now" :picked="picked" @select="select" />
        </div>
        <div v-else-if="reading" class="details run-details">
            <DraftPanel v-if="draft_marks" :view="draft_marks" :fresh="!draft?.of" :picked="picked" @select="visit" />
        </div>
        <StepPanel
            v-else-if="!target && !run && step && current"
            :key="current.key + '/' + step.id"
            class="details"
            :step="step"
            :steps="steps"
            :directories="view.directories"
            :offered="step.kind === 'agent' ? view.skills.get(step.directory) : undefined"
            @look_up="desk.look_up"
            @repeat="repeat(step.id, $event)"
            @change="(next, typing) => editor && apply(change_step(editor, next, typing))"
            :choices="choices"
            :refused="refused"
            @after="run_after"
            @again="set_loop(step.id, $event)"
        />
        <aside v-else-if="target && step" class="details">
            <h2>{{ step.kind }} step</h2>
            <h3>{{ step.title }}</h3>
            <p v-if="step.kind === 'agent'">{{ step.instruction }}</p>
        </aside>
        <aside v-else class="details">
            <template v-if="selected.length > 1">
                <h2>{{ selected.length }} steps selected</h2>
                <p>Drag a selected step or use the arrow keys to move the group.</p>
                <button
                    class="board-btn"
                    @click="
                        multiple = false;
                        select('');
                    "
                >
                    Clear selection
                </button>
            </template>
            <template v-else>
                <h2>{{ loop_line ? 'Loop' : picked ? 'Connection' : 'Step details' }}</h2>
                <p v-if="line">{{ title(line.source) }} → {{ title(line.target) }}</p>
                <template v-else-if="loop_line">
                    <p>{{ loop_text(loop_line.loop, steps) }}</p>
                    <div class="presses">
                        <button class="board-btn" @click="select(loop_line.source)">Change it</button>
                        <button class="board-btn" @click="erase">Take the loop off</button>
                    </div>
                </template>
                <p v-else>Pick a step on the board to see its details.</p>
            </template>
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
.presses {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
}
.presses button {
    padding: 8px 10px;
}
section {
    min-width: 0;
    grid-template-columns: minmax(0, 1fr);
    overflow-wrap: anywhere;
    display: grid;
    grid-template-rows: auto minmax(0, 1fr) auto auto;
    min-height: 0;
}
section:has(.tools) {
    grid-template-rows: auto auto minmax(0, 1fr) auto auto;
}
.run-details {
    overflow: auto;
}
.modes {
    display: inline-flex;
    margin-left: auto;
}
.modes .tool:first-child {
    border-radius: 6px 0 0 6px;
}
.modes .tool:last-child {
    border-radius: 0 6px 6px 0;
}
.modes .tool[aria-pressed='false'] {
    color: var(--muted);
    background: transparent;
    border-color: var(--line);
}
.learning {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
    font-size: 13px;
    color: var(--muted);
}
.bar .learning strong {
    font-size: inherit;
    margin: 0 4px 0 0;
}
.learning .board-btn {
    font-size: 11px;
    letter-spacing: 0.04em;
    border-radius: 6px;
}
.bar.tools {
    padding-block: 6px;
}
.learning [aria-pressed='true'],
ol button[aria-pressed='true'] {
    background: var(--tint);
    border-color: var(--accent);
    color: var(--accent);
}
ol {
    box-sizing: border-box;
    height: 100%;
    margin: 0;
    padding: 12px 20px 12px 44px;
    overflow: auto;
    background: var(--ground);
}
ol button {
    width: 100%;
    padding: 12px;
    margin: 4px 0;
    background: var(--paper);
    border: 1px solid var(--line);
    color: inherit;
    font: inherit;
    cursor: pointer;
    text-align: left;
    overflow-wrap: anywhere;
    border-radius: 5px;
}
ol span {
    display: block;
    margin-top: 4px;
    color: var(--muted);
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
.bar .wanted,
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
.bar button:not(.tool) {
    padding: 7px 10px;
}
.bar > button:not(.tool)[aria-pressed='true'] {
    color: var(--accent);
    background: var(--tint);
    border-color: var(--accent);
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
.ground :deep(.vue-flow__handle.source),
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
.ground :deep(.vue-flow__edge.ghost-line .vue-flow__edge-path) {
    stroke-dasharray: 6 5;
    opacity: 0.6;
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
        min-height: 540px;
        order: -1;
    }
    .ground {
        min-height: 360px;
    }
}
.workspace.embedded {
    display: grid;
    height: 100%;
    grid-template-columns: minmax(0, 1fr) clamp(265px, 30cqw, 380px);
    grid-template-rows: minmax(0, 1fr);
}
.embedded .details {
    grid-column: 2;
    overflow-wrap: anywhere;
}
.embedded section,
.embedded .ground {
    min-height: 0;
}
.embedded nav {
    display: flex;
    align-items: center;
    gap: 6px;
}
.embedded nav h2 {
    margin-right: auto;
}
.embedded small {
    float: right;
    font: 12px var(--fui-mono);
}
.embedded .run-details {
    display: grid;
    grid-auto-rows: max-content;
    align-content: start;
    gap: 20px;
}
.embedded .run-details :deep(.learned) {
    order: 1;
    border-top: 1px solid var(--line);
    padding-top: 18px;
    border-bottom: none;
}
.embedded .bar strong {
    font-size: 20px;
}
@container (max-width: 720px) {
    .workspace.embedded {
        display: block;
        height: auto;
    }
    .embedded .bar strong {
        flex-basis: 100%;
    }
    .embedded section {
        height: max(460px, 62dvh);
    }
    .embedded section.wrapped {
        height: max(460px, 76dvh);
    }
    .embedded .details {
        border-top: 1px solid var(--line);
    }
}
@container (max-width: 520px) {
    .embedded .foot > span {
        display: none;
    }
    .embedded .foot {
        justify-content: center;
    }
}
</style>
