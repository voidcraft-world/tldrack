<script setup lang="ts">
import './rack-preview-dialog.css';
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import {
    OPENED_ARTIFACTS_KEY,
    artifact_viewer_url,
    read_opened_artifacts,
    remember_artifact,
    type CanvasArtifacts,
} from './canvas-artifacts.ts';

const props = defineProps<{ shelf: CanvasArtifacts; bridge_origin: string }>();
const opened = shallowRef(new Set<string>());
function restore(): void {
    try {
        opened.value = read_opened_artifacts(localStorage.getItem(OPENED_ARTIFACTS_KEY));
    } catch {
        /* Storage is optional. */
    }
}
function sync(event: StorageEvent): void {
    if (event.key === OPENED_ARTIFACTS_KEY || event.key === null) restore();
}
restore();
onMounted(() => window.addEventListener('storage', sync));
onBeforeUnmount(() => window.removeEventListener('storage', sync));

function mark_opened(url: string): void {
    opened.value = remember_artifact(opened.value, url);
    try {
        localStorage.setItem(OPENED_ARTIFACTS_KEY, JSON.stringify([...opened.value]));
    } catch {
        /* Keep the in-memory marks. */
    }
}

const rows = computed(() =>
    props.shelf.artifacts.map((file) => {
        const url = props.shelf.key && !file.error ? artifact_viewer_url(props.bridge_origin, props.shelf.key, file) : null;
        return { file, url, unopened: !!url && !opened.value.has(url) };
    })
);
const unopened_count = computed(() => rows.value.filter((row) => row.unopened).length);
const dialog = ref<HTMLDialogElement | null>(null);
const selected_id = ref<string | null>(null);
const selected = computed(() => rows.value.find((row) => row.file.id === selected_id.value));
async function preview(id: string): Promise<void> {
    selected_id.value = id;
    await nextTick();
    dialog.value?.showModal();
}
function close(): void {
    dialog.value?.close();
    selected_id.value = null;
}
watch(() => props.shelf.key, close);
// An open preview follows new revisions as they arrive.
watch(
    () => selected.value?.url,
    (url) => {
        if (url) mark_opened(url);
        else close();
    }
);
</script>

<template>
    <section class="artifact-shelf" aria-label="Generated artifacts">
        <header class="artifact-shelf__head">
            <strong title="Generated artifacts">FILES {{ rows.length }}</strong>
            <span role="status">{{ unopened_count }} unopened</span>
        </header>
        <p v-if="shelf.error" class="artifact-shelf__error">{{ shelf.error }}</p>
        <div class="artifact-shelf__files">
            <div
                v-for="{ file, url, unopened } in rows"
                :key="file.id"
                class="artifact-shelf__file"
                :class="{ 'artifact-shelf__file--unopened': unopened }"
            >
                <button
                    type="button"
                    class="artifact-shelf__preview"
                    :disabled="!url"
                    :title="file.error || `${unopened ? 'Unopened · ' : ''}Preview ${file.path}`"
                    :aria-description="unopened ? 'Unopened' : undefined"
                    :aria-label="`Preview ${file.name}`"
                    @click="preview(file.id)"
                >
                    <span>{{ file.name }}</span>
                </button>
                <a
                    v-if="url"
                    :href="url"
                    @click="mark_opened(url)"
                    @auxclick.middle="mark_opened(url)"
                    :aria-description="unopened ? 'Unopened' : undefined"
                    target="_blank"
                    rel="noopener noreferrer"
                    :aria-label="`Open ${file.name} in a new tab`"
                    title="Open in new tab"
                    >↗</a
                >
                <span v-if="file.error" class="artifact-shelf__error">{{ file.error }}</span>
            </div>
        </div>
        <dialog
            ref="dialog"
            class="artifact-shelf__dialog rack-preview-dialog fui-panel"
            aria-label="Artifact preview"
            @close="selected_id = null"
        >
            <header>
                <strong>{{ selected?.file.name }}</strong><button type="button" class="fui-btn" @click="close">Close ✕</button>
            </header>
            <iframe
                v-if="selected?.url"
                :src="selected.url"
                title="Generated artifact"
                sandbox="allow-scripts allow-downloads"
                referrerpolicy="no-referrer"
            />
        </dialog>
    </section>
</template>

<style scoped>
.artifact-shelf {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-width: 0;
    overflow: hidden;
    color: var(--rack-text);
}
.artifact-shelf__head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 5px 8px;
    font:
        600 0.68rem ui-monospace,
        monospace;
    border-bottom: 1px solid var(--rack-raised);
}
.artifact-shelf__files {
    min-height: 0;
    overflow: auto;
    scrollbar-width: none;
}
.artifact-shelf__file {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    border-bottom: 1px solid var(--rack-raised);
}
.artifact-shelf__preview {
    flex: 1;
    min-width: 0;
    min-height: 30px;
    padding: 5px 3px 5px 8px;
    text-align: left;
    color: inherit;
    background: none;
    border: 0;
    cursor: pointer;
    font: inherit;
    font-size: 0.78rem;
}
.artifact-shelf__preview span {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    overflow: hidden;
    overflow-wrap: anywhere;
}
.artifact-shelf__file--unopened {
    background: rgba(var(--fui-slate-rgb), 0.08);
}
.artifact-shelf__file--unopened .artifact-shelf__preview {
    box-shadow: inset 3px 0 var(--fui-slate);
    font-weight: 600;
}
.artifact-shelf__preview:hover {
    background: var(--rack-raised);
}
.artifact-shelf__file a {
    display: grid;
    place-items: center;
    width: 30px;
    height: 30px;
    color: var(--color-accent-green);
    text-decoration: none;
}
.artifact-shelf__error {
    width: 100%;
    padding: 4px 8px;
    margin: 0;
    color: var(--fui-warn);
    font-size: 0.78rem;
    overflow-wrap: anywhere;
}
@media (pointer: coarse) {
    .artifact-shelf__preview,
    .artifact-shelf__file a {
        min-height: 44px;
    }
    .artifact-shelf__file a {
        width: 44px;
    }
}
</style>
