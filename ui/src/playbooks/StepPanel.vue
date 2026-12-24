<script setup lang="ts">
import { ref, watch } from 'vue';
import {
    PLAYBOOK_TITLE_MAX,
    PLAYBOOK_INSTRUCTION_MAX,
    PLAYBOOK_SKILLS_MAX,
    PLAYBOOK_SKILL_RE,
    type PlaybookStep,
} from '@tldrack/schemas/playbooks';
import type { Progress } from './board-model.ts';

const props = defineProps<{ step: PlaybookStep; steps: PlaybookStep[]; directories: string[]; progress?: Progress }>();
const emit = defineEmits<{ change: [step: PlaybookStep]; after: [source: string, checked: boolean] }>();
const skills = ref('');
const error = ref('');
watch(
    () => (props.step.kind === 'agent' ? props.step.skills : []),
    (names) => {
        skills.value = names.join(', ');
        error.value = '';
    },
    { immediate: true }
);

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

function toggle_after(id: string, input: HTMLInputElement) {
    const checked = input.checked;
    // The model can refuse a loop. Only its answer decides which boxes stay checked.
    input.checked = props.step.after.includes(id);
    emit('after', id, checked);
}

function change_title(input: HTMLInputElement) {
    const title = input.value.trim();
    input.value = title || props.step.title;
    if (title && title !== props.step.title) emit('change', { ...props.step, title });
}
</script>

<template>
    <aside aria-label="Step details">
        <h2>{{ step.kind }} step</h2>
        <template v-if="progress">
            <h3>{{ step.title }}</h3>
            <p v-if="step.kind === 'agent'">{{ step.directory }}</p>
            <p v-if="progress.line" class="question">{{ progress.line }}</p>
            <p v-else class="state">{{ progress.state }}</p>
            <p v-for="sub in progress.sub_steps" :key="sub.n">{{ sub.text }} · {{ sub.state }}</p>
            <template v-if="step.kind === 'agent'">
                <h2>Instruction</h2>
                <p>{{ step.instruction }}</p>
            </template>
        </template>
        <template v-else>
            <label
                >Title
                <input :value="step.title" :maxlength="PLAYBOOK_TITLE_MAX" @change="change_title($event.target as HTMLInputElement)" />
            </label>
            <template v-if="step.kind === 'agent'">
                <label
                    >Directory
                    <select
                        :value="step.directory"
                        @change="emit('change', { ...step, directory: ($event.target as HTMLSelectElement).value })"
                    >
                        <option v-for="path in directories" :key="path">{{ path }}</option>
                    </select>
                </label>
                <label
                    >Instruction
                    <textarea
                        rows="5"
                        :maxlength="PLAYBOOK_INSTRUCTION_MAX"
                        :value="step.instruction"
                        @change="emit('change', { ...step, instruction: ($event.target as HTMLTextAreaElement).value })"
                    ></textarea>
                </label>
                <label
                    >Skills
                    <input v-model="skills" placeholder="Comma-separated names" :aria-invalid="!!error" @change="change_skills" />
                </label>
                <p v-if="error" role="alert">{{ error }}</p>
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
.state {
    text-transform: uppercase;
    color: var(--accent);
}
.question,
[role='alert'] {
    color: var(--warn);
}
</style>
