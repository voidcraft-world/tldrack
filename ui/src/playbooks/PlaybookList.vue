<script setup lang="ts">
import { mdiFolderOutline, mdiRobotOutline, mdiAccountOutline, mdiDragVertical } from '@mdi/js';
import { computed } from 'vue';
import type { Book } from './playbooks-client.ts';

const props = defineProps<{ books: readonly Book[]; shown: Book | null; directories: readonly string[] }>();
const emit = defineEmits<{ select: [key: string]; add: [directory: string | null]; blank: []; duplicate: [] }>();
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
        </div>
        <button
            v-for="book in books"
            :key="book.key"
            class="book"
            :aria-pressed="book.key === shown?.key"
            @click="emit('select', book.key)"
        >
            <strong>{{ book.title }}</strong>
            <span
                >{{ book.steps }} {{ book.steps === 1 ? 'step' : 'steps' }}
                <b v-if="book.state" :class="{ ask: book.state === 'needs you' }">· {{ book.state }}</b></span
            >
            <span v-if="book.last_run">
                Last run · {{ book.last_run.state }} ·
                {{ new Date(book.last_run.ended_at * 1000).toLocaleString(undefined, { dateStyle: 'short', timeStyle: 'short' }) }}
            </span>
        </button>
        <template v-if="shown?.editor && !shown.run">
            <button class="board-btn duplicate" :disabled="!!shown.acting" @click="emit('duplicate')">Duplicate</button>
            <h2 class="add">Add a step</h2>
            <p>Click to add or drag onto the board. Drop a directory on an agent step to copy it.</p>
            <template v-for="(item, index) in tray" :key="item.label">
                <h2 v-if="index === 2">Saved directories</h2>
                <button
                    class="tray"
                    :disabled="!index && !directories.length"
                    :draggable="!!index || !!directories.length"
                    @dragstart="drag($event, item.directory)"
                    @click="emit('add', item.directory)"
                >
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="item.icon" /></svg>
                    {{ item.label }}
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
    justify-content: space-between;
    margin-bottom: 14px;
}
.duplicate {
    margin-top: 6px;
    padding: 7px 10px;
}
h2.add {
    border-top: 1px solid var(--line);
    padding-top: 22px;
    margin-top: 24px;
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
.book[aria-pressed='true'],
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
    margin: 28px 0 14px;
}
svg {
    width: 18px;
    flex: none;
    fill: var(--accent);
}
svg:last-child {
    margin-left: auto;
    fill: var(--muted);
}
</style>
