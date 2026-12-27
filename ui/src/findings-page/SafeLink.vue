<script setup lang="ts">
/** Text that some session wrote as a link: an address to open when it is a plain https one (`link_href`), else the text. */
import { link_href } from '../agent-rack/findings-view.ts';

defineProps<{
    text: string;
    /** What is drawn for it, when that is shorter. */
    label?: string;
}>();
</script>

<template>
    <a v-if="link_href(text)" :href="link_href(text) ?? undefined" target="_blank" rel="noopener noreferrer">{{ label ?? text }}</a>
    <span v-else>{{ label ?? text }}</span>
</template>

<style scoped>
a {
    color: var(--color-accent-green, #93ffd4);
    overflow-wrap: anywhere;
}
</style>
