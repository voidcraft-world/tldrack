<script setup lang="ts">
/** Text that some session wrote, with what stands in backticks drawn as code. Every part is a text node. */
import { computed } from 'vue';

import { code_parts } from './lesson-cards.ts';

const props = defineProps<{ text: string }>();
const parts = computed(() => code_parts(props.text));
</script>

<template>
    <template v-for="(part, i) in parts" :key="i"
        ><code v-if="part.code" class="code">{{ part.text }}</code
        ><template v-else>{{ part.text }}</template></template
    >
</template>

<style scoped>
.code {
    padding: 0.08em 0.3em;
    border-radius: 4px;
    background: color-mix(in srgb, var(--rack-muted) 20%, transparent);
    color: inherit;
    font-family: var(--fui-mono);
    font-size: max(0.88em, 13px);
    font-weight: inherit;
    overflow-wrap: anywhere;
    -webkit-box-decoration-break: clone;
    box-decoration-break: clone;
}
</style>
