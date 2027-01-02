<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue';
import {
    MAP_DRAFT_MAX,
    MAP_FEATURES_MAX,
    MAP_FEATURE_OVERRIDES_MAX,
    type MapFeatureOverride,
    type MapFeaturesReply,
    type MapPreviewFeaturesReply,
    type MapProposedFeature,
} from '@tldrack/schemas/map-features.ts';
import { MAP_LINE_MAX } from '@tldrack/schemas/project-map.ts';
import { is_local_access_blocked } from '../engine/terminal/local-network-gate.ts';
import { new_press } from '../utils/new-press.ts';
import { MapFailure } from './client.ts';
import { accept_features, feature_names, load_features, preview_features, type Proposal } from './direction.ts';
import { vMarker } from './marker-field.ts';

const { project, version } = defineProps<{ project: string; version: number }>();
const emit = defineEmits<{ close: []; accepted: [version: number]; failed: [error: unknown] }>();
const dialog = ref<HTMLDialogElement>();
const heading = ref<HTMLElement>();
const base = shallowRef<MapFeaturesReply>();
type Row = { id: string; name: string; paths: string; parent: string | null };
const features = ref<Row[]>([]);
const selected = ref<string>();
const current = computed(() => features.value.find((row) => row.id === selected.value));
const destination = ref<string | null>();
const stale = ref(false);
const overrides = ref<MapFeatureOverride[]>([]);
const preview = shallowRef<MapPreviewFeaturesReply>();
const busy = ref(false);
const error = ref('');
const sent = ref(false);
const controller = new AbortController();
const { signal } = controller;
let proposal: Proposal;
let press: string;
const starter = ref(false);
const history = shallowRef<Array<{ features: Row[]; overrides: MapFeatureOverride[]; selected?: string; starter: boolean }>>([]);
const outline = computed(() => {
    const list: { row: Row; ancestors: string[] }[] = [];
    function visit(parent: string | null, ancestors: string[]) {
        for (const row of features.value) {
            if (row.parent !== parent) continue;
            list.push({ row, ancestors });
            visit(row.id, [...ancestors, row.id]);
        }
    }
    visit(null, []);
    return list;
});
const parents = computed(() => {
    const id = selected.value;
    return outline.value.filter(({ row, ancestors }) => id && row.id !== id && !ancestors.includes(id));
});
const children = computed(() => features.value.filter((row) => row.parent === selected.value));
const siblings = computed(() => features.value.filter((row) => row.parent === current.value?.parent));
const parent_choice = computed({
    get: () => (destination.value === undefined ? current.value?.parent : destination.value),
    set(parent: string | null) {
        if (destination.value !== undefined) destination.value = parent;
        else if (current.value) {
            remember();
            current.value.parent = parent;
        }
    },
});
const moved = computed(() => preview.value?.features.filter((row) => row.before && row.before.parent !== row.parent) ?? []);

function label(row: Row) {
    return row.name.trim() || 'Feature ' + (features.value.indexOf(row) + 1);
}

function parent_name(id: string | null, list: MapProposedFeature[]) {
    return id ? feature_names([id], list) : 'Top level';
}

async function run(action: () => Promise<void>) {
    if (busy.value || signal.aborted || document.hidden) return;
    busy.value = true;
    error.value = '';
    try {
        await action();
    } catch (reason) {
        if (signal.aborted) return;
        if (
            is_local_access_blocked(reason) ||
            (reason instanceof MapFailure && ['not_operator', 'off', 'unknown_project', 'unplaced'].includes(reason.code))
        ) {
            emit('failed', reason);
            return;
        }
        if (reason instanceof MapFailure && reason.code === 'stale_rev') {
            stale.value = true;
            error.value = 'Another tab changed the rules. Close and refresh direction.';
        } else if (reason instanceof MapFailure && reason.erased) {
            error.value = reason.erased;
            sent.value = false;
            preview.value = undefined;
        } else if (reason instanceof MapFailure && reason.code === 'invalid')
            error.value = 'Check for duplicate names or rules, invalid paths, overrides or too many patterns.';
        else
            error.value = sent.value
                ? 'Acceptance unconfirmed. Retry the same request or close and refresh to check the latest version.'
                : 'Cannot read this version. Check the rules or cancel and refresh direction in case another tab changed them.';
    } finally {
        busy.value = false;
    }
}

function edit({ id, name, globs, parent }: MapProposedFeature): Row {
    return { id, name, paths: globs.join('\n'), parent: parent ?? null };
}

function select(id?: string) {
    destination.value = undefined;
    selected.value = id;
    void nextTick(() => dialog.value?.querySelector<HTMLInputElement>('.feature-name')?.focus());
}

let typing: EventTarget | null = null;
function remember() {
    typing = null;
    const snapshot = {
        features: features.value.map((row) => ({ ...row })),
        overrides: overrides.value.map((rule) => ({ ...rule, features: [...rule.features] })),
        selected: selected.value,
        starter: starter.value,
    };
    history.value = [...history.value.slice(-19), snapshot];
}

// One undo per text edit, however many keystrokes it takes.
function before_input(event: Event) {
    if (event.target instanceof HTMLSelectElement || event.target === typing) return;
    remember();
    typing = event.target;
}

function undo() {
    const last = history.value.at(-1);
    if (!last) return;
    history.value = history.value.slice(0, -1);
    starter.value = last.starter;
    features.value = last.features;
    overrides.value = last.overrides;
    select(last.selected);
}

function append(name: string, paths: string, parent: string | null) {
    let n = 1;
    while (features.value.some((row) => row.id === 'new-' + n)) n++;
    const row = { id: 'new-' + n, name, paths, parent };
    features.value.push(row);
    return row;
}

function add(parent: string | null = null, suggestion?: MapProposedFeature) {
    remember();
    select(append(suggestion?.name ?? '', suggestion?.globs.join('\n') ?? '', parent).id);
}

const starter_limit = 8;
const suggestions = computed(
    () => base.value?.draft.filter((item) => !features.value.some((row) => row.paths === item.globs.join('\n'))) ?? []
);

// Only a crowded draft needs the bridge to weigh all indexed records. The editor has just one page of paths.
function start_tree(draft: MapProposedFeature[]) {
    void run(async () => {
        if (draft.length <= starter_limit) return group_draft(draft);
        const reply = await preview_features({ project, if_version: version, features: draft, overrides: overrides.value }, signal);
        if (signal.aborted) return;
        reply.features.sort((a, b) => b.holds.records - a.holds.records || b.holds.paths - a.holds.paths);
        group_draft(reply.features.slice(0, starter_limit));
    });
}

function group_draft(draft: MapProposedFeature[]) {
    remember();
    starter.value = true;
    const folders = new Map<string, Row>();
    function named(folder: string, paths: string, parent: string | null) {
        const words = folder
            .replace(/\[([*?[])\]/g, '$1')
            .replace(/[-_]+/g, ' ')
            .trim();
        const plain = [...(words || folder.trim() || 'Folder')]
            .slice(0, MAP_LINE_MAX - 4)
            .join('')
            .trim();
        let name = plain;
        for (let i = 2; features.value.some((row) => row.name === name); i++) name = plain + ' (' + i + ')';
        return append(name, paths, parent);
    }
    const areas = draft
        .filter((item) => item.globs.length)
        .map((item) => ({ parts: item.globs[0].split('/').slice(0, -1), paths: item.globs.join('\n') }));
    while (areas.length > 1 && areas.every(({ parts }) => parts.length && parts[0] === areas[0].parts[0])) {
        for (const { parts } of areas) parts.shift();
    }
    // Never spend a suggestion's place on a grouping row.
    let spare = starter_limit - areas.length;
    for (const { parts, paths } of areas) {
        const root = parts[0] ?? '';
        const group = areas.filter((area) => area.parts[0] === root);
        let folder = folders.get(root);
        const own = group.some((area) => area.parts.length === 1);
        if (!folder && group.length > 1 && (own || spare > 0)) {
            if (!own) spare--;
            folder = named(root, '', null);
            folders.set(root, folder);
        }
        if (folder && parts.length === 1) folder.paths = paths;
        else named(parts.at(-1) || 'Top files', paths, folder?.id ?? null);
    }
    select(features.value[0]?.id);
}

function move(row: Row, offset: number) {
    remember();
    const other = siblings.value[siblings.value.indexOf(row) + offset];
    const from = features.value.indexOf(row);
    const to = features.value.indexOf(other);
    features.value.splice(from, 1);
    features.value.splice(to, 0, row);
}

function remove(row: Row) {
    if (children.value.length && destination.value === undefined) {
        destination.value = row.parent;
        void nextTick(() => dialog.value?.querySelector('select')?.focus());
        return;
    }
    remember();
    for (const child of children.value) child.parent = destination.value ?? null;
    features.value.splice(features.value.indexOf(row), 1);
    for (const rule of overrides.value) rule.features = rule.features.filter((id) => id !== row.id);
    select(row.parent ?? features.value[0]?.id);
}

function show_preview(more = false) {
    void run(async () => {
        if (!more) {
            proposal = {
                project,
                if_version: version,
                features: features.value.map(({ id, name, paths, parent }) => ({
                    id,
                    parent,
                    name: name.trim(),
                    globs: paths.split('\n').filter(Boolean),
                })),
                overrides: overrides.value.map((rule) => ({ ...rule, features: [...rule.features] })),
            };
            press = new_press();
        }
        const reply = await preview_features(proposal, signal, more ? preview.value : undefined);
        if (signal.aborted) return;
        preview.value = reply;
        if (!more) void nextTick(() => heading.value?.focus());
    });
}

function accept() {
    if (!preview.value) return;
    void run(async () => {
        sent.value = true;
        const saved = await accept_features(proposal, press, signal);
        if (!signal.aborted) emit('accepted', saved);
    });
}

function cancel() {
    if (!busy.value || !sent.value) emit('close');
}

onMounted(() => {
    dialog.value?.showModal();
    document.addEventListener(
        'visibilitychange',
        () => {
            if (document.hidden) cancel();
        },
        { signal }
    );
    void run(async () => {
        const reply = await load_features(project, version, signal);
        if (signal.aborted) return;
        base.value = reply;
        features.value = reply.features.map(edit);
        selected.value = features.value[0]?.id;
        overrides.value = structuredClone(reply.overrides);
    });
});
onBeforeUnmount(() => {
    controller.abort();
    dialog.value?.close();
});
</script>

<template>
    <dialog ref="dialog" aria-labelledby="feature-title" @keydown.esc.stop @cancel.prevent="cancel">
        <h2 id="feature-title" ref="heading" tabindex="-1">{{ preview ? 'Preview changes' : 'Feature rules' }} · v{{ version }}</h2>
        <p v-if="!base && busy">Reading rules…</p>
        <template v-if="base">
            <p>{{ base.project.label }} · Leaving this tab discards unsaved changes.</p>
            <template v-if="preview">
                <p>
                    <b>Features moved · {{ moved.length }}<br />Records moved · {{ preview.moved }} · Renamed · {{ preview.renamed }}</b> at
                    r{{ preview.rev }}
                </p>
                <p v-for="row in moved" :key="row.id">
                    {{ row.name }} · {{ parent_name(row.before?.parent ?? null, base.features) }} →
                    {{ parent_name(row.parent, preview.features) }}
                </p>
                <div v-for="row in preview.features" :key="row.id" class="rule">
                    <b>{{ row.before ? (row.before.name === row.name ? '' : row.before.name + ' → ') : 'New · ' }}{{ row.name }}</b> ·
                    {{ parent_name(row.parent, preview.features) }}
                    <p>
                        {{ row.before?.holds.records ?? 0 }} → {{ row.holds.records }} records · {{ row.before?.holds.paths ?? 0 }} →
                        {{ row.holds.paths }} paths
                    </p>
                    <code>{{ row.globs.join(' · ') || 'No path rules' }}</code>
                </div>
                <p v-for="row in preview.removed" :key="row.id">Remove {{ row.name }} · {{ row.holds.records }} records</p>
                <p v-for="(rule, i) in overrides" :key="i">
                    Override {{ rule.path ?? rule.record }} → {{ feature_names(rule.features, preview.features) }}
                </p>
                <p>
                    Unassigned · {{ preview.unassigned.before.records }} → {{ preview.unassigned.after.records }} records ·
                    {{ preview.unassigned.before.paths }} → {{ preview.unassigned.after.paths }} paths
                </p>
                <h3>Affected records · {{ preview.affected.length }} of {{ preview.moved + preview.renamed }}</h3>
                <p v-for="record in preview.affected" :key="record.record">
                    {{ record.title }} · r{{ record.rev }} · {{ record.change }} · {{ feature_names(record.before, base.features) }} →
                    {{ feature_names(record.after, preview.features) }}
                </p>
                <button v-if="preview.next_before" :disabled="busy || sent || stale" @click="show_preview(true)">Load more records</button>
            </template>
            <fieldset v-else :disabled="busy || stale" @beforeinput.capture="before_input" @focusout="typing = null">
                <legend>Feature tree</legend>
                <button v-if="!features.length && base.draft.length" class="primary" @click="start_tree(base.draft)">
                    Start from indexed paths
                </button>
                <button :disabled="features.length >= MAP_FEATURES_MAX" @click="add()">Add feature</button>
                <button :disabled="!history.length" @click="undo">Undo</button>
                <p v-if="starter && features.length && suggestions.length" role="status">
                    {{ base.draft.length === MAP_DRAFT_MAX ? 'At least ' : '' }}{{ suggestions.length }} omitted · Add from Suggestions
                    below.
                </p>
                <p v-else-if="starter && features.length && base.draft.length === MAP_DRAFT_MAX" role="status">
                    More folders may remain · Check unassigned paths in Preview rules.
                </p>
                <div class="outline">
                    <button
                        v-for="{ row, ancestors } in outline"
                        :key="row.id"
                        :aria-pressed="selected === row.id"
                        :style="{ paddingInlineStart: Math.min(ancestors.length, 8) + 1 + 'em' }"
                        @click="select(row.id)"
                    >
                        <span v-if="ancestors.length" aria-hidden="true">↳ </span>{{ label(row) }}
                    </button>
                </div>
                <div v-if="current" class="rule">
                    <template v-if="destination === undefined">
                        <label
                            >Feature {{ features.indexOf(current) + 1 }} <input v-model="current.name" v-marker class="feature-name"
                        /></label>
                    </template>
                    <p v-else>Remove {{ label(current) }}? Move {{ children.map(label).join(', ') }} to</p>
                    <label
                        >{{ destination === undefined ? 'Parent' : 'New parent' }}
                        <select v-model="parent_choice">
                            <option :value="null">Top level</option>
                            <option v-for="{ row } in parents" :key="row.id" :value="row.id">{{ label(row) }}</option>
                        </select>
                    </label>
                    <template v-if="destination === undefined">
                        <label
                            >Path patterns · one per line from the root
                            <textarea v-model="current.paths" placeholder="src/example/**" rows="2" />
                        </label>
                        <button :disabled="features.length >= MAP_FEATURES_MAX" @click="add(current.id)">Add child</button>
                        <button :disabled="current === siblings[0]" @click="move(current, -1)">Move up</button>
                        <button :disabled="current === siblings.at(-1)" @click="move(current, 1)">Move down</button>
                        <button @click="remove(current)">Remove feature</button>
                    </template>
                    <template v-else>
                        <button @click="destination = undefined">Keep feature</button>
                        <button @click="remove(current)">Confirm removal</button>
                    </template>
                </div>
                <details v-if="base.paths.length">
                    <summary>Unassigned paths · {{ base.paths.length }} of {{ base.unassigned.paths }}</summary>
                    <p v-for="path in base.paths" :key="path">
                        <code>{{ path }}</code>
                    </p>
                </details>
                <details v-if="suggestions.length">
                    <summary>Suggestions from unassigned paths</summary>
                    <p v-for="item in suggestions" :key="item.id">
                        <button
                            :disabled="features.length >= MAP_FEATURES_MAX || features.some((f) => f.name === item.name)"
                            @click="add(null, item)"
                        >
                            Add {{ item.name }}
                        </button>
                        {{ item.globs.join(' · ') }}
                    </p>
                </details>
                <details :open="overrides.length > 0">
                    <summary>Overrides · {{ overrides.length }}</summary>
                    <p>Replace pattern matches for one path or record. No boxes checked means unassigned.</p>
                    <div v-for="(rule, i) in overrides" :key="i" class="rule">
                        <label v-if="rule.path !== null">Exact path <input v-model="rule.path" /></label>
                        <label v-else>Record ID <input v-model="rule.record" /></label>
                        <label v-for="row in features" :key="row.id"
                            ><input v-model="rule.features" type="checkbox" :value="row.id" @input="remember" /> {{ row.name }}</label
                        >
                        <button
                            @click="
                                remember();
                                overrides.splice(i, 1);
                            "
                        >
                            Remove override
                        </button>
                    </div>
                    <button
                        :disabled="overrides.length >= MAP_FEATURE_OVERRIDES_MAX"
                        @click="
                            remember();
                            overrides.push({ path: '', record: null, features: [] });
                        "
                    >
                        Override path
                    </button>
                    <button
                        :disabled="overrides.length >= MAP_FEATURE_OVERRIDES_MAX"
                        @click="
                            remember();
                            overrides.push({ record: '', path: null, features: [] });
                        "
                    >
                        Override record
                    </button>
                </details>
            </fieldset>
        </template>
        <div class="actions">
            <p v-if="error" role="alert">{{ error }}</p>
            <button :disabled="busy && sent" @click="cancel">{{ sent || stale ? 'Close' : 'Cancel' }}</button>
            <button
                v-if="preview"
                :disabled="busy || sent || stale"
                @click="
                    preview = undefined;
                    error = '';
                "
            >
                Keep editing
            </button>
            <button v-if="preview" class="primary" :disabled="busy || stale" @click="accept">
                {{ sent && !stale ? 'Retry acceptance' : 'Accept rules' }}
            </button>
            <button v-else-if="base" class="primary" :disabled="busy || stale || destination !== undefined" @click="show_preview()">
                Preview rules
            </button>
        </div>
    </dialog>
</template>

<style scoped>
dialog {
    box-sizing: border-box;
    overflow-wrap: anywhere;
    width: min(96vw, 44rem);
    max-height: 85dvh;
    overflow: auto;
    color: inherit;
    border: 1px solid var(--line);
    background: var(--rack-surface);
    padding: 16px 16px 0;
    scroll-padding-bottom: 130px;
}
dialog::backdrop {
    background: #0009;
}
fieldset {
    padding: 0;
    border: 0;
    min-width: 0;
    margin: 16px 0;
}
legend,
.rule b {
    color: var(--fui-accent);
    font-weight: bold;
}
.rule {
    border-block-start: 1px solid var(--line);
    padding-block: 12px;
}
label {
    display: block;
    padding-block: 6px;
}
dialog .outline button {
    display: block;
    margin: 0;
    width: 100%;
    text-align: left;
    border-color: transparent;
}
dialog .outline [aria-pressed='true'] {
    background: var(--lit);
    border-color: var(--fui-accent);
}
.outline {
    max-height: 28dvh;
    overflow: auto;
    margin-block: 8px;
}
input:not([type='checkbox']),
select,
textarea {
    display: block;
    background: var(--rack-base);
    color: inherit;
    font: inherit;
    padding: 8px;
    width: 100%;
    box-sizing: border-box;
    border: 1px solid var(--rack-muted);
}
.actions {
    position: sticky;
    bottom: 0;
    background: var(--rack-surface);
    border-block-start: 1px solid var(--line);
    padding-block: 8px;
}
dialog button {
    margin: 3px;
    min-height: 44px;
}
dialog .primary {
    border-color: var(--fui-accent);
    background: var(--lit);
}
button:disabled {
    opacity: 0.55;
    cursor: default;
}
</style>
