<script setup lang="ts">
import { mdiPlay, mdiStop } from '@mdi/js';
import ToolButton from './ToolButton.vue';
import ArtifactCard from './ArtifactCard.vue';
/**
 * RUN and STOP of the playbook on the board, two presses each. The first press on RUN opens a sheet: what will start and
 * where, and the notes for this one run. The second is in the sheet. When it is sent, and what each answer means: owned by
 * `playbooks-client.ts` — see the note there.
 *
 * RUN approves what the steps say. That is an instruction to their agents, not a lock, and the sheet must not promise more.
 */
import { computed, nextTick, ref, watch } from 'vue';
import { PLAYBOOK_NOTE_MAX, playbook_loops, playbook_unready } from '@tldrack/schemas/playbooks';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { ARM_MS, attention } from './run-view.ts';
import { going_for, loop_text } from './board-model.ts';
import type { Book, RunNotes } from './playbooks-client.ts';

const props = defineProps<{ book: Book; session_count?: number; now: number; picked?: string; marked: string | null }>();
const emit = defineEmits<{ start: []; stop: []; close: []; select: [id: string]; leave: []; note: [notes: RunNotes] }>();

const { armed, press, disarm } = useArmedAction(ARM_MS);
const open = ref(false);
const sheet = ref<HTMLElement>();
const run = computed(() => props.book.run);
const parallel = computed(() => !!props.book.editor?.body.parallel);
const can_start = computed(
    () => !run.value || (props.session_count === undefined && parallel.value && run.value.body.parallel && run.value.state === 'open')
);
const close_label = computed(() => {
    const count = props.session_count;
    if (count === undefined) return 'CLOSE SESSIONS';
    return count === 1 ? 'Close 1 session' : 'Close ' + count + ' sessions';
});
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
/** What the press approves more than one pass of. */
const loops = computed(() => playbook_loops(steps.value).map((loop) => ({ ...loop, text: loop_text(loop, steps.value) })));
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

watch([() => props.book.acting, () => props.session_count], disarm);
watch(
    () => props.book.rev,
    () => {
        if (run.value) open.value = false;
    }
);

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
            ><template v-if="session_count !== undefined || run.body.parallel">Run {{ run.seq }} · </template
            >{{ run.state === 'open' ? 'RUNNING' : run.state }} {{ going_for(run, now) }}</span
        >
        <ToolButton
            v-if="run.state === 'open'"
            :icon="mdiStop"
            class="danger"
            caption
            :disabled="!!book.acting"
            @click="press('stop', () => emit('stop'))"
            :label="book.acting === 'stop' ? 'STOPPING…' : armed === 'stop' ? 'STOP? PRESS AGAIN' : 'STOP'"
        />
        <template v-else>
            <span v-if="book.historical" class="past-date"
                >v{{ run.playbook_rev }} · {{ new Date(run.started_at * 1000).toLocaleString() }}</span
            >
            <button
                v-if="!book.historical && session_count !== 0"
                class="board-btn"
                :class="{ cleanup: session_count !== undefined, confirm: armed === 'close' }"
                :disabled="!!book.acting"
                @click="press('close', () => emit('close'))"
            >
                {{ book.acting === 'close_sessions' ? 'CLOSING…' : armed === 'close' ? 'CLOSE SESSIONS? PRESS AGAIN' : close_label }}
            </button>
            <button v-if="session_count === undefined" class="board-btn" :disabled="!!book.acting" @click="emit('leave')">
                {{ book.state ? 'Back to live run' : 'Back to editing' }}
            </button>
            <ol v-if="session_count === undefined" class="results" aria-label="Step results">
                <li v-for="(item, index) in run.steps" :key="item.step">
                    <strong>{{ run.body.steps[index].title }}</strong> · {{ item.state }}{{ item.by ? ' by ' + item.by : '' }}
                    <div v-if="item.result">{{ item.result }}</div>
                </li>
            </ol>
        </template>
    </template>
    <ToolButton
        v-if="can_start"
        class="action primary"
        :icon="mdiPlay"
        :label="run ? 'Run another' : 'RUN'"
        caption
        :aria-expanded="open"
        :disabled="!!book.acting"
        @click="show"
    />
    <p v-if="book.missing" class="hint problem" role="status">{{ book.missing }}</p>
    <p v-if="book.notice" class="hint" role="status">{{ book.notice }}</p>
    <p v-if="armed === 'close'" class="hint">Only idle sessions of this run will close.</p>
    <p v-if="armed === 'stop'" class="hint">STOP starts no more steps. Sessions that are at work go on.</p>
    <p v-if="book.problem && !open" class="hint problem" role="alert">{{ book.problem }}</p>

    <form
        v-if="open && can_start"
        ref="sheet"
        class="sheet"
        aria-label="Start a run"
        @submit.prevent="emit('start')"
        @keydown.esc="open = false"
    >
        <h2>{{ run ? 'Start another run · v' + book.rev : 'Start a run' }}</h2>
        <p v-if="parallel" class="problem">Parallel runs can edit the same files. Use separate notes to tell each run what to work on.</p>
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
                <span v-if="run && step.kind === 'agent' && run.playbook_rev !== book.rev">
                    {{ step.skills.map((skill) => '/' + skill).join(' ') }} {{ step.instruction }}
                </span>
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
        <p v-for="loop in loops" :key="loop.step" class="repeats">
            <strong>↻ {{ loop.text }}</strong> Starting this run approves all {{ loop.rounds }}. It ends sooner once
            {{ loop.steps.length > 1 ? 'its last step' : 'the step' }} asks for no other round, and STOP ends it at once.
        </p>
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
.board-btn.cleanup {
    background: var(--good);
    border-color: var(--good);
    color: var(--ground);
    font: 700 14px system-ui;
    letter-spacing: normal;
    text-transform: none;
    border-radius: 6px;
}
.board-btn.cleanup.confirm {
    background: var(--danger);
    border-color: var(--danger);
}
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
    line-height: 1.4;
    font-family: inherit;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: normal;
    text-transform: none;
    padding: 7px 10px;
    border-radius: 6px;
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
button:not(.tool) {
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
.sheet p.repeats {
    padding: 8px 10px;
    border-left: 4px solid var(--accent);
    background: var(--tint);
    color: var(--ink);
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
.presses button[type='submit'] {
    background: var(--good);
    color: var(--paper);
    border-color: var(--good);
    font-weight: 700;
}
.presses {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
}
</style>
