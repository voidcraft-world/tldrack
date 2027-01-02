<script setup lang="ts">
import { ref } from 'vue';
import type { MapEnrolled, MapEnrolledReply, MapRequestInput } from '@tldrack/schemas/project-map.ts';

const { settings } = defineProps<{ settings: MapEnrolledReply; busy: boolean; pilot_link: (project: string) => string }>();
const emit = defineEmits<{ manage: [request: Extract<MapRequestInput, { op: 'configure' | 'enroll' | 'reconcile' }>] }>();
const repository = ref('');

function enroll(): void {
    const repo = settings.repositories.find(({ key }) => key === repository.value);
    if (repo) emit('manage', { op: 'enroll', repository: repo.key, label: repo.label, anew: false });
}

function configure(project: MapEnrolled): void {
    emit('manage', { op: 'configure', project: project.id, if_rev: project.rev, label: null, enabled: !project.enabled });
}
</script>

<template>
    <h2>Manage projects</h2>
    <label>
        <span>Repository</span>
        <select v-model="repository">
            <option value="">Choose a repository</option>
            <option v-for="repo in settings.repositories" :key="repo.key" :value="repo.key">{{ repo.label }} · {{ repo.key }}</option>
        </select>
    </label>
    <button :disabled="!repository || busy" @click="enroll">Enroll repository</button>
    <div v-for="item in settings.projects" :key="item.id" class="setting">
        <p>{{ item.label }} · {{ item.repository ?? item.id }} · {{ item.enabled ? 'Enabled' : 'Off' }}</p>
        <p v-if="item.standing">Repository · {{ item.standing.replaceAll('_', ' ') }}</p>
        <a v-if="item.enabled" :href="pilot_link(item.id)">Open local pilot</a>
        <button :disabled="busy" @click="configure(item)">{{ item.enabled ? 'Turn off' : 'Enable' }}</button>
        <button
            v-if="item.standing"
            :disabled="busy || !repository"
            @click="emit('manage', { op: 'reconcile', project: item.id, if_rev: item.rev, repository })"
        >
            Reconnect to selected repository
        </button>
    </div>
</template>

<style scoped>
.setting {
    margin-top: 12px;
    padding: 8px 0;
    border-top: 1px solid var(--line);
}
</style>
