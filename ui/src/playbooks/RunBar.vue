<script setup lang="ts">
import ArtifactCard from './ArtifactCard.vue';
/**
 * RUN and STOP of the playbook on the board, two presses each. The first press on RUN opens a sheet: what will start and
 * where, and the notes for this one run. The second is in the sheet. When it is sent, and what each answer means: owned by
 * `playbooks-client.ts` — see the note there.
 *
 * RUN approves what the steps say. That is an instruction to their agents, not a lock, and the sheet must not promise more.
 */
import { computed, nextTick, ref, watch } from 'vue';
import { PLAYBOOK_NOTE_MAX, playbook_unready } from '@tldrack/schemas/playbooks';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { ARM_MS, attention } from './run-view.ts';
import { going_for } from './board-model.ts';
import type { Book, RunNotes } from './playbooks-client.ts';

const props = defineProps<{ book: Book; now: number; picked?: string; marked: string | null }>();
const emit = defineEmits<{ start: []; stop: []; close: []; select: [id: string]; leave: []; note: [notes: RunNotes] }>();

const { armed, press, disarm } = useArmedAction(ARM_MS);
const open = ref(false);
const sheet = ref<HTMLElement>();
const run = computed(() => props.book.run);
const outputs = computed(() => {
    const current = run.value;
    return (
        current?.body.steps.flatMap((step, i) =>
            step.kind === 'agent' && step.artifact ? [{ id: step.id, label: step.artifact, progress: current.steps[i] }] : []
        ) ?? []
    );
});
const waiting = computed(() => attention(run.value?.steps ?? [], props.picked));
const steps = computed(() => props.book.editor?.body.steps ?? []);
/** Why it cannot run as it is, so that nobody writes notes for nothing. */
const unready = computed(() => {
    if (!steps.value.length) return 'Add a step first.';
    const names = playbook_unready({ steps: steps.value });
    const titles = steps.value.filter(({ id }) => names.includes(id)).map(({ title }) => title);
    return titles.length ? `Needs an instruction or a skill first: ${titles.join(', ')}` : null;
});

watch([() => props.book.key, () => run.value?.id, () => run.value?.state], () => {
    disarm();
    open.value = false;
});

watch(() => props.book.acting, disarm);

async function show() {
    open.value = !open.value;
    await nextTick();
    sheet.value?.querySelector('textarea')?.focus();
}

function note_step(id: string, text: string) {
    const { notes } = props.book;
    emit('note', { ...notes, steps: { ...notes.steps, [id]: text } });
}
</script>

<template>
    <template v-if="run">
        <div v-if="outputs.length" class="outputs" aria-label="Run artifacts">
            <ArtifactCard v-for="output in outputs" :key="output.id" :label="output.label" :progress="output.progress" />
        </div>
        <button v-if="waiting.next" class="board-btn next" @click="emit('select', waiting.next)">
            ! {{ waiting.count }} {{ waiting.count === 1 ? 'needs' : 'need' }} you · Next →
        </button>
        <span class="run" :class="[run.state, { waiting: waiting.count }]" role="status"
            >{{ run.state === 'open' ? 'RUNNING' : run.state }} {{ going_for(run, now) }}</span
        >
        <button v-if="run.state === 'open'" class="board-btn" :disabled="!!book.acting" @click="press('stop', () => emit('stop'))">
            {{ book.acting === 'stop' ? 'STOPPING…' : armed === 'stop' ? 'STOP? PRESS AGAIN' : 'STOP' }}
        </button>
        <template v-else>
            <span v-if="book.historical" class="past-date"
                >v{{ run.playbook_rev }} · {{ new Date(run.started_at * 1000).toLocaleString() }}</span
            >
            <button v-if="!book.historical" class="board-btn" :disabled="!!book.acting" @click="press('close', () => emit('close'))">
                {{ book.acting === 'close_sessions' ? 'CLOSING…' : armed === 'close' ? 'CLOSE SESSIONS? PRESS AGAIN' : 'CLOSE SESSIONS' }}
            </button>
            <button class="board-btn" :disabled="!!book.acting" @click="emit('leave')">
                {{ book.state ? 'Back to live run' : 'Back to editing' }}
            </button>
            <ol class="results" aria-label="Step results">
                <li v-for="(item, index) in run.steps" :key="item.step">
                    <strong>{{ run.body.steps[index].title }}</strong> · {{ item.state }}{{ item.by ? ' by ' + item.by : '' }}
                    <div v-if="item.result">{{ item.result }}</div>
                </li>
            </ol>
        </template>
    </template>
    <button v-else class="board-btn" :aria-expanded="open" :disabled="!!book.acting" @click="show">RUN</button>
    <p v-if="book.missing" class="hint problem" role="status">{{ book.missing }}</p>
    <p v-if="book.notice" class="hint" role="status">{{ book.notice }}</p>
    <p v-if="armed === 'close'" class="hint">Only idle sessions of this run will close.</p>
    <p v-if="armed === 'stop'" class="hint">STOP starts no more steps. Sessions that are at work go on.</p>
    <p v-if="book.problem && !open" class="hint problem" role="alert">{{ book.problem }}</p>

    <form
        v-if="open && !run"
        ref="sheet"
        class="sheet"
        aria-label="Start a run"
        @submit.prevent="emit('start')"
        @keydown.esc="open = false"
    >
        <h2>Start a run</h2>
        <label
            >Note for this run
            <textarea
                rows="2"
                :maxlength="PLAYBOOK_NOTE_MAX"
                :value="book.notes.run"
                :disabled="!!book.acting"
                placeholder="Optional. Every step reads it."
                @input="emit('note', { ...book.notes, run: ($event.target as HTMLTextAreaElement).value })"
            ></textarea>
        </label>
        <div class="steps">
            <label v-for="step in steps" :key="step.id"
                >{{ step.title }}
                <span
                    >{{ step.kind === 'agent' ? step.directory : 'You do this step' }}
                    <b v-if="step.kind === 'agent' && step.artifact"> · Required artifact · {{ step.artifact }}</b>
                    <b v-if="step.kind === 'agent' && step.directory === marked" class="your-pane">Your pane</b></span
                >
                <textarea
                    rows="1"
                    :maxlength="PLAYBOOK_NOTE_MAX"
                    :value="book.notes.steps[step.id] ?? ''"
                    :disabled="!!book.acting"
                    placeholder="Optional note for this step"
                    @input="note_step(step.id, ($event.target as HTMLTextAreaElement).value)"
                ></textarea>
            </label>
        </div>
        <p>
            RUN starts an agent in each directory above and approves what these steps say, and nothing more. That tells the agents what they
            may do. It does not lock them.
        </p>
        <p v-if="book.problem || unready" class="problem" role="alert">{{ book.problem ?? unready }}</p>
        <div class="presses">
            <button type="button" class="board-btn" @click="open = false">Cancel</button>
            <button type="submit" class="board-btn" :disabled="!!book.acting || !!unready">
                {{ book.acting ? 'STARTING…' : 'START THE RUN' }}
            </button>
        </div>
    </form>
</template>

<style scoped>
.outputs {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr));
    flex-basis: 100%;
    min-width: 0;
    gap: 4px;
    max-height: 104px;
    overflow: auto;
}
.run {
    font: 600 12px var(--fui-mono);
    color: var(--good);
    text-transform: uppercase;
}
.next.board-btn {
    background: var(--warn);
    color: var(--paper);
    border: none;
    font: 700 15px var(--fui-mono);
    text-transform: uppercase;
    padding: 10px 14px;
}
.run.waiting {
    color: var(--warn);
}
.results {
    flex-basis: 100%;
    overflow: auto;
    max-height: min(20vh, 140px);
    margin: 0;
    padding: 0 0 0 20px;
    line-height: 1.5;
    overflow-wrap: anywhere;
}
.results li {
    margin-top: 5px;
}
.results div {
    color: var(--muted);
}
.past-date,
.run.stopped {
    color: var(--muted);
}
button {
    padding: 7px 10px;
}
.hint {
    flex-basis: 100%;
    margin: 4px 0 0;
    text-align: right;
    color: var(--muted);
}
.problem,
.hint.problem {
    color: var(--warn);
}
.sheet {
    position: absolute;
    z-index: 10;
    top: 100%;
    right: 12px;
    box-sizing: border-box;
    width: min(440px, calc(100% - 24px));
    max-height: 60vh;
    overflow: auto;
    padding: 18px;
    background: var(--paper);
    border: 1px solid var(--accent);
    border-radius: 6px;
    box-shadow: 0 10px 30px #0004;
    overflow-wrap: anywhere;
}
.sheet h2 {
    margin: 0 0 12px;
}
.sheet label {
    display: block;
    margin-top: 12px;
    font-weight: 600;
}
.sheet label span {
    display: block;
    color: var(--muted);
    font: 13px var(--fui-mono);
}
.sheet p {
    color: var(--muted);
    line-height: 1.5;
}
.sheet p.problem {
    color: var(--warn);
}
textarea {
    display: block;
    box-sizing: border-box;
    width: 100%;
    margin-top: 6px;
    padding: 8px;
    resize: vertical;
    font-family: inherit;
    font-size: 14px;
    line-height: 1.5;
    color: var(--ink);
    background: var(--ground);
    border: 1px solid var(--line);
    border-radius: 4px;
}
.presses {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
}
</style>
