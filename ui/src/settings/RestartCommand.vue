<template>
    <CopyCommand :command="RESTART_COMMAND" :title="`${why} ${RESTART_KEEPS}`" />
</template>

<script setup lang="ts">
/**
 * The restart line with its COPY, wherever a card needs the bridge started again and cannot ask the
 * bridge to do it: a bridge that predates the card's route, or one that cannot restart itself. A
 * restart is the operator's call (`features-client.ts` `RESTART_COMMAND` owns where the one button
 * for it is, and why every other card shows this line). `why` is the card's own reason; what a
 * restart keeps is added to it.
 */
import CopyCommand from './CopyCommand.vue';
import { RESTART_COMMAND } from './features-client.ts';
import { RESTART_KEEPS } from './restart-words.ts';

defineProps<{
    /** One sentence, with its full stop: why this card asks for the restart. */
    why: string;
}>();
</script>
