<template>
    <li class="sd-cell">
        <button
            type="button"
            class="sd-cell__name"
            :aria-expanded="open"
            :aria-controls="open ? `${id}-detail` : undefined"
            :title="tip"
            @click="emit('toggle')"
        >
            {{ name }}
        </button>
        <span :id="`${id}-text`" class="st-sr">{{ tip }}</span>
        <span class="sd-cell__ctl"><slot name="readout" /><slot /></span>
        <span v-if="$slots.under" class="sd-cell__under"><slot name="under" /></span>
    </li>
    <li v-if="open" :id="`${id}-detail`" class="sd-detail">
        <p v-for="line in lines" :key="line.label">
            <strong v-if="line.label">{{ line.label }}</strong><BridgeSentence :text="line.text" />
        </p>
    </li>
</template>

<script setup lang="ts">
/**
 * One setting as one dense row of a card's `sd-cells` list: its name, a short readout, its control.
 *
 * THE SENTENCES ARE ONE HOVER OR ONE PRESS AWAY, NEVER GONE. `lines` is everything the page used to
 * print under the name. It is the name's title (a pointer), the text a screen reader is given for
 * the control (`<id>-text`: pass it to the control as `describedby`), and the detail a press on
 * the name opens under the row (a finger has no hover). The owner holds which row is open, so one
 * card shows one detail at a time.
 *
 *   #readout  the cost or state as a chip, left of the control
 *   default   the control: a `SettingSwitch`, a `SettingChoice`
 *   #under    a line under the row: a command still to run, or why the last press did not take
 */
import './settings-dense.css';

import { computed } from 'vue';

import BridgeSentence from './BridgeSentence.vue';
import { lines_tip, type DetailLine } from './feature-rows.ts';

const props = defineProps<{
    /** Unique on the page: the detail is `<id>-detail`, the control's description `<id>-text`. */
    id: string;
    name: string;
    lines: readonly DetailLine[];
    open: boolean;
}>();
const emit = defineEmits<{ toggle: [] }>();

const tip = computed(() => lines_tip(props.lines));
</script>
