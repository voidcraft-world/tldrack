<script setup lang="ts">
/**
 * One artifact on screen, and the operator's review of it: POINT at a thing in the page, write a note, press one SEND.
 *
 * WHO OWNS WHAT. The frame draws the file and reports what was pressed; the notes and SEND are here, where the
 * artifact's code cannot reach (`artifact-review.ts`). POINT and the comment buttons appear once the viewer has
 * answered, so an older bridge's viewer still previews without them.
 *
 * THE PAGE HOLDS STILL under a review. A preview follows new versions as they arrive, except while a note is unsent or
 * POINT is on: a page that swaps itself under a half-written note loses what the note is about. The newer version waits
 * behind its own button, and the notes come along marked as written on an older one.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, useTemplateRef, watch } from 'vue';
import {
    MAX_NOTES,
    NOTE_MAX,
    parse_viewer_message,
    place_label,
    read_notes,
    save_notes,
    send_notes,
    tell_seen,
    type ArtifactNote,
    type ArtifactPlace,
} from './artifact-review.ts';
import { artifact_changes_url, artifact_viewer_url, base_on_open, type CanvasArtifact, type CommentStatus } from './canvas-artifacts.ts';

const props = defineProps<{ file: CanvasArtifact; shelf_key: string; bridge_origin: string }>();
const emit = defineEmits<{ close: []; shown: [url: string] }>();

const address = { origin: props.bridge_origin, key: props.shelf_key, id: props.file.id };
const frame = useTemplateRef<HTMLIFrameElement>('frame');
const tray = useTemplateRef<HTMLElement>('tray');
const shown = shallowRef({ file: props.file, base: base_on_open(props.file) });
/** The version whose comments went out in this preview: the next one is compared with it. */
let commented: string | null = null;
const url = computed(() => artifact_viewer_url(props.bridge_origin, props.shelf_key, shown.value.file));
const src = computed(() => artifact_changes_url(url.value, shown.value.base));

const notes = ref<ArtifactNote[]>(read_notes(address));
const written = computed(() => notes.value.filter(({ note }) => note.trim() !== ''));
const sending = ref(false);
const failure = ref('');
/** What became of the last review. One already sent before this preview opened is old news. */
const status = ref<CommentStatus | null>(props.file.comments?.state === 'sent' ? null : (props.file.comments ?? null));

// ── the viewer ──
/** What the viewer last said, null until it answers. */
const viewer = shallowRef<{ revision: string; can_point: boolean } | null>(null);
const pointing = ref(false);
const revision = computed(() => viewer.value?.revision ?? shown.value.file.revision);

function tell_viewer(message: Record<string, unknown>): void {
    // The viewer's sandbox has an opaque origin, so '*' is the only target that reaches it.
    frame.value?.contentWindow?.postMessage(message, '*');
}
function set_pointing(on: boolean): void {
    pointing.value = on;
    tell_viewer({ type: 'artifact-point', on });
}
function on_message(event: MessageEvent): void {
    if (!frame.value || event.source !== frame.value.contentWindow) return;
    const message = parse_viewer_message(event.data);
    if (!message) return;
    if (message.type === 'artifact-pick') {
        if (pointing.value) void add_note(message.place);
        return;
    }
    const fresh = viewer.value === null;
    viewer.value = { revision: message.revision, can_point: message.can_point };
    // The shelf's listing can be a poll old, so what was seen is what the viewer says it holds.
    if (fresh) void tell_seen(address, message.revision, shown.value.base);
    // A page just loaded does not know POINT is on; after that the viewer's word is what is true.
    if (fresh && pointing.value && message.can_point) tell_viewer({ type: 'artifact-point', on: true });
    else pointing.value = message.pointing;
}

// ── versions ── What is compared with what: owned by canvas-artifacts.ts — see the note there.
const newer = computed(() => props.file.revision !== shown.value.file.revision);
const held = computed(() => notes.value.length > 0 || pointing.value || sending.value);
function follow(): void {
    shown.value = { file: props.file, base: commented ?? shown.value.base ?? shown.value.file.revision };
    commented = null;
    viewer.value = null;
    emit('shown', url.value);
}
watch([newer, held, () => props.file.revision], () => {
    if (newer.value && !held.value) follow();
});
// Every poll brings a new object, so only a changed answer counts: the last one before SEND must not undo it.
watch(
    () => JSON.stringify(props.file.comments ?? null),
    () => {
        if (props.file.comments) status.value = props.file.comments;
    }
);
onMounted(() => {
    window.addEventListener('message', on_message);
    emit('shown', url.value);
});
onBeforeUnmount(() => window.removeEventListener('message', on_message));

// ── notes ──
watch(notes, (next) => save_notes(address, next), { deep: true });
async function add_note(place: ArtifactPlace): Promise<void> {
    failure.value = '';
    // A double-click presses twice: the second press names the same part, so it re-aims the card still empty.
    const last = notes.value.at(-1);
    if (last && !last.note.trim() && last.place.path === place.path && last.place.line === place.line && place.kind !== 'spot') {
        notes.value.pop();
    }
    if (notes.value.length >= MAX_NOTES) {
        failure.value = `${MAX_NOTES} comments is the most one review holds. Send these first.`;
        return;
    }
    notes.value.push({ id: crypto.randomUUID(), note: '', place, revision: revision.value });
    await nextTick();
    tray.value?.querySelector<HTMLTextAreaElement>('li:last-child textarea')?.focus();
}
function remove_note(id: string): void {
    notes.value = notes.value.filter((item) => item.id !== id);
}
const can_show = ({ place, revision: on }: ArtifactNote): boolean =>
    on === revision.value && (place.path !== undefined || place.line !== undefined);
async function send(): Promise<void> {
    const batch = written.value.map((item) => ({ ...item }));
    if (!batch.length || sending.value) return;
    const on = revision.value;
    sending.value = true;
    failure.value = '';
    const result = await send_notes(address, on, batch);
    if (result.ok) {
        commented = on;
        const gone = new Set(batch.map(({ id }) => id));
        notes.value = notes.value.filter(({ id, note }) => !gone.has(id) && note.trim() !== '');
        status.value = {
            state: result.delivered ? 'sent' : 'queued',
            count: batch.length,
            at: Date.now() / 1000,
            reason: result.reason,
        };
        set_pointing(false);
    } else failure.value = result.message;
    sending.value = false;
}
const status_text = computed(() => {
    if (!status.value) return '';
    const { state, count, reason } = status.value;
    const many = `${count} comment${count === 1 ? '' : 's'}`;
    if (state === 'sent') return `${many} sent to the agent.`;
    if (state === 'dropped') return `${many} never reached the agent: its session ended, or a day passed.`;
    return `${many} waiting${reason ? `: ${reason}` : ''}. Typed to the agent as soon as it is free.`;
});

/** Escape leaves POINT first, then closes. */
function on_escape(event: Event): void {
    if (!pointing.value) return;
    event.preventDefault();
    set_pointing(false);
}
defineExpose({ on_escape });
</script>

<template>
    <header>
        <strong>{{ file.name }}</strong>
        <button v-if="newer" type="button" class="fui-control preview__newer" @click="follow">NEW VERSION: SHOW IT</button>
        <template v-if="viewer">
            <button
                type="button"
                class="fui-control preview__point"
                :class="{ 'preview__point--on': pointing }"
                :aria-pressed="pointing"
                :disabled="!viewer.can_point && !pointing"
                title="Press a part of the page, or select text, to comment on it"
                @click="set_pointing(!pointing)"
            >
                {{ pointing ? 'STOP POINTING' : 'POINT' }}
            </button>
            <button type="button" class="fui-control" @click="add_note({ kind: 'page' })">COMMENT ON FILE</button>
        </template>
        <button type="button" class="fui-btn" @click="emit('close')">Close ✕</button>
    </header>
    <div class="preview__body">
        <iframe ref="frame" :src="src" title="Generated artifact" sandbox="allow-scripts allow-downloads" referrerpolicy="no-referrer" />
        <aside v-if="notes.length || pointing || status || failure" ref="tray" class="preview__tray" aria-label="Comments">
            <p v-if="pointing && !notes.length" class="preview__hint">Press a part of the page, or select text. Escape stops.</p>
            <ol v-if="notes.length">
                <li v-for="(item, index) in notes" :key="item.id">
                    <div class="preview__place">
                        <span>{{ index + 1 }}</span>
                        <q v-if="item.place.quote">{{ place_label(item.place) }}</q>
                        <em v-else>{{ place_label(item.place) }}</em>
                        <button
                            v-if="can_show(item)"
                            type="button"
                            :aria-label="`Show comment ${index + 1} in the page`"
                            title="Show in the page"
                            @click="tell_viewer({ type: 'artifact-show', path: item.place.path, line: item.place.line })"
                        >
                            ◎
                        </button>
                        <button type="button" :disabled="sending" :aria-label="`Remove comment ${index + 1}`" @click="remove_note(item.id)">
                            ✕
                        </button>
                    </div>
                    <small v-if="item.place.heading">Under “{{ item.place.heading }}”</small>
                    <small v-if="item.revision !== revision">Written on an older version</small>
                    <textarea
                        v-model="item.note"
                        rows="3"
                        :maxlength="NOTE_MAX"
                        :disabled="sending"
                        :aria-label="`Comment ${index + 1}`"
                        placeholder="What should change?"
                        @keydown.enter.meta.prevent="send"
                        @keydown.enter.ctrl.prevent="send"
                    />
                </li>
            </ol>
            <p v-if="failure" class="preview__failure" role="alert">Not sent: {{ failure }}</p>
            <p v-else-if="status_text" role="status">{{ status_text }}</p>
            <button
                v-if="notes.length"
                type="button"
                class="fui-control preview__send"
                :disabled="!written.length || sending"
                @click="send"
            >
                {{ sending ? 'SENDING…' : `SEND ${written.length} TO AGENT` }}
            </button>
        </aside>
    </div>
</template>

<style scoped>
.preview__body {
    display: flex;
    flex: 1;
    gap: 12px;
    min-height: 0;
}
.preview__point {
    --fui-edge: var(--fui-slate);
}
.preview__point--on,
.preview__send {
    --fui-edge: var(--color-accent-green);
}
.preview__newer {
    --fui-edge: var(--fui-warn);
}
button:disabled {
    opacity: 0.5;
    cursor: not-allowed;
}
.preview__tray {
    display: flex;
    flex-direction: column;
    gap: 10px;
    width: 300px;
    flex: none;
    overflow: auto;
    font-size: 0.82rem;
}
.preview__tray p {
    margin: 0;
    overflow-wrap: anywhere;
}
.preview__failure {
    color: var(--fui-warn);
}
.preview__tray ol {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 0;
    margin: 0;
    list-style: none;
}
.preview__tray li {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 8px;
    background: var(--rack-raised);
}
.preview__place {
    display: flex;
    align-items: flex-start;
    gap: 6px;
}
.preview__place q,
.preview__place em {
    flex: 1;
    min-width: 0;
    /* All of it, scrolled: SEND sends this text too, so none of it is hidden. */
    max-height: 5.5em;
    overflow: auto;
    overflow-wrap: anywhere;
}
.preview__place button {
    min-width: 28px;
    min-height: 28px;
    padding: 0;
    background: none;
    border: 0;
    cursor: pointer;
}
.preview__tray textarea {
    box-sizing: border-box;
    width: 100%;
    padding: 6px;
    color: var(--rack-text);
    font: inherit;
    background: var(--rack-surface);
    border: 1px solid var(--fui-control-line);
    border-radius: 2px;
    resize: vertical;
}
.preview__tray textarea:focus-visible {
    outline: 1px solid var(--fui-slate);
    outline-offset: 1px;
}
@media (max-width: 760px) {
    .preview__body {
        flex-direction: column;
    }
    .preview__tray {
        width: auto;
        max-height: 45%;
    }
}
@media (pointer: coarse) {
    .preview__place button {
        min-width: 44px;
        min-height: 44px;
    }
}
</style>
