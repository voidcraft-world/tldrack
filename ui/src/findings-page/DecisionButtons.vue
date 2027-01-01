<script setup lang="ts">
/** The decisions about one problem as buttons, in its row and where it is open. Which ones, and why some take two presses: `row-decisions.ts`. */
import type { FindingDecision } from '@tldrack/schemas/findings.ts';

import { useArmedAction } from '../composables/useArmedAction.ts';
import { mdiCancel, mdiCheck, mdiClockOutline, mdiUndo } from '../config/icons.ts';
import { ARM_MS } from './fix-rows.ts';
import PathIcon from './PathIcon.vue';
import type { DecisionButton } from './row-decisions.ts';

defineProps<{
    buttons: readonly DecisionButton[];
    /** The problem in a few words, for who hears the buttons and does not see the row. */
    line: string;
    disabled: boolean;
}>();
const emit = defineEmits<{ decide: [decision: FindingDecision] }>();

const ICONS: Readonly<Record<FindingDecision, string>> = { resolve: mdiCheck, defer: mdiClockOutline, dismiss: mdiCancel, reopen: mdiUndo };
const { armed, press } = useArmedAction(ARM_MS);
function pressed({ decision, twice }: DecisionButton): void {
    if (twice) press(decision, () => emit('decide', decision));
    else emit('decide', decision);
}
const text_of = ({ decision, text }: DecisionButton): string => (armed.value === decision ? `${text}? PRESS AGAIN` : text);
</script>

<template>
    <button
        v-for="one in buttons"
        :key="one.decision"
        type="button"
        class="rack-panel-action"
        :class="`act--${one.look}`"
        :data-act="one.decision"
        :title="one.title"
        :aria-label="`${text_of(one)}: ${line}`"
        :disabled="disabled"
        @click="pressed(one)"
    >
        <PathIcon :path="ICONS[one.decision]" />{{ text_of(one) }}
    </button>
</template>
