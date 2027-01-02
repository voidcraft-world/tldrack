<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue';
import type { MapPreviewEraseReply } from '@tldrack/schemas/map-erase.ts';
import { new_press } from '../utils/new-press.ts';
import { is_map_lost } from './case-client.ts';
import { MapFailure } from './client.ts';
import { erase_text, older_texts, preview_erase, type ErasePress } from './erase-client.ts';
import { FIELD_NAMES, is_marker } from './erase-fields.ts';
import { shown, type Choice, type Subject } from './erase-page.ts';

const props = defineProps<{ subject: Subject }>();
const emit = defineEmits<{
    close: [];
    uncertain: [project: string];
    erased: [project: string, message: string];
    failed: [error: unknown];
}>();
const dialog = ref<HTMLDialogElement>();
const cancel = ref<HTMLButtonElement>();
const picker = ref<HTMLSelectElement>();
const older_note = ref<HTMLElement>();
// What only an older version has: read when it is asked for, and gone with this dialog.
const older = shallowRef<Choice[]>();
const older_message = ref('');
let reading_older = false;
const choices = computed(() => [...props.subject.choices, ...(older.value ?? [])]);
const index = ref(props.subject.choices.length ? 0 : -1);
const chosen = computed<Choice | undefined>(() => choices.value[index.value]);
const preview = shallowRef<MapPreviewEraseReply>();
const others = ref<string[]>([]);
const sending = ref(false);
const checking = ref(false);
const message = ref('');
const retry = shallowRef<ErasePress>();
const controller = new AbortController();
const left = {
    label: 'Project name',
    paths: 'Paths and file patterns',
    runs: 'Rack runs, steps and decisions',
    reports: 'Saved reports',
    plans: 'Plans and notes',
    playbooks: 'Playbooks',
    sessions: 'Sessions and their instructions',
    git: 'Git and its host',
    backups: 'Backups',
    parts: 'Other wordings, isolated quotes and very short copies',
    guesses: 'Someone with the map file can still test a guess',
};
const later = (all: boolean) =>
    all ? 'Hidden in all later answers for this project.' : 'Hidden later only for erased items and their sources.';
const things = computed(() => {
    const data = preview.value;
    return data?.things.map((thing) => ({ ...thing, versions: data.places.filter((place) => place.ref === thing.ref) })) ?? [];
});
const unlisted = computed(() => preview.value?.places.filter((place) => !things.value.some((item) => item.ref === place.ref)) ?? []);
const extra = computed(() => things.value.filter((thing) => !thing.own));
const action = computed(
    () =>
        'Erase here' +
        (others.value.length ? ' and in ' + others.value.length + (others.value.length === 1 ? ' other thing' : ' other things') : '')
);
let pending: AbortController | undefined;
const shield = ref(false);
let timer: number | undefined;

function lost(error: unknown) {
    if (is_map_lost(error)) {
        emit('failed', error);
        return true;
    }
    return false;
}

async function read(changed = false) {
    if (!chosen.value) return;
    pending?.abort();
    pending = new AbortController();
    const { signal } = pending;
    const { target, words } = chosen.value;
    preview.value = retry.value = undefined;
    checking.value = true;
    message.value = 'Checking all versions…';
    try {
        const data = await preview_erase(target, signal);
        if (signal.aborted) return;
        preview.value = data;
        // Unlisted items also make everywhere false. Only then do we need the short-text
        // thresholds from erased.py to choose the defaults.
        const bare = data.text.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');
        const long =
            data.everywhere || (data.unlisted > 0 && ([...bare].length >= 12 || (bare.match(/[\p{L}\p{N}_]+/gu)?.length ?? 0) >= 3));
        others.value = long ? extra.value.map((item) => item.ref) : [];
        message.value = changed || words !== data.text ? 'Something changed. Check this new preview before erasing.' : '';
        shield.value = true;
        window.clearTimeout(timer);
        timer = window.setTimeout(() => (shield.value = false), 500);
        if (changed && dialog.value) dialog.value.scrollTop = 0;
    } catch (error) {
        if (signal.aborted || lost(error)) return;
        if (error instanceof MapFailure && ['bad_transition', 'unknown_ref'].includes(error.code)) {
            emit(
                'erased',
                target.project,
                error.code === 'bad_transition' ? 'Already erased in another tab.' : 'That text is no longer available.'
            );
        } else message.value = 'Could not check this text. Reconnect and try again.';
    } finally {
        if (!signal.aborted) checking.value = false;
    }
}

async function confirm(event: MouseEvent) {
    // A second tap at the opener's position can land inside the new dialog.
    if (sending.value || (event.detail && shield.value)) return;
    let press = retry.value;
    if (!press) {
        if (!preview.value || !chosen.value) return;
        press = {
            op: 'erase_text',
            ...chosen.value.target,
            key: preview.value.key,
            press: new_press(),
            others: [...others.value],
        };
    }
    sending.value = true;
    message.value = 'Erasing…';
    cancel.value?.focus();
    try {
        const receipt = await erase_text(press, controller.signal);
        emit(
            'erased',
            press.project,
            shown(receipt.marker) +
                '. ' +
                later(receipt.everywhere) +
                (receipt.file === 'owed' ? ' Gone from the map. The file will be cleaned at the next bridge start.' : '')
        );
    } catch (error) {
        if (controller.signal.aborted || lost(error)) return;
        if (error instanceof MapFailure && error.code !== 'fault') {
            if (error.code === 'stale_rev' && chosen.value) return await read(true);
            if (retry.value) return emit('erased', press.project, 'The map changed. Open the text again to review it.');
            preview.value = undefined;
            message.value = error.code === 'full' ? 'This project has reached its erase limit.' : 'Erase refused. Review the text again.';
        } else {
            // A lost reply can mean the erase landed. Keep only the wordless press.
            preview.value = older.value = undefined;
            retry.value = press;
            message.value = 'No reply. The text may be gone. Retry sends the same press.';
            emit('uncertain', press.project);
        }
    } finally {
        sending.value = false;
        await nextTick();
        cancel.value?.focus();
    }
}

const KINDS: Record<string, string> = { edge: 'Link', case: 'Reading' };
const PARTS: Record<string, string> = { case: 'Case', exclusion: 'Exclusion', outcome: 'Outcome' };

async function read_older() {
    const { project, refs, choices: newest } = props.subject;
    if (!project || reading_older) return;
    reading_older = true;
    older_message.value = 'Reading older versions…';
    try {
        const { texts, more } = await older_texts(project, refs, controller.signal);
        const listed = (ref: string, text: string) => newest.some((choice) => choice.target.ref === ref && choice.words === text);
        older.value = texts
            .filter(({ ref, text }) => !is_marker(text) && !listed(ref, text))
            .map(({ ref, part, rev, at, field, text }) => {
                const words = shown(text).replace(/\s+/g, ' ').trim();
                const of = [ref === refs[0] ? '' : KINDS[ref.split('-')[0]], part && PARTS[part.split('-')[0]], FIELD_NAMES[field]];
                return {
                    target: { project, ref, part, rev, field },
                    words: text,
                    label: [
                        ...of.filter(Boolean),
                        new Date(at * 1000).toLocaleDateString(),
                        words.length > 48 ? words.slice(0, 47) + '…' : words,
                    ].join(' · '),
                };
            });
        older_message.value = !older.value.length ? 'No older text.' : more ? 'The newest ' + texts.length + ' are listed.' : '';
        await nextTick();
        (older.value.length ? picker : older_note).value?.focus();
    } catch (error) {
        if (!controller.signal.aborted && !lost(error)) older_message.value = 'Could not read older versions.';
    } finally {
        reading_older = false;
    }
}

function close() {
    if (!sending.value) emit('close');
}
onMounted(() => {
    dialog.value?.showModal();
    void read();
});
onBeforeUnmount(() => {
    if (sending.value && chosen.value) emit('erased', chosen.value.target.project, '');
    pending?.abort();
    window.clearTimeout(timer);
    controller.abort();
    dialog.value?.close();
});
</script>

<template>
    <dialog ref="dialog" aria-labelledby="erase-heading" @keydown.stop @cancel.prevent="close">
        <div class="bar">
            <h2 id="erase-heading">Erase text?</h2>
            <button ref="cancel" type="button" autofocus :disabled="sending" @click="close">{{ retry ? 'Close' : 'Cancel' }}</button>
        </div>
        <label v-if="choices.length > 1 || (choices.length && !chosen)"
            >Text to erase
            <select ref="picker" v-model="index" :disabled="sending" @change="read()">
                <option v-if="!chosen" :value="-1" disabled>Choose a text</option>
                <option v-for="(choice, i) in subject.choices" :key="i" :value="i">{{ choice.label }}</option>
                <optgroup v-if="older?.length" label="Older versions">
                    <option v-for="(choice, i) in older" :key="i" :value="subject.choices.length + i">{{ choice.label }}</option>
                </optgroup>
            </select>
        </label>
        <template v-if="subject.project">
            <button v-if="!older" class="older" type="button" :disabled="sending" @click="read_older">Older versions</button>
            <p v-if="older_message" ref="older_note" role="status" tabindex="-1">{{ older_message }}</p>
        </template>
        <p role="status">{{ message }}</p>
        <template v-if="preview">
            <blockquote>{{ preview.text }}</blockquote>
            <h3>Always erased</h3>
            <template v-for="(thing, i) in things" :key="thing.ref">
                <h3 v-if="!thing.own && things[i - 1]?.own">Same words elsewhere</h3>
                <div class="row">
                    <label v-if="!thing.own">
                        <input
                            type="checkbox"
                            :aria-label="thing.title ? thing.title + ' · ' + thing.ref : thing.ref"
                            v-model="others"
                            :value="thing.ref"
                            :disabled="sending"
                        />
                        {{ thing.title || thing.ref }}
                    </label>
                    <b v-else>{{
                        thing.title === preview.text && thing.ref === chosen?.target.ref
                            ? 'This ' + thing.ref.split('-')[0]
                            : thing.title || thing.ref
                    }}</b>
                    <details>
                        <summary>{{ thing.places }} {{ thing.places === 1 ? 'place' : 'places' }} · {{ thing.ref }}</summary>
                        <div v-for="(place, j) in thing.versions" :key="j">
                            {{ place.features ? 'Feature version' : 'Revision' }} {{ place.rev }} · {{ place.field }} ·
                            {{ new Date(place.at * 1000).toLocaleString() }}
                        </div>
                    </details>
                </div>
            </template>
            <p v-if="preview.unlisted">
                {{ preview.unlisted }} unlisted {{ preview.unlisted === 1 ? 'item keeps its' : 'items keep their' }} text.
            </p>
            <details v-if="unlisted.length">
                <summary>Places left out</summary>
                <div v-for="(place, i) in unlisted" :key="i">
                    {{ place.ref }} · {{ place.features ? 'Feature version' : 'Revision' }} {{ place.rev }} · {{ place.field }}
                </div>
            </details>
            <p v-if="preview.more">{{ preview.more }} more {{ preview.more === 1 ? 'place is' : 'places are' }} not shown.</p>
            <details>
                <summary>What stays · other wordings, plans…</summary>
                <div v-for="row in preview.left" :key="row.place">
                    {{ left[row.place] }}{{ row.has === null ? '' : row.has ? ' · contains these words' : ' · no match' }}
                </div>
                <p>Other tabs may show old words until they read the map again.</p>
            </details>
            <p>{{ later(preview.everywhere && extra.every((thing) => !thing.whole || others.includes(thing.ref))) }}</p>
            <p>No undo. This clears unsaved map drafts.</p>
            <button
                type="button"
                class="confirm"
                :style="{ pointerEvents: shield ? 'none' : undefined }"
                :disabled="sending"
                @click="confirm"
            >
                {{ action }}
            </button>
        </template>
        <button v-else-if="retry" type="button" :disabled="sending" @click="confirm">Retry the same erase</button>
        <button v-else-if="chosen && !checking" type="button" @click="read()">Check again</button>
    </dialog>
</template>

<style scoped>
dialog {
    width: min(30rem, calc(100vw - 3rem));
    max-height: 85dvh;
    padding: 0 18px 18px;
    box-sizing: border-box;
    border: 1px solid var(--line);
    border-radius: 10px;
    color: var(--rack-text);
    background: var(--rack-surface);
    overflow-wrap: anywhere;
}
dialog::backdrop {
    background: rgb(0 0 0 / 55%);
}
.bar {
    position: sticky;
    top: 0;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-block: 12px;
    background: inherit;
}
blockquote {
    margin: 12px 0;
    padding: 12px;
    white-space: pre-wrap;
    background: var(--rack-base);
    border-left: 3px solid var(--fui-accent);
}
h3 {
    margin: 16px 0 0;
    font-size: 1rem;
}
.row {
    border-bottom: 1px solid var(--line);
    padding-top: 8px;
}
label,
summary {
    display: flex;
    gap: 6px;
    align-items: center;
    flex-wrap: wrap;
    min-height: 44px;
    cursor: pointer;
}
summary {
    display: list-item;
    min-height: auto;
    padding-block: 11px;
    color: var(--fui-accent);
}
select {
    width: 100%;
}
input {
    width: 22px;
    height: 22px;
    accent-color: var(--fui-accent);
}
dialog button {
    min-height: 44px;
}
.project-map dialog .older {
    padding-inline: 0;
    border-color: transparent;
    background: transparent;
    font-weight: 400;
    color: var(--fui-accent);
}
dialog .confirm {
    margin-top: 8px;
    color: white;
    background: #a22537;
    border-color: transparent;
}
.project-map dialog .confirm:hover:enabled {
    color: white;
    background: #851b2a;
}
</style>
