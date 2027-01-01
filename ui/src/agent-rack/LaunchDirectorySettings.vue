<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import type { LaunchDirectory } from '@tldrack/schemas/launch-directories.ts';
import { mdiFolder, mdiFolderStar, mdiPencilOutline, mdiStar, mdiStarOutline, mdiTrashCanOutline } from '../config/icons.ts';
import DirectoryIcon from './DirectoryIcon.vue';
import { directory_thumbnail } from './directory-thumbnail.ts';
import type { LaunchDirectoriesView } from './launch-directories-client.ts';

const props = defineProps<{ view?: LaunchDirectoriesView; disabled: boolean }>();
const emit = defineEmits<{ save: [value: string] }>();
const state = computed(() => props.view?.state);
const processing = ref(false);
const blocked = computed(() => props.disabled || props.view?.saving || processing.value);
const query = ref('');
const grid = ref(false);
const selected = ref('');
const preview = computed(() => state.value?.directories.find((row) => row.path === selected.value)?.path || state.value?.default_path);
const draft = ref<LaunchDirectory | null>(null);
const target = ref('');
const remove = ref(false);
const image_input = ref<HTMLInputElement>();
const name_input = ref<HTMLInputElement>();
const error = ref('');
const pending = ref(false);
const problem = computed(() => error.value || props.view?.error);
const rows = computed(() => {
    const text = query.value.toLowerCase().trim();
    return state.value?.directories.filter((row) => [row.label, row.path].some((value) => value.toLowerCase().includes(text))) ?? [];
});

async function choose_image(event: Event): Promise<void> {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    const row = draft.value;
    if (!row || !file || blocked.value) return;
    input.value = '';
    error.value = '';
    processing.value = true;
    try {
        row.icon = await directory_thumbnail(file);
    } catch (problem) {
        if (draft.value === row) error.value = problem instanceof Error ? problem.message : 'Could not read this image.';
    } finally {
        processing.value = false;
    }
}

function remove_image(): void {
    if (draft.value) delete draft.value.icon;
    error.value = '';
}

function cancel(): void {
    draft.value = null;
    target.value = '';
    remove.value = false;
    error.value = '';
}
function edit(row?: LaunchDirectory, deleting = false): void {
    cancel();
    draft.value = row ? { ...row } : { label: '', path: '' };
    target.value = row?.path ?? '';
    remove.value = deleting;
    void nextTick(() => name_input.value?.focus());
}
watch(
    () => props.view,
    (view) => {
        if (!pending.value || !view || view.saving) return;
        pending.value = false;
        if (view.saved && !view.error) {
            cancel();
            selected.value = '';
            query.value = '';
        }
    }
);
function submit(directories: LaunchDirectory[], default_path: string): void {
    if (blocked.value) return;
    error.value = '';
    pending.value = true;
    emit('save', JSON.stringify({ directories, default_path }));
}
function save(): void {
    if (!state.value || !draft.value) return;
    error.value = '';
    const entries = [...state.value.directories];
    const index = target.value ? entries.findIndex((row) => row.path === target.value) : entries.length;
    const label = draft.value.label.trim();
    const path = draft.value.path.trim();
    const replacing_default = state.value.default_path === target.value;
    if (index < 0) error.value = 'This shortcut was removed elsewhere. Cancel and choose another folder.';
    else if (remove.value && replacing_default) error.value = 'Choose another default before removing this shortcut.';
    else if (remove.value) entries.splice(index, 1);
    else if (!label) error.value = 'Enter a display name.';
    else if (!/^~?\//.test(path)) error.value = 'Use an absolute path or start with ~/.';
    else if (entries.some((row, i) => i !== index && row.path === path)) error.value = 'This folder already has a shortcut.';
    else entries[index] = { label, path, icon: draft.value.icon };
    if (!error.value) submit(entries, replacing_default ? path : state.value.default_path);
}
</script>

<template>
    <section class="directories" aria-label="Launch directories">
        <div class="dir-line">
            <p>Pick where new sessions start. The starred folder is the default.</p>
            <button class="dir-add" :disabled="blocked || !!draft || !state || state.directories.length >= 16" @click="edit()">
                + Add directory
            </button>
        </div>
        <template v-if="state">
            <div class="dir-line">
                <input v-model="query" type="search" placeholder="Filter by name or path" aria-label="Filter directories" />
                <div class="dir-buttons">
                    <button :aria-pressed="!grid" @click="grid = false">List</button>
                    <button :aria-pressed="grid" @click="grid = true">Grid</button>
                </div>
            </div>
            <div class="dir-line">
                <strong>Launch folders</strong><span>{{ state.directories.length }} of 16 saved</span>
            </div>
            <form v-if="draft" class="dir-editor" @submit.prevent="save" @keydown.esc="cancel">
                <template v-if="remove">
                    <strong>Remove {{ draft.label }} from Launch?</strong>
                    <p>The folder and its files stay on disk.</p>
                </template>
                <template v-else>
                    <strong>{{ target ? 'Edit' : 'Add' }} directory</strong>
                    <label
                        >Display name<input
                            ref="name_input"
                            v-model="draft.label"
                            data-setting="launch_folder.*"
                            required
                            maxlength="40"
                            :disabled="view?.saving"
                            @input="error = ''"
                    /></label>
                    <label
                        >Path on the bridge<input
                            v-model="draft.path"
                            data-setting="launch_folder.*"
                            required
                            maxlength="4096"
                            placeholder="~/code/project"
                            autocomplete="off"
                            :disabled="view?.saving"
                            @input="error = ''"
                    /></label>
                    <div class="dir-buttons">
                        <DirectoryIcon :src="draft.icon" label="Directory image preview" :size="48">
                            <svg class="folder" viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiFolder" /></svg>
                        </DirectoryIcon>
                        <input
                            ref="image_input"
                            type="file"
                            hidden
                            aria-label="Directory image (optional)"
                            accept="image/png,image/jpeg,image/webp,image/gif"
                            data-setting="launch_folder.*"
                            :disabled="blocked"
                            @change="choose_image"
                        />
                        <button type="button" data-setting="launch_folder.*" :disabled="blocked" @click="image_input?.click()">
                            {{ processing ? 'Preparing…' : draft.icon ? 'Change image' : 'Choose image' }}
                        </button>
                        <button v-if="draft.icon" type="button" data-setting="launch_folder.*" :disabled="blocked" @click="remove_image">
                            Remove image
                        </button>
                    </div>
                    <p>Use an image instead of the name in the sidebar and 3D office. Only a thumbnail is saved.</p>
                </template>
                <p v-if="problem" role="alert">{{ problem }}</p>
                <div class="dir-buttons">
                    <button type="submit" :class="remove ? 'danger' : 'dir-add'" :disabled="blocked">
                        {{ view?.saving ? 'Saving…' : remove ? 'Remove shortcut' : 'Save directory' }}
                    </button>
                    <button type="button" :disabled="view?.saving" @click="cancel">Cancel</button>
                </div>
            </form>
            <div v-if="rows.length" class="dir-list" :class="{ grid }">
                <div v-for="row in rows" :key="row.path" class="dir-row">
                    <DirectoryIcon :src="row.icon" label="" :size="40">
                        <svg class="folder" viewBox="0 0 24 24" aria-hidden="true">
                            <path :d="row.path === state.default_path ? mdiFolderStar : mdiFolder" />
                        </svg>
                    </DirectoryIcon>
                    <div class="dir-name">
                        <strong>{{ row.label }}</strong>
                        <span v-if="row.path === state.default_path" class="default">Default</span>
                        <code>{{ row.path }}</code>
                    </div>
                    <div class="dir-buttons">
                        <svg v-if="row.path === state.default_path" viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiStar" /></svg>
                        <button
                            v-else
                            data-setting="launch_folder.*"
                            :disabled="blocked || !!draft"
                            :aria-label="'Set default to ' + row.label"
                            @click="submit(state.directories, row.path)"
                        >
                            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiStarOutline" /></svg>Set default
                        </button>
                        <button :disabled="blocked || !!draft" :aria-label="'Edit ' + row.label" title="Edit directory" @click="edit(row)">
                            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiPencilOutline" /></svg>
                        </button>
                        <button
                            :disabled="blocked || !!draft || row.path === state.default_path"
                            :aria-label="'Remove ' + row.label"
                            :title="row.path === state.default_path ? 'Choose another default first' : 'Remove shortcut'"
                            @click="edit(row, true)"
                        >
                            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiTrashCanOutline" /></svg>
                        </button>
                    </div>
                </div>
            </div>
            <p v-else>No matching folders. Try part of the path.</p>
            <div class="dir-preview">
                <strong>Launch row preview</strong>
                <div class="dir-buttons">
                    <button
                        v-for="row in state.directories"
                        :key="row.path"
                        :aria-pressed="row.path === preview"
                        :title="row.label"
                        @click="selected = row.path"
                    >
                        <span v-if="row.path === state.default_path" aria-hidden="true">★</span>
                        <DirectoryIcon :src="row.icon" :label="row.label" :size="26">{{ row.label }}</DirectoryIcon>
                    </button>
                </div>
                <code>{{ preview }}</code>
            </div>
        </template>
        <p v-else-if="!problem">Reading directories…</p>
        <p v-if="problem && !draft" role="alert">{{ problem }}</p>
        <p v-else-if="!draft && view?.saved" role="status">Saved</p>
    </section>
</template>

<style scoped>
.directories {
    --edge: var(--lr-rule, #49535b);
    --ink: var(--lr-ink-2, var(--rack-muted));
    --accent: var(--st-accent, #94e9cc);
    --fill: var(--lr-panel, var(--rack-raised));
    --well: var(--lr-well, var(--rack-base));
    display: grid;
    gap: 16px;
    min-width: 0;
    grid-template-columns: minmax(0, 1fr);
    container-type: inline-size;
    font-size: 15px;
}
.directories * {
    box-sizing: border-box;
}
p {
    margin: 0;
    color: var(--ink);
}
.dir-line,
.dir-buttons {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
}
.dir-line {
    justify-content: space-between;
}
.dir-line > span {
    color: var(--ink);
    font-size: 14px;
}
button,
input {
    min-height: 38px;
    min-width: 0;
    max-width: 100%;
    font: inherit;
    border-radius: 8px;
    padding: 7px 11px;
    border: 1px solid var(--edge);
    color: inherit;
    background: var(--well);
}
button {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    cursor: pointer;
    font-size: 14px;
    font-weight: 550;
    overflow-wrap: anywhere;
    background: transparent;
}
button:hover:not(:disabled),
[aria-pressed='true'],
.default {
    color: var(--accent);
    background: color-mix(in srgb, var(--accent) 13%, transparent);
}
button:disabled {
    opacity: 0.45;
    cursor: default;
}
button:focus-visible,
input:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
}
.dir-add {
    background: var(--accent);
    color: var(--well);
}
.dir-line input {
    flex: 1 1 140px;
}
.dir-list,
.dir-editor,
.dir-preview,
.grid .dir-row {
    border-radius: 12px;
    background: var(--fill);
    border: 1px solid var(--edge);
    padding: 0 16px;
}
.dir-row {
    display: grid;
    grid-template-columns: 40px minmax(0, 1fr) auto;
    gap: 12px;
    align-items: center;
    padding: 16px 0;
}
.dir-row + .dir-row {
    border-top: 1px solid var(--edge);
}
.dir-row button {
    padding: 7px;
    color: var(--ink);
}
.dir-row button:first-child {
    border-color: transparent;
}
.dir-name,
.dir-editor,
code {
    overflow-wrap: anywhere;
}
.dir-name strong {
    font-size: 16px;
}
.default {
    margin-left: 8px;
    padding: 3px 7px;
    font-size: 14px;
    border-radius: 6px;
}
code {
    display: block;
    color: var(--ink);
    font:
        14px/1.5 ui-monospace,
        monospace;
    margin-top: 4px;
}
svg {
    width: 19px;
    height: 19px;
    fill: currentColor;
    flex: none;
}
.dir-buttons > svg {
    color: var(--accent);
    margin: 8px;
}
.folder {
    width: 40px;
    height: 40px;
    padding: 8px;
    border-radius: 9px;
    color: var(--accent);
    background: color-mix(in srgb, currentColor 14%, transparent);
}
.dir-row:nth-child(4n + 2) .folder {
    color: var(--lr-t1, #81b8fb);
}
.dir-row:nth-child(4n + 3) .folder {
    color: var(--lr-t2, #d2a1f2);
}
.dir-row:nth-child(4n + 4) .folder {
    color: var(--lr-amber, #f1bf80);
}
.dir-editor,
.dir-preview {
    display: grid;
    gap: 12px;
    padding: 16px;
    background: var(--well);
}
.dir-editor label {
    display: grid;
    gap: 6px;
    min-width: 0;
}
.danger,
[role='alert'] {
    color: var(--lr-bad, #ffacaa);
}
.grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(315px, 100%), 1fr));
    gap: 12px;
    padding: 0;
    border: 0;
    background: none;
}
.grid .dir-row {
    grid-template-columns: 40px minmax(0, 1fr);
    padding: 16px;
}
.grid .dir-buttons {
    grid-column: 1 / -1;
}
@container (max-width: 560px) {
    .dir-row {
        grid-template-columns: 40px minmax(0, 1fr);
    }
    .dir-buttons {
        grid-column: 1 / -1;
    }
    .dir-row .dir-buttons {
        gap: 4px;
        justify-content: end;
    }
}
@media (pointer: coarse) {
    button,
    input {
        min-height: 44px;
    }
}
</style>
