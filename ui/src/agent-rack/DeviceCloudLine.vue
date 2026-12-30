<script setup lang="ts">
/**
 * A rented machine's line in DEVICES, with its START or STOP. While the machine is off the line is its whole row, so it
 * carries the name too (`label`). Every string: owned by `engine/terminal/cloud-readout.ts` — see the note there.
 *
 * TWO PRESSES. The first arms the button and says what the second does; it never runs anything. The arm is keyed by
 * those words, so one that no longer says what was read (the cost moved, START became STOP, it is blocked) is dropped
 * and the next press arms again.
 */
import { computed, watch } from 'vue';
import type { CloudVerb } from '@tldrack/schemas/cloud-host.ts';
import { useArmedAction } from '../composables/useArmedAction.ts';
import type { CloudLine } from '../engine/terminal/cloud-readout.ts';

/** Time to read the cost before the arm drops. */
const CLOUD_ARM_MS = 6000;

const props = defineProps<{ cloud: CloudLine; label: string | null; disabled?: boolean }>();
const emit = defineEmits<{ press: [verb: CloudVerb] }>();

const arm = useArmedAction(CLOUD_ARM_MS);
const { armed } = arm;
const pressable = computed(() => (props.disabled || props.cloud.button?.blocked !== null ? null : props.cloud.button));
watch(
    () => pressable.value?.armed,
    (key) => arm.retain(key ? [key] : []),
    { flush: 'sync' }
);
const is_armed = computed(() => armed.value !== null && armed.value === pressable.value?.armed);

function press(): void {
    const button = pressable.value;
    if (button) arm.press(button.armed, () => emit('press', button.verb));
}
</script>

<template>
    <div :class="['cloud-line', { 'cloud-line--off': cloud.state === 'off' }]">
        <span v-if="label" class="cloud-line__label">{{ label }}</span>
        <span :class="['cloud-line__text', { 'cloud-line__text--warn': cloud.warn }]" :title="cloud.title">{{ cloud.text }}</span>
        <button
            v-if="cloud.button"
            type="button"
            :class="['cloud-line__btn', { 'cloud-line__btn--armed': is_armed }]"
            :disabled="!pressable"
            :title="cloud.button.blocked ?? cloud.button.title"
            @click="press"
        >
            {{ is_armed ? cloud.button.armed : cloud.button.label }}
        </button>
    </div>
    <p v-if="cloud.note" :class="['cloud-line__note', { 'cloud-line__note--warn': cloud.note.warn }]" :title="cloud.note.text">
        {{ cloud.note.text }}
    </p>
</template>

<style scoped>
/* On the device grid's whole width (`DeviceEntry.vue`), indented to where a device's name begins. */
.cloud-line,
.cloud-line__note {
    grid-column: 1 / -1;
    min-width: 0;
    padding-left: calc(1em + 6px);
}
.cloud-line {
    display: flex;
    align-items: center;
    gap: 8px;
    min-height: 24px;
    font-size: 11.5px;
}
.cloud-line__label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 12.5px;
    letter-spacing: 0.04em;
}
/* It wraps rather than ends in an ellipsis: its tail is the money. The text gives way and the button never moves, so the
   second press lands where the first did however long the armed words are. */
.cloud-line__text {
    flex: 1 1 0;
    min-width: 0;
    opacity: 0.85;
}
.cloud-line--off .cloud-line__label,
.cloud-line--off .cloud-line__text:not(.cloud-line__text--warn) {
    opacity: 0.6;
}
.cloud-line__text--warn,
.cloud-line__note--warn {
    color: var(--fui-warn, #f8c146);
    opacity: 1;
}
.cloud-line__btn {
    flex: 0 0 auto;
    min-height: 22px;
    padding: 0 8px;
    border: 1px solid currentColor;
    border-radius: 3px;
    background: transparent;
    color: var(--color-accent-green, #93ffd4);
    font: inherit;
    letter-spacing: 0.06em;
    cursor: pointer;
}
.cloud-line__btn:hover:not(:disabled) {
    background: rgba(147, 255, 212, 0.12);
}
.cloud-line__btn:disabled {
    color: inherit;
    opacity: 0.4;
    cursor: not-allowed;
}
/* The amber of every armed button (`AgentRackComponent.vue` `.row__btn--armed`). */
.cloud-line__btn--armed,
.cloud-line__btn--armed:hover:not(:disabled) {
    color: #f8c146;
    background: rgba(248, 193, 70, 0.14);
}
.cloud-line__note {
    margin: 0 0 2px;
    font-size: 11px;
    opacity: 0.7;
    overflow-wrap: anywhere;
}
@media (pointer: coarse) {
    .cloud-line__btn {
        min-height: 44px;
    }
}
</style>
