<template>
    <label v-if="hours !== null" class="st-wait" title="How long a finished worktree stays idle before it may go">
        AFTER
        <input
            type="number"
            data-setting="worktree.auto_cleanup_wait_hours"
            min="1"
            step="1"
            inputmode="numeric"
            aria-label="Hours a finished worktree stays idle before it is removed"
            :value="hours"
            :disabled="saving"
            @change="save($event.target as HTMLInputElement)"
        />
        H IDLE
    </label>
    <span v-if="problem" class="sd-cell__problem" role="alert">{{ problem }}</span>
</template>

<script setup lang="ts">
/**
 * The hours a finished worktree waits before the automatic cleanup may take it: `auto-cleanup-client.ts` — see the
 * note there. Saved on change; the field shows what the bridge holds, so a refused number goes back. A bridge without
 * the worktree plugin has no such route, and then nothing is drawn.
 */
import { onMounted, ref } from 'vue';

import { fetch_wait_hours, save_wait_hours } from './auto-cleanup-client.ts';

const hours = ref<number | null>(null);
const saving = ref(false);
const problem = ref<string | null>(null);

onMounted(async () => {
    const read = await fetch_wait_hours();
    if (read.ok) hours.value = read.data;
    else if (read.kind !== 'missing' && read.kind !== 'unreachable') problem.value = read.error;
});

async function save(field: HTMLInputElement): Promise<void> {
    saving.value = true;
    const saved = await save_wait_hours(field.valueAsNumber);
    saving.value = false;
    problem.value = saved.ok ? null : saved.error;
    if (saved.ok) hours.value = saved.data;
    field.value = String(hours.value);
}
</script>

<style scoped>
.st-wait {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font: 600 12px var(--fui-mono);
    letter-spacing: 0.06em;
}
.st-wait input {
    width: 8ch;
    padding: 4px 6px;
    border: 1px solid var(--lr-well-line);
    border-radius: 2px;
    background: var(--lr-well);
    color: inherit;
    font: inherit;
}
</style>
