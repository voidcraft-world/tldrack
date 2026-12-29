<script setup lang="ts">
import ToolButton from './ToolButton.vue';
import {
    mdiContentDuplicate,
    mdiPencilOutline,
    mdiArchiveOutline,
    mdiTrashCanOutline,
    mdiFolderOutline,
    mdiRobotOutline,
    mdiAccountOutline,
    mdiDragVertical,
} from '@mdi/js';
import { computed, watch } from 'vue';
import { useArmedAction } from '../composables/useArmedAction.ts';
import ArchivedPlaybooks from './ArchivedPlaybooks.vue';
import type { Book, Desk, PlaybooksDesk } from './playbooks-client.ts';
import { ARM_MS, DELETE_WARNING, WRITER_WORDS, needs_operator } from './run-view.ts';

const props = defineProps<{
    books: readonly Book[];
    drafts: readonly Book[];
    writers: Desk['writers'];
    /** How many are archived. */
    archived: number;
    desk: PlaybooksDesk;
    shown: Book | null;
    directories: readonly string[];
    /** The one that the pane works in which sent the page here. */
    marked: string | null;
    /** DESCRIBE IT is open. */
    describing: boolean;
}>();
const emit = defineEmits<{
    select: [key: string];
    run: [id: string];
    add: [directory: string | null];
    blank: [];
    describe: [];
    duplicate: [];
    open: [writer: Desk['writers'][number]];
}>();
/** One that was asked about a playbook stays listed after its draft, for the chat on that board. */
const writing = computed(() => props.writers.filter(({ drafted }) => !drafted));
/** A draft can be built on once EDIT FIRST was pressed, and a run not at all. */
const building = computed(() => !!props.shown?.editor && !props.shown.run && (props.shown.draft?.editing ?? true));
const { armed, press, disarm } = useArmedAction(ARM_MS);
watch([() => props.shown?.key, () => props.shown?.acting, building], disarm);
const tray = computed(() => [
    { label: 'Agent', icon: mdiRobotOutline, directory: props.directories[0] },
    { label: 'You', icon: mdiAccountOutline, directory: null },
    ...props.directories.map((directory) => ({ label: directory, icon: mdiFolderOutline, directory })),
]);

function drag(event: DragEvent, directory: string | null) {
    if (!event.dataTransfer) return;
    event.dataTransfer.setData('application/x-playbook-step', directory ?? 'you');
    event.dataTransfer.effectAllowed = 'copy';
}
</script>

<template>
    <aside aria-label="Playbooks and steps">
        <div class="heading">
            <h2>Playbooks</h2>
            <button class="board-btn" @click="emit('blank')">+ New</button>
            <ToolButton
                class="secondary"
                :icon="mdiPencilOutline"
                label="DESCRIBE IT"
                caption
                :aria-expanded="describing"
                @click="emit('describe')"
            />
        </div>
        <section v-if="writing.length" class="writers" aria-label="Being written">
            <h2>Being written · {{ writing.length }}</h2>
            <div v-for="writer in writing" :key="writer.session" class="writer">
                <span
                    ><strong>{{ writer.label ?? writer.session }}</strong>
                    <b :class="{ ask: writer.state === 'asks', idle: writer.state === 'idle' }">{{ WRITER_WORDS[writer.state] }}</b></span
                >
                <button class="board-btn" @click="emit('open', writer)">Open {{ writer.session }}</button>
            </div>
        </section>
        <template v-if="drafts.length">
            <h2>Drafts · {{ drafts.length }}</h2>
            <button
                v-for="book in drafts"
                :key="book.key"
                class="book draft"
                :aria-pressed="book.key === shown?.key"
                @click="emit('select', book.key)"
            >
                <strong>{{ book.title }}</strong>
                <span>{{ book.draft?.of ? `A change to ${book.draft.of.title}` : 'A new playbook' }} · by {{ book.draft?.by }}</span>
            </button>
            <h2 v-if="books.length" class="rest">Saved</h2>
        </template>
        <div v-for="book in books" :key="book.key" class="entry" :class="{ current: book.key === shown?.key }">
            <button class="book" :aria-pressed="book.key === shown?.key" @click="emit('select', book.key)">
                <strong>{{ book.title }}</strong>
                <span
                    >{{ book.steps }} {{ book.steps === 1 ? 'step' : 'steps' }}
                    <b v-if="book.state" :class="{ ask: book.state === 'needs you' }">· {{ book.state }}</b>
                </span>
                <span v-if="book.last_run">
                    Last run · {{ book.last_run.state }} ·
                    {{ new Date(book.last_run.ended_at * 1000).toLocaleString(undefined, { dateStyle: 'short', timeStyle: 'short' }) }}
                </span>
            </button>
            <div v-if="building && shown?.key === book.key && !book.state" class="hands">
                <ToolButton :icon="mdiContentDuplicate" label="Duplicate" :disabled="!!book.acting" @click="emit('duplicate')" />
                <ToolButton
                    :icon="mdiArchiveOutline"
                    class="store"
                    :disabled="!!book.acting"
                    :label="book.acting === 'archive' ? 'ARCHIVING…' : armed === 'archive' ? 'ARCHIVE? PRESS AGAIN' : 'Archive'"
                    :caption="armed === 'archive'"
                    @click="press('archive', () => desk.archive(book.key))"
                />
                <ToolButton
                    :icon="mdiTrashCanOutline"
                    class="danger"
                    :disabled="!!book.acting"
                    :label="book.acting === 'delete' ? 'DELETING…' : armed === 'delete' ? 'DELETE? PRESS AGAIN' : 'Delete playbook'"
                    :caption="armed === 'delete'"
                    @click="press('delete', () => desk.remove(book.key))"
                />
                <p v-if="armed === 'delete'" class="for-good" role="status">{{ DELETE_WARNING }}</p>
            </div>
            <div
                v-if="
                    book.key === shown?.key &&
                    book.open_runs.length &&
                    (book.editor?.body.parallel || book.open_runs.length > 1 || book.run?.body.parallel)
                "
                class="runs"
                role="group"
                aria-label="Active runs"
            >
                <button
                    v-for="item in book.open_runs"
                    :key="item.id"
                    :aria-pressed="item.id === book.run?.id"
                    :title="item.note ?? item.id"
                    :disabled="!!book.acting"
                    @click="emit('run', item.id)"
                >
                    <strong>Run {{ item.seq }}</strong>
                    <b v-if="item.steps.some(needs_operator)" class="ask">Needs you</b>
                    <span>{{ item.note || new Date(item.started_at * 1000).toLocaleTimeString() }}</span>
                </button>
            </div>
        </div>
        <ArchivedPlaybooks v-if="archived" :count="archived" :desk="desk" />
        <template v-if="building">
            <h2 class="add">Add a step</h2>
            <p>Click or drag onto the board. Drop a directory on an agent step to copy it.</p>
            <template v-for="(item, index) in tray" :key="item.label">
                <h2 v-if="index === 2">Saved directories</h2>
                <button
                    class="tray"
                    :class="{ person: index === 1 }"
                    :title="index > 1 ? item.label : undefined"
                    :disabled="!index && !directories.length"
                    :draggable="!!index || !!directories.length"
                    @dragstart="drag($event, item.directory)"
                    @click="emit('add', item.directory)"
                >
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="item.icon" /></svg>
                    <span
                        >{{ item.label }}
                        <template v-if="index > 1 && item.directory === marked"><br /><span class="your-pane">Your pane</span></template>
                    </span>
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiDragVertical" /></svg>
                </button>
            </template>
        </template>
        <template v-else-if="shown?.run">
            <h2 class="add">Playbook run</h2>
            <p>Press a step to open its session on the rack. The steps cannot be edited here.</p>
        </template>
    </aside>
</template>

<style scoped>
aside {
    padding: 16px 14px;
    border-right: 1px solid var(--line);
}
h2 {
    margin: 0;
}
.heading {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 14px;
}
.heading button {
    padding: 6px 8px;
    border-radius: 6px;
    min-height: 32px;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.04em;
}
.heading h2 {
    flex-basis: 100%;
}
.writers {
    margin-bottom: 18px;
}
.writer,
.archived :deep(.row) {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 6px 10px;
    padding: 9px 10px;
    margin: 6px 0;
    border: 1px solid var(--line);
    border-radius: 5px;
    overflow-wrap: anywhere;
}
.writer b {
    display: block;
    font-size: 13px;
}
.writer b.idle {
    color: var(--muted);
}
.draft {
    border: 1px dashed var(--you);
}
h2.rest {
    margin-top: 18px;
}
.entry {
    margin: 5px 0;
    border: 1px solid transparent;
    border-radius: 8px;
}
.entry.current {
    background: var(--tint);
    border-color: var(--accent);
}
.entry .book {
    margin: 0;
    padding: 9px;
    gap: 4px;
}
.current .book {
    border-color: transparent;
    background: transparent;
}
.hands,
.runs {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    padding: 0 8px 8px;
}
.hands .danger {
    margin-left: auto;
}
.hands button {
    max-width: 100%;
}
.runs button {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    justify-content: space-between;
    gap: 4px;
    font: inherit;
    font-size: 13px;
    text-align: left;
    border: 1px solid var(--line);
    border-radius: 5px;
    color: var(--ink);
    background: var(--paper);
    width: 100%;
    padding: 8px;
    cursor: pointer;
}
.runs button[aria-pressed='true'],
.runs button:hover {
    border-color: var(--good);
    color: var(--good);
}
.runs span {
    width: 100%;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    color: var(--muted);
}
.hands .for-good {
    flex-basis: 100%;
    margin: 0;
    color: var(--warn);
}
h2.add {
    border-top: 1px solid var(--line);
    padding-top: 16px;
    margin-top: 16px;
}
p {
    color: var(--muted);
    line-height: 1.5;
    margin: 10px 0 16px;
}
.tray,
.book {
    display: flex;
    width: 100%;
    gap: 6px;
    border: 1px solid transparent;
    padding: 11px 10px;
    margin: 6px 0;
    background: transparent;
    font: inherit;
    color: inherit;
    border-radius: 5px;
    cursor: pointer;
    overflow-wrap: anywhere;
    text-align: left;
}
.book {
    flex-direction: column;
}
.book span {
    color: var(--muted);
    font-size: 13px;
}
b {
    color: var(--good);
    font-weight: 500;
}
b.ask {
    color: var(--warn);
}
.draft[aria-pressed='true'],
.book:hover,
.tray:hover {
    background: var(--tint);
    border-color: var(--accent);
}
.tray {
    align-items: center;
    border-color: var(--line);
    cursor: grab;
    font-family: var(--fui-mono);
    font-size: 13px;
}
.tray + h2 {
    margin: 18px 0 10px;
}
svg {
    width: 18px;
    flex: none;
    fill: var(--accent);
}
.tray.person svg:first-child {
    fill: var(--you);
}
svg:last-child {
    margin-left: auto;
    fill: var(--muted);
}
</style>
