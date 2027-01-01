<template>
    <div class="auto-held">
        <p>{{ held.about }}</p>
        <CopyCommand v-for="command in held.commands" :key="command" :command="command" />
    </div>
</template>

<script setup lang="ts">
/**
 * What keeps the automatic reviews from starting, as a whole sentence, and each command that gets past it with its COPY: the page
 * can run none of them. The short form stands beside the switch. Owned by `auto-reviews-words.ts` `HELD_WORDS`.
 */
import CopyCommand from './CopyCommand.vue';
import type { Held } from './auto-reviews-words.ts';

defineProps<{ held: Held }>();
</script>

<style scoped>
.auto-held {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 12px;
    min-width: 0;
}
.auto-held p {
    margin: 0;
    max-width: 76ch;
    color: var(--lr-ink);
    font-size: 14px;
    line-height: 1.5;
    overflow-wrap: anywhere;
}
</style>
