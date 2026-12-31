<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import {
    mdiViewColumnOutline,
    mdiFullscreen,
    mdiCubeOutline,
    mdiBellOffOutline,
    mdiBellOutline,
    mdiAppleKeyboardCommand,
    mdiArrowULeftTop,
} from '../config/icons.ts';
import { request_reason } from './family-fold.ts';
import { led_run, open_decisions } from './lead-client.ts';
import type { RackPayload } from './rack-transport.ts';
import { cohort_label_for, type RackSession } from '../engine/terminal/multi-terminal-layout.ts';

const props = defineProps<{
    rack: RackPayload | null;
    wide_office: boolean;
    focus: boolean;
    columns: boolean;
    quiet: boolean;
    saved: boolean;
}>();
const emit = defineEmits<{
    select: [session: string];
    office: [];
    focus: [];
    columns: [];
    quiet: [];
    save: [];
    restore: [];
    history: [query: string];
}>();
const live = computed(() => props.rack?.sessions.filter((s) => s.live) ?? []);
const disabled = computed(() => !props.rack?.reachable || props.rack.attached === false);
const previous = ref<string[]>([]);
function identity(s: RackSession): string {
    return JSON.stringify([s.session, s.created_at]);
}
const current = computed(() => live.value.find((s) => s.session === props.rack?.focused));
watch(
    () => current.value && identity(current.value),
    (key, old) => {
        if (old && key !== old) previous.value = [old, ...previous.value.filter((v) => v !== old)].slice(0, 8);
    }
);
const recent = computed(() =>
    previous.value.flatMap((key) => live.value.filter((s) => s !== current.value && identity(s) === key)).slice(0, 3)
);
const name = (s: RackSession) => s.auto_name || s.session;

const requests = computed(() => {
    const data = props.rack;
    if (!data) return [];
    return live.value.flatMap((s) => {
        const run = led_run(data.lead, s.lead);
        const decisions = run ? open_decisions(run) : [];
        const reason = decisions.length ? 'Decision' : request_reason(s, data.task_groups);
        if (!reason) return [];
        // A settings request is one ask by its id, and hides nothing else that the session waits for.
        const beside = s.asks_settings ? request_reason({ ...s, asks_settings: undefined }, data.task_groups) : null;
        const ask = [identity(s), reason, s.message, decisions, s.open_work, s.work_done, s.asks_settings, beside];
        return [{ s, reason, key: JSON.stringify(ask) }];
    });
});
// Reviewed is local to this window and this outstanding ask. No acknowledgement is sent to the agent.
const seen = ref(new Set<string>());
const chosen = ref<string[]>([]);
const pending = computed(() => requests.value.filter((item) => !seen.value.has(item.key)));
watch(requests, (items) => {
    const keys = new Set(items.map((item) => item.key));
    for (const key of seen.value) if (!keys.has(key)) seen.value.delete(key);
    chosen.value = chosen.value.filter((key) => keys.has(key));
});
function mark_reviewed(): void {
    for (const key of chosen.value) seen.value.add(key);
    chosen.value = [];
}
const dialog = ref<HTMLDialogElement | null>(null);
const search = ref<HTMLInputElement | null>(null);
const query = ref('');
const queue = ref(false);
function show(asks: boolean): void {
    queue.value = asks;
    query.value = '';
    chosen.value = [];
    dialog.value?.showModal();
    if (!asks) void nextTick(() => search.value?.focus());
}
function select(s?: RackSession): void {
    if (!s || disabled.value || !live.value.includes(s)) return;
    dialog.value?.close();
    emit('select', s.session);
}
const actions = computed(() => [
    { label: 'Office', run: () => emit('office') },
    { label: 'Focus terminal', run: () => emit('focus') },
    { label: 'Toggle 3 columns', run: () => emit('columns') },
    { label: 'Needs you', run: () => show(true) },
    { label: props.quiet ? 'Turn off quiet mode' : 'Quiet mode', run: () => emit('quiet') },
    { label: 'Save project layout', run: () => emit('save') },
    ...(props.saved ? [{ label: 'Restore project layout', run: () => emit('restore') }] : []),
]);
const results = computed(() => {
    const text = query.value.trim().toLowerCase();
    const sessions = live.value.filter((s) => [s.session, s.auto_name, s.repo, s.cwd].some((value) => value?.toLowerCase().includes(text)));
    return [
        ...sessions.map((s) => ({ label: name(s), hint: cohort_label_for(s), blocked: disabled.value, run: () => select(s) })),
        ...actions.value
            .filter((item) => item.label.toLowerCase().includes(text))
            .map((item) => ({ ...item, hint: 'Action', blocked: false })),
        { label: 'Search conversation history', hint: 'History', blocked: false, run: () => emit('history', query.value) },
    ];
});
function run(item: (typeof results.value)[number]): void {
    if (item.blocked) return;
    dialog.value?.close();
    item.run();
}
function on_key(event: KeyboardEvent): void {
    if (event.defaultPrevented || event.altKey || event.repeat || document.querySelector('dialog[open]')) return;
    const target = event.target;
    if (target instanceof HTMLElement && (target.isContentEditable || target.closest('input,textarea,select,canvas,[role=textbox]')))
        return;
    if (event.ctrlKey || event.metaKey) {
        if (event.key.toLowerCase() !== 'k') return;
        show(false);
    } else if (event.key === '3') emit('columns');
    else if (event.key === '/') show(false);
    else if (event.shiftKey && event.key.toLowerCase() === 'p') select(recent.value[0]);
    else if (event.key === 'Escape' && props.focus) emit('focus');
    else return;
    event.preventDefault();
}
onMounted(() => window.addEventListener('keydown', on_key));
onBeforeUnmount(() => window.removeEventListener('keydown', on_key));
</script>
<template>
    <nav class="workspace" aria-label="Rack views">
        <button type="button" :aria-pressed="wide_office" @click="emit('office')" title="Expand the Office and canvas">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiCubeOutline" /></svg>Office
        </button>
        <button type="button" :aria-pressed="focus" @click="emit('focus')" title="Toggle terminal focus">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiFullscreen" /></svg>Focus
        </button>
        <button type="button" class="asks" @click="show(true)">
            Needs you <b>{{ pending.length }}</b>
        </button>
        <slot />
        <button
            type="button"
            class="columns"
            aria-label="3 columns"
            :aria-pressed="columns"
            @click="emit('columns')"
            title="Toggle 3 columns (3)"
        >
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiViewColumnOutline" /></svg><span>3 columns</span>
        </button>
        <button
            type="button"
            class="quiet"
            :aria-pressed="quiet"
            title="Quiet mode · reduce visual alerts"
            aria-label="Quiet mode"
            @click="emit('quiet')"
        >
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="quiet ? mdiBellOffOutline : mdiBellOutline" /></svg>
        </button>
        <button type="button" aria-label="Commands" title="Find sessions and commands (/)" @click="show(false)">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiAppleKeyboardCommand" /></svg>
        </button>
    </nav>
    <nav v-if="recent.length && !focus" class="recent" aria-label="Recent sessions">
        <button type="button" title="Previous session (Shift+P)" :disabled="disabled" @click="select(recent[0])">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiArrowULeftTop" /></svg>Previous
        </button>
        <button v-for="s of recent" :key="s.session" type="button" :title="s.session" :disabled="disabled" @click="select(s)">
            <span>{{ name(s) }}</span>
        </button>
    </nav>
    <dialog ref="dialog" class="chooser" :aria-label="queue ? 'Needs you' : 'Commands'">
        <header>
            <strong>{{ queue ? 'Needs you' : 'Commands' }}</strong><button type="button" aria-label="Close" @click="dialog?.close()">
                ✕
            </button>
        </header>
        <template v-if="queue">
            <p v-if="!requests.length">No requests waiting.</p>
            <template v-else>
                <p>Marking requests reviewed only updates this window. It sends no replies.</p>
                <div class="batch">
                    <button
                        type="button"
                        :disabled="!pending.length"
                        @click="chosen = chosen.length === pending.length ? [] : pending.map((item) => item.key)"
                    >
                        {{ chosen.length && chosen.length === pending.length ? 'Clear selection' : 'Select all' }}
                    </button>
                    <button type="button" :disabled="!chosen.length" @click="mark_reviewed">Mark reviewed ({{ chosen.length }})</button>
                    <button v-if="seen.size" type="button" @click="seen.clear()">Reset reviewed</button>
                </div>
                <div v-for="{ s, reason, key } of requests" :key="key" class="request">
                    <input v-model="chosen" type="checkbox" :aria-label="name(s)" :value="key" :disabled="seen.has(key)" />
                    <div>
                        <small>{{ seen.has(key) ? 'Reviewed' : reason }} · {{ cohort_label_for(s) || s.session }}</small>
                        <div>{{ name(s) }}</div>
                        <p v-if="s.message">{{ s.message }}</p>
                    </div>
                    <button type="button" :disabled="disabled" @click="select(s)">Open</button>
                </div>
            </template>
        </template>
        <template v-else>
            <input
                ref="search"
                v-model="query"
                type="search"
                aria-label="Search sessions and commands"
                placeholder="Search sessions and commands…"
                @keydown.enter.prevent="run(results[0])"
            />
            <button v-for="(item, i) of results" :key="i" type="button" class="result" :disabled="item.blocked" @click="run(item)">
                <span>{{ item.label }}</span><small>{{ item.hint }}</small>
            </button>
        </template>
    </dialog>
</template>
<style scoped>
.workspace,
.recent,
.chooser {
    font:
        14px/1.35 system-ui,
        sans-serif;
    color: #dae3ee;
    background: #191e26;
}
.workspace,
.recent {
    position: absolute;
    left: var(--rail);
    right: 0;
    display: flex;
    align-items: center;
    gap: 4px;
    padding: 0 10px;
    box-sizing: border-box;
    overflow: auto;
    scrollbar-width: thin;
    container-type: inline-size;
}
.workspace {
    top: 0;
    height: var(--tools);
    border-bottom: 1px solid #36404b;
}
.recent {
    bottom: 0;
    height: 36px;
    background: #161c24;
    border-top: 1px solid #303640;
}
button {
    font: inherit;
    font-weight: 550;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    color: inherit;
    border: 1px solid transparent;
    border-radius: 6px;
    background: transparent;
    padding: 6px 9px;
    white-space: nowrap;
    cursor: pointer;
}
button:disabled {
    opacity: 0.5;
    cursor: default;
}
button:hover:enabled,
.result:first-of-type,
button[aria-pressed='true'] {
    background: #303945;
    color: white;
}
svg {
    width: 18px;
    height: 18px;
    fill: currentColor;
    flex: none;
}
.asks b {
    color: #ffbe68;
    background: #443629;
    border-radius: 5px;
    padding: 1px 6px;
}
.columns {
    margin-left: auto;
    border-color: #425064;
}
.columns[aria-pressed='true'],
.quiet[aria-pressed='true'] {
    background: #23403c;
    color: #91ffda;
    border-color: #579888;
}
.recent button {
    min-width: 0;
    color: #c2cedd;
    padding: 3px 8px;
    font-size: 13px;
}
.recent button:first-child {
    flex: none;
    border-right: 1px solid #485264;
    border-radius: 0;
}
button span,
small {
    overflow: hidden;
    text-overflow: ellipsis;
}
@container (max-width:590px) {
    button {
        padding-inline: 5px;
        font-size: 13px;
    }
    .workspace button:nth-child(-n + 2) svg,
    .columns span {
        display: none;
    }
}
.chooser {
    color-scheme: dark;
    width: min(500px, 85vw);
    max-height: 75vh;
    padding: 16px;
    border-radius: 12px;
    border: 1px solid #475364;
    overflow: auto;
}
.chooser::backdrop {
    background: #06090fbf;
}
.chooser header,
.request,
.batch {
    display: flex;
    align-items: center;
    gap: 10px;
}
.chooser header {
    font-size: 18px;
    justify-content: space-between;
}
.chooser input[type='search'] {
    width: 100%;
    background: #0e141d;
    color: inherit;
    padding: 12px;
    margin: 10px 0;
    border: 1px solid #475364;
    border-radius: 6px;
    font: inherit;
}
.chooser p {
    color: #bac6d6;
    overflow-wrap: anywhere;
}
.result {
    width: 100%;
    justify-content: space-between;
    padding: 10px;
}
.result small {
    color: #aebacd;
    max-width: 43%;
}
.batch {
    flex-wrap: wrap;
    margin-bottom: 10px;
}
.request {
    padding: 14px 0;
    border-top: 1px solid #36404d;
    overflow-wrap: anywhere;
}
.request input {
    accent-color: #91ffda;
}
.request small {
    color: #ffbe68;
    font-size: 13px;
}
.request p {
    margin: 3px 0;
}
.request button {
    margin-left: auto;
}
.request button,
.batch button {
    background: #293441;
}
</style>
