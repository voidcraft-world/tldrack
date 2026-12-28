<script setup lang="ts">
/**
 * DESCRIBE IT, and ASK about one playbook (`of`): the operator's own words, and two presses that start a session which asks its questions and writes a draft. What
 * that session is told, and how a long text reaches it: owned by `bridge/tldrack/playbooks/ask.py` — see the note there. The
 * text goes only when a session has started, so a refused press can be sent again; the board keeps it while this is closed.
 *
 * The box has no `maxlength`: that attribute cuts a paste short without a word, so the room is counted and said.
 */
import { computed, onMounted, ref, useId, watch } from 'vue';
import { PLAYBOOK_ABOUT_MAX } from '@tldrack/schemas/playbooks';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { ARM_MS } from './run-view.ts';
import type { Book, PlaybooksDesk } from './playbooks-client.ts';

const props = defineProps<{
    books: readonly Book[];
    directories: readonly string[];
    describe: PlaybooksDesk['describe'];
    /** The one it is about. Without it the operator says which, or that it is a new one. */
    of?: Book;
}>();
const emit = defineEmits<{ close: []; open: [session: string]; started: [session: string] }>();
const about = defineModel<string>('about', { required: true });

const id = useId();
const box = ref<HTMLTextAreaElement>();
/** The key of the playbook to change. Empty: a new one. */
const change = ref(props.of?.key ?? '');
const picked = ref('');
/** One may be removed in Settings while this is open. */
const directory = computed(() => (props.directories.includes(picked.value) ? picked.value : (props.directories[0] ?? '')));
const saved = computed(() => props.books.filter((book) => book.id !== null));
const used = computed(() => [...about.value.trim()].length);
const over = computed(() => Math.max(0, used.value - PLAYBOOK_ABOUT_MAX));
const sending = ref(false);
const ready = computed(() => !sending.value && used.value > 0 && !over.value && directory.value !== '');
const problem = ref('');
const started = ref('');
const { armed, press, disarm } = useArmedAction(ARM_MS);

onMounted(() => box.value?.focus());
// The second press sends what the first one was about.
watch([about, change, directory], disarm);
watch(saved, (books) => {
    if (!books.some(({ key }) => key === change.value)) change.value = '';
});

async function send() {
    sending.value = true;
    problem.value = started.value = '';
    const answer = await props.describe(about.value.trim(), directory.value, change.value || null);
    sending.value = false;
    if ('error' in answer) problem.value = answer.error;
    else {
        started.value = answer.session;
        about.value = '';
        emit('started', answer.session);
    }
}
function submit() {
    if (ready.value) press('start', () => void send());
}
function chord(event: KeyboardEvent) {
    if (!(event.metaKey || event.ctrlKey) || event.isComposing) return;
    event.preventDefault();
    submit();
}
</script>

<template>
    <form
        class="describe"
        :aria-label="of ? 'Ask about this playbook' : 'Describe a playbook'"
        @submit.prevent="submit"
        @keydown.esc="emit('close')"
    >
        <div class="words">
            <label :for="`${id}-about`">{{
                of ? `What do you want to know or change about ${of.title}?` : 'What do you do, and in which order?'
            }}</label>
            <span v-if="used" :class="{ over }" :role="over ? 'alert' : undefined">
                {{ used.toLocaleString() }} / {{ PLAYBOOK_ABOUT_MAX.toLocaleString()
                }}{{ over ? ` · ${over.toLocaleString()} too many. Nothing was cut: shorten it to send it.` : '' }}
            </span>
        </div>
        <textarea
            :id="`${id}-about`"
            ref="box"
            v-model="about"
            :rows="of ? 3 : 5"
            :disabled="sending"
            autocomplete="off"
            :placeholder="
                of
                    ? 'For example: why does the second step wait? Or: just this once, also check the links before I review.'
                    : 'In your own words. For example: every Friday I update both projects, look at what changed, then write the notes.'
            "
            @keydown.enter="chord"
        ></textarea>
        <div class="picks">
            <div v-if="!of">
                <label :for="`${id}-change`">Write</label>
                <select :id="`${id}-change`" v-model="change" :disabled="sending">
                    <option value="">A new playbook</option>
                    <option v-for="book in saved" :key="book.key" :value="book.key">A change to {{ book.title }}</option>
                </select>
            </div>
            <div>
                <label :for="`${id}-directory`">Its session starts in</label>
                <select
                    :id="`${id}-directory`"
                    :value="directory"
                    :disabled="sending"
                    @change="picked = ($event.target as HTMLSelectElement).value"
                >
                    <option v-for="path in directories" :key="path">{{ path }}</option>
                </select>
            </div>
            <button type="submit" class="board-btn" :class="{ armed }" :disabled="!ready">
                {{ sending ? 'STARTING…' : armed ? 'START IT? PRESS AGAIN' : 'START A SESSION' }}
            </button>
            <button v-if="!of" type="button" class="board-btn" @click="emit('close')">Close</button>
        </div>
        <p v-if="problem" class="problem" role="alert">{{ problem }} What you wrote is still here.</p>
        <p v-else-if="started" role="status">
            {{ started }} has started. It asks its questions there, and its draft shows under Drafts.
            <button type="button" class="board-btn" @click="emit('open', started)">Open {{ started }}</button>
        </p>
        <p v-else-if="!directories.length" class="problem">It needs a saved directory. Add one in Settings → Directories.</p>
        <p v-else-if="of">
            Starts an agent on one of your accounts, and its terminal opens here. A change it proposes shows on the board as a ghost, and is
            in no playbook and no run until you approve it.
        </p>
        <p v-else>
            Starts an agent on one of your accounts. It asks you first, then proposes a draft. It is told to start nothing, and a draft
            cannot run until you accept it.
        </p>
    </form>
</template>

<style scoped>
.describe {
    flex-basis: 100%;
    display: grid;
    gap: 10px;
    padding: 4px 0 6px;
}
.words,
.picks {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
}
.words {
    justify-content: space-between;
}
.words span,
p {
    color: var(--muted);
    font-size: 13px;
}
.words .over,
.problem {
    color: var(--warn);
}
label {
    font-weight: 600;
}
.picks {
    align-items: end;
}
.picks div {
    flex: 1 1 200px;
    min-width: 0;
}
textarea,
select {
    box-sizing: border-box;
    width: 100%;
    padding: 9px;
    color: var(--ink);
    background: var(--ground);
    border: 1px solid var(--line);
    border-radius: 4px;
    font-family: inherit;
    font-size: 14px;
    line-height: 1.5;
}
select {
    margin-top: 6px;
}
textarea {
    resize: vertical;
    max-height: 40vh;
}
p {
    margin: 0;
    line-height: 1.5;
}
.armed {
    color: var(--warn);
    border-color: var(--warn);
}
</style>
