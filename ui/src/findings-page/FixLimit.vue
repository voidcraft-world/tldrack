<script setup lang="ts">
/** How many fix jobs are at work at once. A choice is sent at once, and stops nothing that is at work. */
import { FIX_LIMIT_MAX, FIX_LIMIT_MIN } from '@tldrack/schemas/fixes.ts';

defineProps<{ limit: number; disabled: boolean }>();
const emit = defineEmits<{ limit: [limit: number] }>();
const CHOICES = Array.from({ length: FIX_LIMIT_MAX - FIX_LIMIT_MIN + 1 }, (_, i) => FIX_LIMIT_MIN + i);
</script>

<template>
    <label class="limit">
        At once
        <select
            class="rack-panel-input"
            data-act="fix-limit"
            :value="limit"
            :disabled="disabled"
            @change="emit('limit', Number(($event.target as HTMLSelectElement).value))"
        >
            <option v-for="choice in CHOICES" :key="choice" :value="choice">{{ choice }}</option>
        </select>
    </label>
</template>

<style scoped>
.limit {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--rack-muted);
    white-space: nowrap;
}
.limit select {
    width: auto;
}
</style>
