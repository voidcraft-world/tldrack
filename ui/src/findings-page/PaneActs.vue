<script setup lang="ts">
/** What is pressed about the open problem beside its fix job (`ProblemPane.vue`): the decisions, and the review that found it. */
import type { FindingDecision } from '@tldrack/schemas/findings.ts';

import { mdiMagnifyScan } from '../config/icons.ts';
import DecisionButtons from './DecisionButtons.vue';
import PathIcon from './PathIcon.vue';
import type { ReviewOf } from './problems-view.ts';
import type { DecisionButton } from './row-decisions.ts';

defineProps<{
    buttons: readonly DecisionButton[];
    /** Null: no review found it, or the page draws none. */
    review: ReviewOf | null;
    line: string;
    disabled: boolean;
}>();
const emit = defineEmits<{ decide: [decision: FindingDecision]; show_review: [review: ReviewOf] }>();
</script>

<template>
    <DecisionButtons :buttons="buttons" :line="line" :disabled="disabled" @decide="emit('decide', $event)" />
    <button
        v-if="review"
        type="button"
        class="rack-panel-action"
        data-act="show-review"
        title="Read the review that found it"
        @click="emit('show_review', review)"
    >
        <PathIcon :path="mdiMagnifyScan" />REPORT
    </button>
</template>
