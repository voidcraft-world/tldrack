<template>
    <div class="lr-actions" :class="{ 'lr-actions--four': choices.length > 3 }" role="group" :aria-label="label">
        <button
            v-for="c in choices"
            :key="c.id"
            type="button"
            class="board-btn lr-act"
            :disabled="disabled"
            :title="c.title"
            @click="emit('choose', c)"
        >
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <span
                >{{ c.label }}<kbd class="fui-key">{{ c.key }}</kbd></span
            >
            <span v-if="explain" class="lr-act__cap">{{ c.caption }}</span>
        </button>
    </div>
</template>

<script setup lang="ts" generic="T extends Choice">
/** One row of answers with their keys: a retest's, a drawn turn's and a sign-off's. The keys themselves are the
 *  caller's to hear (`review-deck-model.ts` `choice_key`). */
import type { Choice } from './review-deck-model.ts';

defineProps<{ choices: readonly (T & Choice)[]; label: string; disabled: boolean; explain: boolean }>();
const emit = defineEmits<{ choose: [choice: T] }>();
</script>
