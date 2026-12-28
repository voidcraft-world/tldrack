<script setup lang="ts">
import { computed } from 'vue';
import type { PlaybookRunStep } from '@tldrack/schemas/playbooks';
import { artifact_viewer_url } from '../agent-rack/canvas-artifacts.ts';
import { bridge_origin } from '../config/bridge-origin.ts';

const props = defineProps<{ label: string; progress?: Pick<PlaybookRunStep, 'state' | 'delivery'> }>();
const href = computed(() => {
    const file = props.progress?.delivery;
    return file ? artifact_viewer_url(bridge_origin(), file.key, file) : undefined;
});
const status = computed(() => (!props.progress ? 'Planned' : props.progress.state === 'skipped' ? 'Skipped' : 'Missing'));
</script>

<template>
    <a v-if="href" class="artifact nodrag nopan" :href="href" :title="label" target="_blank" rel="noopener noreferrer" @click.stop>
        <span>{{ label }}</span><b>Open ↗</b>
    </a>
    <span v-else class="artifact" :class="{ missing: status === 'Missing' }" :title="label">
        <span>{{ label }}</span><b>{{ status }}</b>
    </span>
</template>

<style scoped>
.artifact {
    display: flex;
    align-items: center;
    gap: 8px;
    box-sizing: border-box;
    min-width: 0;
    padding: 6px 10px;
    background: var(--paper);
    color: var(--muted);
    border: 1px dashed var(--line);
    border-radius: 5px;
    font-size: 14px;
    line-height: 18px;
}
.artifact span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex: 1;
}
b {
    text-transform: uppercase;
    font: 600 12px var(--fui-mono);
    white-space: nowrap;
}
.missing b {
    color: var(--warn);
}
a.artifact {
    pointer-events: all;
    cursor: pointer;
    border: 1px solid var(--accent);
    color: var(--accent);
    background: var(--tint);
    text-decoration: none;
}
a:hover span,
a:focus-visible span {
    text-decoration: underline;
}
</style>
