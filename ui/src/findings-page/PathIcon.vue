<script setup lang="ts">
/** One icon of `config/icons.ts`, beside a word that says the same: it is never the only sign of anything. */
defineProps<{ path: string }>();
</script>

<template>
    <svg class="path-icon" viewBox="0 0 24 24" aria-hidden="true"><path :d="path" fill="currentColor" /></svg>
</template>

<style scoped>
.path-icon {
    flex: none;
    width: 17px;
    height: 17px;
}
</style>
