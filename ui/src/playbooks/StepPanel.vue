<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue';
import {
    PLAYBOOK_TITLE_MAX,
    PLAYBOOK_INSTRUCTION_MAX,
    PLAYBOOK_LINES_MAX,
    PLAYBOOK_LINE_MAX,
    playbook_agent_step_schema,
    type PlaybookStep,
} from '@tldrack/schemas/playbooks';
import SkillPicker from './SkillPicker.vue';
import type { Skills } from './playbooks-client.ts';

const props = defineProps<{
    step: PlaybookStep;
    steps: PlaybookStep[];
    directories: readonly string[];
    /** The skills its directory has. Undefined: they were not read. */
    offered?: Skills;
}>();
/** `typing`: the field a keystroke is in. */
const emit = defineEmits<{
    change: [step: PlaybookStep, typing?: string];
    after: [source: string, checked: boolean];
    look_up: [directory: string];
    repeat: [directory: string];
}>();
const directory_id = useId();
const copy_id = useId();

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
p {
    line-height: 1.5;
    color: var(--muted);
}
aside :deep([role='alert']) {
    color: var(--warn);
}
</style>
