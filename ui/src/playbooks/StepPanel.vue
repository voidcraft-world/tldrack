<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue';
import {
    PLAYBOOK_TITLE_MAX,
    PLAYBOOK_INSTRUCTION_MAX,
    PLAYBOOK_LINES_MAX,
    PLAYBOOK_LINE_MAX,
    PLAYBOOK_ROUNDS_MAX,
    PLAYBOOK_ROUNDS_MIN,
    playbook_agent_step_schema,
    playbook_loops,
    type PlaybookAgain,
    type PlaybookStep,
} from '@tldrack/schemas/playbooks';
import SkillPicker from './SkillPicker.vue';
import { ROUNDS_AT_FIRST } from './board-model.ts';
import type { Skills } from './playbooks-client.ts';

const props = defineProps<{
    step: PlaybookStep;
    steps: PlaybookStep[];
    directories: readonly string[];
    /** The skills its directory has. Undefined: they were not read. */
    offered?: Skills;
    /** The steps that REPEAT FROM offers: `repeat_choices`. */
    choices: PlaybookStep[];
    /** Why the last change of that control was not applied. */
    refused?: { at: 'again' | 'after'; why: string };
}>();
/** `typing`: the field a keystroke is in. */
const emit = defineEmits<{
    change: [step: PlaybookStep, typing?: string];
    after: [source: string, checked: boolean];
    look_up: [directory: string];
    repeat: [directory: string];
    again: [again?: PlaybookAgain];
}>();
const directory_id = useId();
const copy_id = useId();
const from_id = useId();

/** A saved directory that was removed from the list is still this step's. */
const places = computed(() => {
    const { step, directories } = props;
    return step.kind === 'agent' && !directories.includes(step.directory) ? [step.directory, ...directories] : directories;
});

const fields = { caveats: 'Known caveats', usual: 'Usual sub-steps' };
type Field = keyof typeof fields;
const drafts = ref({ usual: '', caveats: '' });
const errors = ref({ usual: '', caveats: '' });
const lines = (field: Field) =>
    drafts.value[field]
        .split('\n')
        .map((line) => line.trim())
        .filter(Boolean);

for (const field of Object.keys(fields) as Field[]) {
    watch(
        () => (props.step.kind === 'agent' ? props.step[field].join('\n') : ''),
        (saved) => {
            if (lines(field).join('\n') !== saved) drafts.value[field] = saved;
            errors.value[field] = '';
        },
        { immediate: true }
    );
}

function type_lines(field: Field) {
    if (props.step.kind !== 'agent') return;
    const values = lines(field);
    if (!playbook_agent_step_schema.shape[field].safeParse(values).success) {
        errors.value[field] =
            `Not applied. Use up to ${PLAYBOOK_LINES_MAX} different lines of at most ${PLAYBOOK_LINE_MAX} characters each.`;
        return;
    }
    errors.value[field] = '';
    if (values.join('\n') !== props.step[field].join('\n')) emit('change', { ...props.step, [field]: values }, field);
}

function repeat(select: HTMLSelectElement) {
    if (select.value) emit('repeat', select.value);
    select.value = '';
}

const again = computed(() => (props.step.kind === 'agent' ? props.step.again : undefined));
const ROUNDS = Array.from({ length: PLAYBOOK_ROUNDS_MAX - PLAYBOOK_ROUNDS_MIN + 1 }, (_, n) => n + PLAYBOOK_ROUNDS_MIN);
/** The last step of the loop this one is inside. It can end none of its own. */
const inside = computed(() => {
    const loop = playbook_loops(props.steps).find(({ step, steps }) => step !== props.step.id && steps.includes(props.step.id));
    return loop && props.steps.find(({ id }) => id === loop.step);
});
function set_again(next: PlaybookAgain, select: HTMLSelectElement, shown: string | number) {
    // As with the boxes of Runs after: the model can refuse it, and only its answer decides what the control shows.
    select.value = String(shown);
    emit('again', next);
}

function toggle_after(id: string, input: HTMLInputElement) {
    const checked = input.checked;
    // The model can refuse a loop. Only its answer decides which boxes stay checked.
    input.checked = props.step.after.includes(id);
    emit('after', id, checked);
}

/** What is being typed, as it is: a title is saved without the spaces at its ends, and never empty. */
const title = ref('');
watch(
    () => props.step.title,
    (saved) => {
        if (title.value.trim() !== saved) title.value = saved;
    },
    { immediate: true }
);
function type_title() {
    const text = title.value.trim();
    if (text && text !== props.step.title) emit('change', { ...props.step, title: text }, 'title');
}
const saved_artifact = computed(() => (props.step.kind === 'agent' ? (props.step.artifact ?? '') : ''));
const artifact = ref('');
watch(
    saved_artifact,
    (saved) => {
        if (artifact.value.trim() !== saved) artifact.value = saved;
    },
    { immediate: true }
);
function type_artifact() {
    const text = artifact.value.trim();
    if (props.step.kind !== 'agent' || text === saved_artifact.value) return;
    const step = { ...props.step };
    if (text) step.artifact = text;
    else delete step.artifact;
    emit('change', step, 'artifact');
}
</script>

<template>
    <aside aria-label="Step details">
        <h2>{{ step.kind }} step</h2>
        <label
            >Title
            <input v-model="title" :maxlength="PLAYBOOK_TITLE_MAX" @input="type_title" @change="title = step.title" />
        </label>
        <template v-if="step.kind === 'agent'">
            <label :for="directory_id">Directory</label>
            <select
                :id="directory_id"
                :value="step.directory"
                @change="emit('change', { ...step, directory: ($event.target as HTMLSelectElement).value })"
            >
                <option v-for="path in places" :key="path">{{ path }}</option>
            </select>
            <label
                >Instruction
                <textarea
                    rows="5"
                    :maxlength="PLAYBOOK_INSTRUCTION_MAX"
                    :value="step.instruction"
                    @input="emit('change', { ...step, instruction: ($event.target as HTMLTextAreaElement).value }, 'instruction')"
                ></textarea>
            </label>
            <label
                >Artifact
                <input
                    v-model="artifact"
                    :maxlength="PLAYBOOK_TITLE_MAX"
                    placeholder="Optional output title"
                    @input="type_artifact"
                    @change="artifact = saved_artifact"
                />
                <small v-if="step.artifact">Requires a file before this step can finish. You can still skip it.</small>
            </label>
            <SkillPicker
                :step="step"
                :offered="offered"
                @look_up="emit('look_up', $event)"
                @change="emit('change', { ...step, skills: $event })"
            />
            <label class="check"
                ><input type="checkbox" :checked="step.ask_first" @change="emit('change', { ...step, ask_first: !step.ask_first })" />ASK
                FIRST</label
            >
            <template v-for="(label, field) in fields" :key="field">
                <label
                    >{{ label }}
                    <textarea
                        v-model="drafts[field]"
                        rows="2"
                        placeholder="One per line"
                        :aria-invalid="!!errors[field]"
                        @input="type_lines(field)"
                    />
                </label>
                <p v-if="errors[field]" role="alert">{{ errors[field] }}</p>
            </template>
            <template v-if="directories.length">
                <label :for="copy_id">Copy step to</label>
                <select :id="copy_id" @change="repeat($event.target as HTMLSelectElement)">
                    <option value="">Choose a directory…</option>
                    <option v-for="path in directories" :key="path">{{ path }}</option>
                </select>
            </template>
        </template>
        <p v-else>You do this step yourself.</p>
        <div v-if="step.kind === 'agent'" class="again" role="group" aria-label="Loop">
            <p v-if="inside && !again">It repeats with the loop that ends at “{{ inside.title }}”.</p>
            <template v-else>
                <label :for="from_id">Repeat from</label>
                <select
                    :id="from_id"
                    :value="again?.from ?? ''"
                    @change="
                        set_again(
                            { from: ($event.target as HTMLSelectElement).value, rounds: again?.rounds ?? ROUNDS_AT_FIRST },
                            $event.target as HTMLSelectElement,
                            again?.from ?? ''
                        )
                    "
                >
                    <option v-if="!again" value="" disabled>It runs once</option>
                    <option v-for="one in choices" :key="one.id" :value="one.id">
                        {{ one.id === step.id ? 'This step' : one.title }}
                    </option>
                </select>
                <template v-if="again">
                    <div class="rounds">
                        <label
                            >Rounds, at most
                            <select
                                :value="again.rounds"
                                @change="
                                    set_again(
                                        { from: again.from, rounds: Number(($event.target as HTMLSelectElement).value) },
                                        $event.target as HTMLSelectElement,
                                        again.rounds
                                    )
                                "
                            >
                                <option v-for="count in ROUNDS" :key="count" :value="count">{{ count }}</option>
                            </select>
                        </label>
                        <button type="button" class="board-btn" @click="emit('again')">Take the loop off</button>
                    </div>
                    <small>The first pass counts. After each round this step’s agent says whether another one is needed.</small>
                </template>
            </template>
            <p v-if="refused?.at === 'again'" role="alert">{{ refused.why }}</p>
        </div>
        <fieldset v-if="steps.length > 1">
            <legend>Runs after</legend>
            <template v-for="other in steps" :key="other.id">
                <label v-if="other.id !== step.id" class="check">
                    <input
                        type="checkbox"
                        :checked="step.after.includes(other.id)"
                        @change="toggle_after(other.id, $event.target as HTMLInputElement)"
                    />
                    {{ other.title }}
                </label>
            </template>
            <p v-if="refused?.at === 'after'" role="alert">{{ refused.why }}</p>
        </fieldset>
    </aside>
</template>

<style scoped>
aside {
    overflow-wrap: anywhere;
}
aside :deep(label),
legend {
    display: block;
    margin: 20px 0 0;
    font-weight: 600;
}
aside :deep(input:not([type='checkbox'])),
aside :deep(select),
textarea {
    display: block;
    box-sizing: border-box;
    margin-top: 7px;
    width: 100%;
    background: var(--ground);
    color: var(--ink);
    font-weight: normal;
    font-family: inherit;
    font-size: 14px;
    line-height: 1.5;
    padding: 9px;
    border-radius: 4px;
    border: 1px solid var(--line);
}
textarea {
    resize: vertical;
}
fieldset {
    border: none;
    padding: 0;
    margin: 22px 0 0;
    min-width: 0;
}
.check {
    display: flex;
    gap: 8px;
    align-items: center;
    font-weight: 400;
    margin-top: 14px;
    cursor: pointer;
}
input[type='checkbox'] {
    accent-color: var(--accent);
    width: 16px;
    height: 16px;
    margin: 0;
    flex: none;
}
.rounds {
    display: flex;
    flex-wrap: wrap;
    align-items: end;
    gap: 8px;
}
aside .rounds label {
    flex: 1 1 110px;
    margin-top: 12px;
}
.rounds button {
    padding: 10px;
}
.again small {
    display: block;
    margin-top: 8px;
    line-height: 1.5;
}
p {
    line-height: 1.5;
    color: var(--muted);
}
aside :deep([role='alert']) {
    color: var(--warn);
}
</style>
