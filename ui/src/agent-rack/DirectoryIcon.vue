<script setup lang="ts">
import { ref } from 'vue';

defineProps<{ src?: string; label: string; size: number }>();
const failed = ref('');
</script>

<template>
    <img
        v-if="src && src !== failed"
        :key="src"
        :src="src"
        :alt="label"
        :width="size"
        :height="size"
        draggable="false"
        @error="failed = src"
    />
    <slot v-else />
</template>

<style scoped>
img {
    flex: none;
    border-radius: 18%;
    object-fit: contain;
}
</style>
