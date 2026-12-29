<script setup lang="ts">
import { mdiCheck, mdiSkipNext, mdiRefresh, mdiClose } from '@mdi/js';
import ToolButton from './ToolButton.vue';
import ArtifactCard from './ArtifactCard.vue';
import { computed, ref, watch } from 'vue';
import { PLAYBOOK_LINE_MAX, playbook_done_schema, type PlaybookRunStep, type PlaybookStep } from '@tldrack/schemas/playbooks';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { going_for, needs_text } from './board-model.ts';
import { ARM_MS, controls, needs_operator, session_closed, type StepPress } from './run-view.ts';

const props = defineProps<{ step: PlaybookStep; progress: PlaybookRunStep; now: number; open: boolean; busy: boolean }>();
const emit = defineEmits<{ act: [action: StepPress, text?: string]; visit: [] }>();
const buttons = computed(() => (props.open ? controls(props.progress, props.step) : []));
const icons = { done: mdiCheck, skip: mdiSkipNext, retry: mdiRefresh, close: mdiClose };
const result = ref('');
const line = computed(() => result.value.trim() || undefined);
const invalid = computed(() => !playbook_done_schema.shape.text.safeParse(line.value).success);
const session = computed(() => props.progress.session?.name);
const { armed, press, disarm } = useArmedAction(ARM_MS);
watch([session, () => props.progress.rev, () => props.progress.needs, () => props.open, () => props.busy], disarm);
function act(action: StepPress) {
    if (action === 'close') press(action, () => emit('act', action));
    else if (action === 'done') emit('act', action, line.value);
    else emit('act', action);
}
</script>

<template>
    <aside aria-label="Step details">
        <h2>{{ step.kind }} step</h2>
        <h3>{{ step.title }}</h3>
        <p class="state">{{ progress.needs ?? progress.state }} {{ going_for(progress, now) }}</p>
        <template v-if="step.kind === 'agent' && step.artifact">
            <ArtifactCard :label="step.artifact" :progress="progress" />
            <p v-if="open && !progress.delivery && progress.state !== 'skipped'">
                Waiting for the agent to deliver a file with <code>tldrack playbook done --artifact FILE "result"</code>. Skip to continue
                without it.
            </p>
        </template>
        <div v-if="needs_text(progress)" class="reason" :class="{ urgent: needs_operator(progress) }">
            <strong v-if="needs_operator(progress)">Needs you</strong>
            <div>{{ needs_text(progress) }}</div>
            <div v-if="progress.needs === 'held'">Starts automatically when free.</div>
        </div>
        <button v-if="session" class="board-btn visit" @click="emit('visit')">Open {{ session }} on the rack ↗</button>
        <p v-else-if="session_closed(progress)">Its session is not on the rack. ↺ there reopens one that closed lately.</p>
        <div v-if="buttons.length" class="controls">
            <label v-if="buttons.includes('done')" class="result">
                Result for later steps (optional)
                <input v-model="result" type="text" :maxlength="PLAYBOOK_LINE_MAX" :disabled="busy" :aria-invalid="invalid" />
            </label>
            <p v-if="invalid" role="alert" class="warning">Use a single line of up to {{ PLAYBOOK_LINE_MAX }} characters.</p>
            <ToolButton
                v-for="action in buttons"
                :key="action"
                :icon="icons[action]"
                caption
                :class="{ action: action === 'done', danger: action === 'close', store: action === 'skip' }"
                :label="action === 'close' ? (armed ? 'CLOSE SESSION? PRESS AGAIN' : 'CLOSE SESSION') : action.toUpperCase()"
                :disabled="busy || (action === 'done' && invalid)"
                @click="act(action)"
            />
        </div>
        <p v-if="armed" class="warning">This ends {{ session }}. Any work still running there will stop.</p>
        <p v-else-if="buttons.includes('close')">Close this session before retrying.</p>
        <template v-if="progress.result">
            <h2>Result</h2>
            <p>{{ progress.result }}</p>
        </template>
        <template v-if="progress.caveats.length">
            <h2>Caveats · {{ progress.caveats.length }}</h2>
            <ul>
                <li v-for="(caveat, index) in progress.caveats" :key="index">{{ caveat.text }} <b v-if="caveat.again">next run too</b></li>
            </ul>
        </template>
        <template v-if="progress.sub_steps.length">
            <h2>Sub-steps · {{ progress.sub_steps.length }}</h2>
            <ol>
                <li v-for="sub in progress.sub_steps" :key="sub.n">
                    <b>{{ sub.state }}</b> {{ sub.text }}
                </li>
            </ol>
        </template>
        <template v-if="progress.note">
            <h2>Your note</h2>
            <p class="lines">{{ progress.note }}</p>
        </template>
        <template v-if="step.kind === 'agent'">
            <h2>Directory</h2>
            <p>{{ step.directory }}</p>
            <template v-if="step.instruction">
                <h2>Instruction</h2>
                <p class="lines">{{ step.instruction }}</p>
            </template>
        </template>
    </aside>
</template>

<style scoped>
aside {
    overflow-wrap: anywhere;
    line-height: 1.5;
}
h3 {
    margin: 8px 0;
    font-size: 18px;
}
aside h2:not(:first-child) {
    margin-top: 20px;
    border-top: 1px solid var(--line);
    padding-top: 16px;
}
p,
ol,
ul {
    margin: 8px 0;
}
.lines {
    white-space: pre-line;
}
.state,
b {
    text-transform: uppercase;
    font: 600 12px var(--fui-mono);
    color: var(--accent);
}
.reason {
    margin: 14px 0;
    padding: 10px;
    border-left: 4px solid var(--muted);
    background: var(--ground);
}
.urgent {
    border-color: var(--warn);
    background: color-mix(in srgb, var(--warn) 10%, var(--paper));
}
.urgent strong,
.warning,
ul li::marker {
    color: var(--warn);
}
.controls {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 14px;
}
.result {
    flex-basis: 100%;
    min-width: 0;
    font-weight: 600;
}
.result input {
    display: block;
    box-sizing: border-box;
    margin-top: 4px;
    width: 100%;
    padding: 7px;
    border: 1px solid var(--line);
    border-radius: 4px;
    background: var(--ground);
    color: var(--ink);
    font-family: inherit;
    font-size: 14px;
    line-height: 1.5;
}
button {
    padding: 8px;
    white-space: normal;
    max-width: 100%;
    overflow-wrap: anywhere;
}
.visit {
    margin-top: 6px;
}
ol,
ul {
    padding-left: 22px;
}
ul b {
    display: block;
    margin-top: 4px;
}
li {
    margin-bottom: 8px;
}
</style>
