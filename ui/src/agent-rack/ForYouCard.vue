<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue';
import { z } from 'zod';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import type { OfficeRack } from '../engine/terminal/agent-office-link.ts';
import CanvasResizableSection from './CanvasResizableSection.vue';
import { decision_secret_cache, decision_secret_headers, with_decision_secret } from './lead-client.ts';

const props = defineProps<{ origin: string; revision: string; rack: OfficeRack | null; stale?: boolean }>();
const emit = defineEmits<{ select: [session: string]; find: [session: string, text: string]; dragging: [active: boolean] }>();
const task = z.object({
    id: z.int().positive(),
    session: z.string().min(1),
    lineage: z.string().nullable(),
    text: z.string().min(1),
    context: z.string(),
    asked: z.number(),
    done: z.number().nullable(),
});
const listing = z.object({ items: z.array(task), requested: z.int().nonnegative() });
type Item = z.infer<typeof task>;
const data = shallowRef<z.infer<typeof listing>>();
const error = ref('');
const saving = ref(false);
const folded = ref(true);
/** The tasks whose context is unfolded: what the agent said before it asked. */
const unfolded = ref(new Set<number>());
const disabled = computed(() => props.stale || !props.rack?.reachable || props.rack.frozen);
const completed = computed(() => data.value?.items.filter((item) => item.done !== null) ?? []);

function task_source(item: Item) {
    const row = props.rack?.sessions.find((s) => (item.lineage ? s.lineage?.id === item.lineage : s.session === item.session));
    const session = row?.session ?? item.session;
    return { session, label: row?.auto_name || session, live: !!row?.live };
}

const groups = computed(() => {
    const grouped = new Map<string, ReturnType<typeof task_source> & { items: Item[] }>();
    for (const item of data.value?.items ?? []) {
        if (item.done !== null) continue;
        const key = item.lineage ?? item.session;
        let group = grouped.get(key);
        if (!group) {
            group = { ...task_source(item), items: [] };
            grouped.set(key, group);
        }
        group.items.push(item);
    }
    return grouped;
});

const url = (path: string) => props.origin + path;
let request = 0;
async function refresh(): Promise<void> {
    const current = ++request;
    try {
        const response = await local_fetch(url('/inbox/tasks'), { signal: AbortSignal.timeout(5000) });
        const body = response.ok && listing.parse(await response.json());
        if (current !== request) return;
        if (!body) throw new Error();
        data.value = body;
        error.value = '';
    } catch {
        if (current === request) error.value = 'Could not refresh tasks.';
    }
}
watch(() => props.revision, refresh, { immediate: true });

// A session's box ticks the open tasks this page shows for it, in one write: owned by bridge/tldrack/for_you.py — see the note there.
function finish_session(items: Item[]): Promise<void> {
    return send_ticks({ ids: items.map((item) => item.id), done: true }, false);
}

function toggle_context(id: number): void {
    const next = new Set(unfolded.value);
    if (!next.delete(id)) next.add(id);
    unfolded.value = next;
}

function toggle_task(item: Item): Promise<void> {
    return send_ticks({ id: item.id, done: item.done === null }, item.done !== null);
}

async function send_ticks(body: { id: number; done: boolean } | { ids: number[]; done: true }, undo: boolean): Promise<void> {
    if (disabled.value || saving.value) return;
    saving.value = true;
    const before = props.revision;
    try {
        const sent = await with_decision_secret(
            decision_secret_cache(url),
            (secret) =>
                local_fetch(url('/inbox/tasks'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', ...decision_secret_headers(secret) },
                    body: JSON.stringify(body),
                    signal: AbortSignal.timeout(5000),
                }),
            (response) => response.status === 403
        );
        if (!sent.ok || !sent.result.ok) throw new Error();
        const { changed } = z.object({ ok: z.literal(true), changed: z.boolean() }).parse(await sent.result.json());
        if (before === props.revision) await refresh();
        if (!changed && undo) error.value = 'This task has changed since completion. Check the latest request.';
    } catch {
        error.value = 'Could not confirm the change. Refresh and try again.';
    } finally {
        saving.value = false;
    }
}
</script>

<template>
    <section v-if="data?.items.length || error" class="for-you" aria-label="For you">
        <button v-if="data" class="heading" type="button" :aria-expanded="!folded" @click="folded = !folded">
            <span aria-hidden="true">{{ folded ? '▸' : '▾' }}</span>
            <strong>FOR YOU</strong>
            <b>{{ data.items.length - completed.length }} open</b>
            <span>{{ data.requested }} requested today</span>
        </button>
        <p v-if="error" role="alert">{{ error }} <button type="button" @click="refresh">Refresh</button></p>
        <CanvasResizableSection
            v-if="!folded && data?.items.length"
            v-slot="{ resized }"
            section="for_you"
            label="Task list"
            default_height="auto"
            @dragging="emit('dragging', $event)"
        >
            <div class="list" :class="{ 'list--auto': !resized }">
                <div v-for="[key, group] in groups" :key="key" class="group">
                    <div class="item">
                        <button
                            type="button"
                            role="checkbox"
                            aria-checked="false"
                            :aria-label="`Mark all ${group.items.length} done: ${group.label}`"
                            :title="`Mark all ${group.items.length} done`"
                            :disabled="disabled || saving"
                            @click="finish_session(group.items)"
                        >
                            <span aria-hidden="true">□</span>
                        </button>
                        <button type="button" class="session" :disabled="disabled || !group.live" @click="emit('select', group.session)">
                            {{ group.label }} <span v-if="group.live" aria-hidden="true">↗</span>
                        </button>
                    </div>
                    <div v-for="item in group.items" :key="item.id" class="item">
                        <button
                            type="button"
                            role="checkbox"
                            aria-checked="false"
                            :aria-label="'Mark done: ' + item.text"
                            :disabled="disabled || saving"
                            @click="toggle_task(item)"
                        >
                            <span aria-hidden="true">□</span>
                        </button>
                        <!-- A press goes to where the task was asked: the page opens the session and its
                         terminal marks the text (bridge/tldrack/index_patch.py owns how). -->
                        <button
                            v-if="group.live"
                            type="button"
                            class="task"
                            :disabled="disabled"
                            :title="'Show where this was asked in ' + group.label"
                            @click="emit('find', group.session, item.text)"
                        >
                            {{ item.text }}
                        </button>
                        <span v-else>{{ item.text }}</span>
                        <button
                            v-if="item.context"
                            type="button"
                            class="context"
                            :aria-expanded="unfolded.has(item.id)"
                            :aria-label="'What the agent said before: ' + item.text"
                            title="What the agent said before this"
                            @click="toggle_context(item.id)"
                        >
                            <span aria-hidden="true">{{ unfolded.has(item.id) ? '▾' : '▸' }}</span>
                        </button>
                        <blockquote v-if="item.context && unfolded.has(item.id)">{{ item.context }}</blockquote>
                    </div>
                </div>
                <details v-if="completed.length" class="done">
                    <summary>{{ completed.length }} completed today</summary>
                    <p v-for="item in completed" :key="item.id">
                        ✓ {{ task_source(item).label }} · {{ item.text }}
                        <button
                            type="button"
                            :disabled="disabled || saving"
                            :aria-label="'Undo completion: ' + item.text"
                            @click="toggle_task(item)"
                        >
                            Undo
                        </button>
                    </p>
                </details>
            </div>
        </CanvasResizableSection>
    </section>
</template>

<style scoped>
.for-you {
    --target: 24px;
    font-size: clamp(13px, 9px + 1cqw, 14px);
    color: var(--rack-text);
    background: var(--rack-raised);
    border-left: 2px solid #ffd183;
    overflow-wrap: anywhere;
}
button {
    background: none;
    border: 0;
    font: inherit;
    color: inherit;
    min-height: var(--target);
    outline-offset: -2px;
}
button:enabled,
summary {
    cursor: pointer;
}
button:enabled:hover,
summary:hover {
    background: var(--rack-surface);
}
.heading {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 2px 8px;
    width: 100%;
    padding: 4px 8px;
    color: var(--rack-muted);
}
strong {
    color: var(--rack-text);
}
b,
[role='checkbox'] {
    color: #ffd183;
}
.list {
    height: 100%;
    overflow: auto;
}
.list--auto {
    max-height: 40vh;
}
.group,
.done {
    padding: 1px 4px;
    border-top: 1px solid #ffffff19;
}
.done summary {
    padding-inline: 4px;
    line-height: var(--target);
}
.session {
    font-family: monospace;
    color: var(--color-accent-green);
    text-align: left;
    padding: 0;
}
.done button:enabled {
    color: var(--color-accent-green);
    text-decoration: underline;
}
button:disabled,
.done,
blockquote {
    color: var(--rack-muted);
}
.item {
    display: grid;
    grid-template-columns: var(--target) minmax(0, 1fr) auto;
    column-gap: 4px;
    align-items: start;
    line-height: 1.3;
}
.task {
    text-align: left;
    padding-inline: 0;
}
.task:disabled {
    color: inherit;
}
.context {
    min-width: var(--target);
    color: var(--rack-muted);
}
[role='checkbox'] {
    padding: 0;
    font-size: 1.35em;
    line-height: 1;
}
.task,
.item > span {
    padding-block: 3px;
}
blockquote,
p {
    margin: 2px 4px 4px;
    white-space: pre-wrap;
}
.item > blockquote {
    grid-column: 2 / -1;
}
blockquote {
    padding-left: 10px;
    border-left: 1px solid currentColor;
}
@media (pointer: coarse) {
    .for-you {
        --target: 36px;
    }
}
</style>
