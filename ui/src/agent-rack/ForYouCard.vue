<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue';
import { z } from 'zod';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import type { OfficeRack } from '../engine/terminal/agent-office-link.ts';
import CanvasResizableSection from './CanvasResizableSection.vue';
import { decision_secret_cache, decision_secret_headers, with_decision_secret } from './decision-secret.ts';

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
const inbox = shallowRef<z.infer<typeof listing>>();
const error = ref('');
const saving = ref(false);
const folded = ref(true);
/** The tasks whose context is unfolded: what the agent said before it asked. */
const unfolded = ref(new Set<number>());
const disabled = computed(() => props.stale || !props.rack?.reachable || props.rack.frozen);
type Source = { session: string; label: string };

// CLOSED restores the lineage even when a new session has claimed the old name.
// Only unstamped sessions use their name as identity.
const data = computed(() => {
    if (!inbox.value) return undefined;
    const live = new Map<string, Source>();
    for (const row of props.rack?.sessions ?? []) {
        if (row.live) live.set(row.lineage?.id ?? `name:${row.session}`, { session: row.session, label: row.auto_name || row.session });
    }
    const groups = new Map<string, Source & { items: Item[] }>();
    const completed: { item: Item; label: string }[] = [];
    let requested = 0;
    let open = 0;
    for (const [index, item] of inbox.value.items.entries()) {
        const key = item.lineage ?? `name:${item.session}`;
        const source = live.get(key);
        if (!source) continue;
        // OperatorTasks.view orders newest first, so the first requested rows belong to the bridge's local day.
        if (index < inbox.value.requested) requested++;
        if (item.done !== null) {
            completed.push({ item, label: source.label });
            continue;
        }
        open++;
        let group = groups.get(key);
        if (!group) {
            group = { ...source, items: [] };
            groups.set(key, group);
        }
        group.items.push(item);
    }
    return open || completed.length ? { groups, completed, open, requested } : undefined;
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
        inbox.value = body;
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
    <section v-if="data || error" class="for-you" aria-label="For you">
        <button v-if="data" class="heading" type="button" :aria-expanded="!folded" @click="folded = !folded">
            <span aria-hidden="true">{{ folded ? '▸' : '▾' }}</span>
            <strong>FOR YOU</strong>
            <b>{{ data.open }} open</b>
            <span>{{ data.requested }} requested today</span>
        </button>
        <p v-if="error" role="alert">{{ error }} <button type="button" @click="refresh">Refresh</button></p>
        <CanvasResizableSection
            v-if="!folded && data"
            v-slot="{ resized }"
            section="for_you"
            label="Task list"
            default_height="auto"
            @dragging="emit('dragging', $event)"
        >
            <div class="list" :class="{ 'list--auto': !resized }">
                <div v-for="[key, group] in data.groups" :key="key" class="group">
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
                        <button type="button" class="session" :disabled="disabled" @click="emit('select', group.session)">
                            {{ group.label }} <span aria-hidden="true">↗</span>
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
                            type="button"
                            class="task"
                            :disabled="disabled"
                            :title="'Show where this was asked in ' + group.label"
                            @click="emit('find', group.session, item.text)"
                        >
                            {{ item.text }}
                        </button>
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
                <details v-if="data.completed.length" class="done">
                    <summary>{{ data.completed.length }} completed today</summary>
                    <p v-for="{ item, label } in data.completed" :key="item.id">
                        ✓ {{ label }} · {{ item.text }}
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
    padding: 3px 0;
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
