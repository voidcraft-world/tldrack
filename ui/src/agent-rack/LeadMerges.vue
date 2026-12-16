<script setup lang="ts">
import { computed, ref } from 'vue';
import CanvasResizableSection from './CanvasResizableSection.vue';
import type { LeadRun } from './lead-client.ts';
import { recent_merges } from './recent-merges.ts';
import { pr_label } from './plan-client.ts';

const props = defineProps<{ run: LeadRun }>();
const emit = defineEmits<{ (event: 'dragging', active: boolean): void }>();
const merges = computed(() => recent_merges(props.run));
const storage_key = 'tldrack:canvas-merges-open';
const open = ref(true);
try {
    open.value = localStorage.getItem(storage_key) !== '0';
} catch {
    /* session only */
}
function toggle(): void {
    open.value = !open.value;
    try {
        localStorage.setItem(storage_key, open.value ? '1' : '0');
    } catch {
        /* session only */
    }
}
</script>

<template>
    <section class="merges" aria-label="Recent merges">
        <button type="button" :aria-expanded="open && !!merges.length" :disabled="!merges.length" @click="toggle">
            <span aria-hidden="true">{{ open && merges.length ? '▾' : '▸' }}</span>
            <strong>Recent merges</strong> {{ merges.length }} merged
        </button>
        <CanvasResizableSection
            v-if="open && merges.length"
            section="merges"
            label="Merged pull requests"
            :default_height="`clamp(80px, 25vh, ${Math.min(merges.length, 5) * 44 + 36}px)`"
            @dragging="emit('dragging', $event)"
        >
            <ul>
                <li v-for="merge in merges" :key="merge.url">
                    <a
                        :href="merge.url"
                        target="_blank"
                        rel="noopener noreferrer"
                        :title="merge.at === null ? merge.title : `${merge.title} · Verified ${new Date(merge.at * 1000).toLocaleString()}`"
                    >
                        <b>✓ {{ pr_label(merge.url) }}</b>
                        {{ merge.title }}
                    </a>
                </li>
            </ul>
        </CanvasResizableSection>
    </section>
</template>

<style scoped>
.merges {
    background: var(--rack-raised);
    border-left: 2px solid var(--color-accent-green);
}
button,
a {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 7px 8px;
    font-size: 14px;
    color: var(--rack-text);
    outline-offset: -2px;
}
button {
    width: 100%;
    background: none;
    border: 0;
    cursor: pointer;
    color: var(--rack-muted);
}
button:hover,
a:hover,
a:focus-visible {
    background: var(--rack-surface);
}
strong {
    color: var(--rack-text);
}
ul {
    margin: 0;
    padding: 0;
    list-style: none;
    height: 100%;
    overflow: auto;
}
a {
    border-top: 1px solid #ffffff14;
    text-decoration: none;
    overflow-wrap: anywhere;
}
b {
    flex: none;
    color: var(--color-accent-green);
    font-family: monospace;
}
</style>
