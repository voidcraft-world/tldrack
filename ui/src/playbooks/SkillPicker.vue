<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { PLAYBOOK_SKILLS_MAX, PLAYBOOK_SKILL_RE, type PlaybookAgentStep } from '@tldrack/schemas/playbooks';
import type { Skills } from './playbooks-client.ts';

const props = defineProps<{ step: PlaybookAgentStep; offered?: Skills }>();
const emit = defineEmits<{ change: [skills: string[]]; look_up: [directory: string] }>();
const skills = ref('');
const error = ref('');
watch(
    // Its text: the same names in a new list must not take away what is being typed.
    () => props.step.skills.join(', '),
    (names) => {
        skills.value = names;
        error.value = '';
    },
    { immediate: true }
);
function change_skills() {
    const names = skills.value.split(/[,\s]+/).filter(Boolean);
    if (
        names.length > PLAYBOOK_SKILLS_MAX ||
        new Set(names).size !== names.length ||
        !names.every((name) => PLAYBOOK_SKILL_RE.test(name))
    ) {
        error.value = `Use up to ${PLAYBOOK_SKILLS_MAX} different skill names, without a slash.`;
        return;
    }
    emit('change', names);
}

watch(
    () => props.step.directory,
    (directory) => emit('look_up', directory),
    { immediate: true }
);
/** What can still be added, the directory's own first. */
const groups = computed(() => {
    const { step, offered = [] } = props;
    if (step.skills.length >= PLAYBOOK_SKILLS_MAX) return [];
    const more = offered.filter(({ name }) => !step.skills.includes(name));
    return [
        { label: 'In this directory', skills: more.filter(({ from }) => from === 'directory') },
        { label: 'From your Claude accounts', skills: more.filter(({ from }) => from === 'account') },
    ].filter(({ skills: some }) => some.length);
});
function add_skill(select: HTMLSelectElement) {
    const name = select.value;
    select.value = '';
    if (name) emit('change', [...props.step.skills, name]);
}
</script>

<template>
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
</template>
