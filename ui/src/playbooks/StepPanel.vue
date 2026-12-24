<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
    PLAYBOOK_TITLE_MAX,
    PLAYBOOK_INSTRUCTION_MAX,
    PLAYBOOK_SKILLS_MAX,
    PLAYBOOK_SKILL_RE,
    type PlaybookRunStep,
    type PlaybookStep,
} from '@tldrack/schemas/playbooks';
import { going_for, needs_text } from './board-model.ts';
import type { Skills } from './playbooks-client.ts';

const props = defineProps<{
    step: PlaybookStep;
    steps: PlaybookStep[];
    directories: readonly string[];
    /** The skills its directory has. Undefined: they were not read. */
    offered?: Skills;
    progress?: PlaybookRunStep;
    now: number;
}>();
/** `typing`: the field a keystroke is in. */
const emit = defineEmits<{
    change: [step: PlaybookStep, typing?: string];
    after: [source: string, checked: boolean];
    look_up: [directory: string];
}>();
const skills = ref('');
const error = ref('');
watch(
    // Its text: the same names in a new list must not take away what is being typed.
    () => (props.step.kind === 'agent' ? props.step.skills.join(', ') : ''),
    (names) => {
        skills.value = names;
        error.value = '';
    },
    { immediate: true }
);
/** A saved directory that was removed from the list is still this step's. */
const places = computed(() => {
    const { step, directories } = props;
    return step.kind === 'agent' && !directories.includes(step.directory) ? [step.directory, ...directories] : directories;
});

function change_skills() {
    const step = props.step;
    if (step.kind !== 'agent') return;
    const names = skills.value.split(/[,\s]+/).filter(Boolean);
    if (
        names.length > PLAYBOOK_SKILLS_MAX ||
        new Set(names).size !== names.length ||
        !names.every((name) => PLAYBOOK_SKILL_RE.test(name))
    ) {
        error.value = `Use up to ${PLAYBOOK_SKILLS_MAX} different skill names, without a slash.`;
        return;
    }
    emit('change', { ...step, skills: names });
}

watch(
    () => (props.step.kind === 'agent' && !props.progress ? props.step.directory : null),
    (directory) => directory !== null && emit('look_up', directory),
    { immediate: true }
);
/** What can still be added, the directory's own first. */
const groups = computed(() => {
    const { step, offered = [] } = props;
    if (step.kind !== 'agent' || step.skills.length >= PLAYBOOK_SKILLS_MAX) return [];
    const more = offered.filter(({ name }) => !step.skills.includes(name));
    return [
        { label: 'In this directory', skills: more.filter(({ from }) => from === 'directory') },
        { label: 'From your Claude accounts', skills: more.filter(({ from }) => from === 'account') },
    ].filter(({ skills: some }) => some.length);
});
function add_skill(select: HTMLSelectElement) {
    const name = select.value;
    select.value = '';
    if (props.step.kind === 'agent' && name) emit('change', { ...props.step, skills: [...props.step.skills, name] });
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
</script>

<template>
    <aside aria-label="Step details">
        <h2>{{ step.kind }} step</h2>
        <template v-if="progress">
            <h3>{{ step.title }}</h3>
            <p v-if="step.kind === 'agent'">{{ step.directory }}</p>
            <p class="state">{{ progress.state }} {{ going_for(progress, now) }}</p>
            <p v-if="needs_text(progress)" class="question">{{ needs_text(progress) }}</p>
            <p v-for="sub in progress.sub_steps" :key="sub.n">{{ sub.text }} · {{ sub.state }}</p>
            <p v-for="caveat in progress.caveats" :key="caveat.text" class="question">{{ caveat.text }}</p>
            <template v-if="progress.result">
                <h2>Result</h2>
                <p>{{ progress.result }}</p>
            </template>
            <template v-if="progress.note">
                <h2>Your note</h2>
                <p class="lines">{{ progress.note }}</p>
            </template>
            <template v-if="step.kind === 'agent' && step.instruction">
                <h2>Instruction</h2>
                <p class="lines">{{ step.instruction }}</p>
            </template>
        </template>
        <template v-else>
            <label
                >Title
                <input v-model="title" :maxlength="PLAYBOOK_TITLE_MAX" @input="type_title" @change="title = step.title" />
            </label>
            <template v-if="step.kind === 'agent'">
                <label
                    >Directory
                    <select
                        :value="step.directory"
                        @change="emit('change', { ...step, directory: ($event.target as HTMLSelectElement).value })"
                    >
                        <option v-for="path in places" :key="path">{{ path }}</option>
                    </select>
                </label>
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
                    >Skills
                    <input v-model="skills" placeholder="Comma-separated names" :aria-invalid="!!error" @change="change_skills" />
                </label>
                <p v-if="error" role="alert">{{ error }}</p>
                <select v-if="groups.length" aria-label="Add a skill" @change="add_skill($event.target as HTMLSelectElement)">
                    <option value="">Add a skill…</option>
                    <optgroup v-for="group in groups" :key="group.label" :label="group.label">
                        <option v-for="skill in group.skills" :key="skill.name" :value="skill.name" :title="skill.about ?? undefined">
                            {{ skill.name }}{{ skill.partial ? ' (only on some accounts)' : ''
                            }}{{ skill.about ? ` · ${skill.about.slice(0, 80)}` : '' }}
                        </option>
                    </optgroup>
                </select>
                <label class="check"
                    ><input
                        type="checkbox"
                        :checked="step.ask_first"
                        @change="emit('change', { ...step, ask_first: !step.ask_first })"
                    />ASK FIRST</label
                >
            </template>
            <p v-else>You do this step yourself.</p>
        </template>
        <fieldset v-if="steps.length > 1 && !progress">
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
label,
legend {
    display: block;
    margin: 20px 0 0;
    font-weight: 600;
}
input:not([type='checkbox']),
select,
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
.lines {
    white-space: pre-line;
}
.state {
    text-transform: uppercase;
    color: var(--accent);
}
.question,
[role='alert'] {
    color: var(--warn);
}
</style>
