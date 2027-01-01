<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue';
import {
    MAP_FEATURES_MAX,
    MAP_FEATURE_OVERRIDES_MAX,
    type MapFeatureOverride,
    type MapFeaturesReply,
    type MapPreviewFeaturesReply,
    type MapProposedFeature,
} from '@tldrack/schemas/map-features.ts';
import { is_local_access_blocked } from '../engine/terminal/local-network-gate.ts';
import { new_press } from '../utils/new-press.ts';
import { MapFailure } from './client.ts';
import { accept_features, feature_names, load_features, preview_features, type Proposal } from './direction.ts';

const { project, version } = defineProps<{ project: string; version: number }>();
const emit = defineEmits<{ close: []; accepted: [version: number]; failed: [error: unknown] }>();
const dialog = ref<HTMLDialogElement>();
const heading = ref<HTMLElement>();
const base = shallowRef<MapFeaturesReply>();
const features = ref<Array<{ id: string; name: string; paths: string }>>([]);
const overrides = ref<MapFeatureOverride[]>([]);
const preview = shallowRef<MapPreviewFeaturesReply>();
const busy = ref(false);
const error = ref('');
const sent = ref(false);
const controller = new AbortController();
const { signal } = controller;
let proposal: Proposal;
let press: string;
let sequence = 0;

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
        if (reason instanceof MapFailure && reason.code === 'invalid')
            error.value = 'Check for duplicate names or rules, invalid paths, overrides or too many patterns.';
        else
            error.value = sent.value
                ? 'Acceptance unconfirmed. Retry the same request or close and refresh to check the latest version.'
                : 'Cannot read this version. Check the rules or cancel and refresh direction in case another tab changed them.';
    } finally {
        busy.value = false;
    }
}

function edit({ id, name, globs }: MapProposedFeature) {
    return { id, name, paths: globs.join('\n') };
}
function add(suggestion?: MapProposedFeature) {
    features.value.push(edit({ id: 'new-' + ++sequence, name: suggestion?.name ?? '', globs: suggestion?.globs ?? [] }));
    void nextTick(() => dialog.value?.querySelectorAll<HTMLInputElement>('.feature-name')[features.value.length - 1]?.focus());
}

function move(i: number, to: number) {
    const [row] = features.value.splice(i, 1);
    features.value.splice(to, 0, row);
}
function remove(i: number) {
    const [row] = features.value.splice(i, 1);
    for (const rule of overrides.value) rule.features = rule.features.filter((id) => id !== row.id);
}

function show_preview(more = false) {
    void run(async () => {
        if (!more) {
            proposal = {
                project,
                if_version: version,
                features: features.value.map(({ id, name, paths }) => ({
                    id,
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
    void run(async () => {
        const reply = await load_features(project, version, signal);
        if (signal.aborted) return;
        base.value = reply;
        features.value = reply.features.map(edit);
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
            <p>{{ base.project.label }} · Only acceptance changes the project. Leaving this tab discards the draft.</p>
            <template v-if="preview">
                <p>
                    <b>{{ preview.moved }} moved · {{ preview.renamed }} renamed</b> at r{{ preview.rev }}. Rules also apply to future
                    records.
                </p>
                <div v-for="row in preview.features" :key="row.id" class="rule">
                    <b>{{ row.before ? row.before.name + ' → ' : 'New · ' }}{{ row.name }}</b>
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
                <button v-if="preview.next_before" :disabled="busy || sent" @click="show_preview(true)">Load more records</button>
            </template>
            <fieldset v-else :disabled="busy">
                <legend>Match paths from the repository root</legend>
                <p>One pattern per line. To split a feature, narrow its paths and add a second feature. Overlapping rules share records.</p>
                <details v-if="base.paths.length">
                    <summary>Unassigned paths · {{ base.paths.length }} of {{ base.unassigned.paths }}</summary>
                    <p v-for="path in base.paths" :key="path">
                        <code>{{ path }}</code>
                    </p>
                </details>
                <div v-for="(row, i) in features" :key="row.id" class="rule">
                    <label>Feature {{ i + 1 }} <input v-model="row.name" class="feature-name" /></label>
                    <label>Path patterns <textarea v-model="row.paths" placeholder="src/example/**" rows="2" /></label>
                    <button :disabled="!i" @click="move(i, i - 1)">Move up</button>
                    <button :disabled="i === features.length - 1" @click="move(i, i + 1)">Move down</button>
                    <button @click="remove(i)">Remove feature</button>
                </div>
                <button :disabled="features.length >= MAP_FEATURES_MAX" @click="add()">Add feature</button>
                <details v-if="base.draft.length">
                    <summary>Suggestions from unassigned paths</summary>
                    <p v-for="item in base.draft" :key="item.id">
                        <button
                            :disabled="features.length >= MAP_FEATURES_MAX || features.some((f) => f.name === item.name)"
                            @click="add(item)"
                        >
                            Add {{ item.name }}
                        </button>
                        {{ item.globs.join(' · ') }}
                    </p>
                </details>
                <h3>Overrides · {{ overrides.length }}</h3>
                <p>Replace pattern matches for one path or record. No boxes checked means unassigned.</p>
                <div v-for="(rule, i) in overrides" :key="i" class="rule">
                    <label v-if="rule.path !== null">Exact path <input v-model="rule.path" /></label>
                    <label v-else>Record ID <input v-model="rule.record" /></label>
                    <label v-for="row in features" :key="row.id"
                        ><input v-model="rule.features" type="checkbox" :value="row.id" /> {{ row.name }}</label
                    >
                    <button @click="overrides.splice(i, 1)">Remove override</button>
                </div>
                <button
                    :disabled="overrides.length >= MAP_FEATURE_OVERRIDES_MAX"
                    @click="overrides.push({ path: '', record: null, features: [] })"
                >
                    Override path
                </button>
                <button
                    :disabled="overrides.length >= MAP_FEATURE_OVERRIDES_MAX"
                    @click="overrides.push({ record: '', path: null, features: [] })"
                >
                    Override record
                </button>
            </fieldset>
        </template>
        <div class="actions">
            <p v-if="error" role="alert">{{ error }}</p>
            <button :disabled="busy && sent" @click="cancel">{{ sent ? 'Close' : 'Cancel' }}</button>
            <button
                v-if="preview"
                :disabled="busy || sent"
                @click="
                    preview = undefined;
                    error = '';
                "
            >
                Keep editing
            </button>
            <button v-if="preview" class="primary" :disabled="busy" @click="accept">
                {{ sent ? 'Retry acceptance' : 'Accept rules' }}
            </button>
            <button v-else-if="base" class="primary" :disabled="busy" @click="show_preview()">Preview rules</button>
        </div>
    </dialog>
</template>

<style scoped>
dialog {
    width: min(92vw, 44rem);
    max-height: 85dvh;
    overflow: auto;
    color: inherit;
    border: 1px solid var(--line);
    background: var(--rack-surface);
    padding: 16px 16px 0;
    scroll-padding-bottom: 110px;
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
input:not([type='checkbox']),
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
