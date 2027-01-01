<template>
    <label class="st-switch" :class="{ 'st-switch--held': held }">
        <input
            type="checkbox"
            role="switch"
            :checked="on"
            :disabled="disabled"
            :aria-label="label"
            :aria-describedby="describedby"
            @change="on_change"
        />
        <span class="st-switch__track" :class="{ 'st-switch__track--icon': knobs }" aria-hidden="true">
            <svg v-if="knobs" class="st-switch__knob" viewBox="0 0 24 24"><path :d="on ? knobs[0] : knobs[1]" /></svg>
        </span>
        <span class="st-switch__word" :class="{ 'st-switch__word--own': words }" aria-hidden="true">{{ word }}</span>
    </label>
</template>

<script setup lang="ts">
/**
 * One on/off switch: a real checkbox with the switch role, drawn as a track.
 *
 * CONTROLLED. The box shows `on` and nothing else. A press asks (`set`) and the box is put back
 * to `on` at once, so it moves only when the owner's state does: a write the bridge refused
 * leaves the switch where the truth is, with no second code path to undo an optimistic flip.
 */
import { computed } from 'vue';

const props = defineProps<{
    on: boolean;
    /** The switch's accessible name: what it turns on. */
    label: string;
    disabled?: boolean;
    /** The id of the text that explains it. */
    describedby?: string;
    /** What it reads when it is on, and when it is off, for one that is more than on or off. */
    words?: readonly [on: string, off: string];
    /** The icon on its knob when it is on, and when it is off (`config/icons.ts`). */
    knobs?: readonly [on: string, off: string];
    /** It is on and something keeps it from its work: it is drawn in amber, and `words` say so. */
    held?: boolean;
}>();
const emit = defineEmits<{ set: [on: boolean] }>();

const word = computed(() => (props.words ?? ['ON', 'OFF'])[props.on ? 0 : 1]);

function on_change(event: Event): void {
    const box = event.target as HTMLInputElement;
    const wanted = box.checked;
    box.checked = props.on;
    emit('set', wanted);
}
</script>

<style scoped>
/* A real checkbox laid over its track. The page gives the colours, as `--lr-*`. */
.st-switch {
    position: relative;
    display: inline-flex;
    align-items: center;
    gap: 8px;
    min-height: 34px;
    cursor: pointer;
}
.st-switch--held {
    --fui-accent: var(--lr-amber);
    --lr-on-fill: color-mix(in srgb, var(--lr-amber) 16%, transparent);
    --lr-ink-2: var(--lr-amber);
}
.st-switch input {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    margin: 0;
    opacity: 0;
    cursor: pointer;
}
.st-switch input:disabled {
    cursor: not-allowed;
}
.st-switch__track {
    position: relative;
    flex: none;
    width: 42px;
    height: 24px;
    border: 1px solid var(--lr-rule);
    border-radius: 12px;
    background: var(--lr-well);
}
.st-switch__track::after {
    content: '';
    position: absolute;
    top: 3px;
    left: 3px;
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: var(--lr-ink-3);
}
.st-switch input:checked + .st-switch__track {
    border-color: var(--fui-accent);
    background: var(--lr-on-fill);
}
.st-switch input:checked + .st-switch__track::after {
    left: 21px;
    background: var(--fui-accent);
}
/* A knob with an icon is the knob itself, and a little larger so that the icon can be read. */
.st-switch__track--icon::after {
    content: none;
}
.st-switch__knob {
    position: absolute;
    top: 2px;
    left: 2px;
    box-sizing: border-box;
    width: 18px;
    height: 18px;
    padding: 3px;
    border-radius: 50%;
    background: var(--lr-ink-3);
    fill: var(--lr-well);
}
.st-switch input:checked + .st-switch__track > .st-switch__knob {
    left: 20px;
    background: var(--fui-accent);
}
.st-switch input:focus-visible + .st-switch__track {
    outline: 2px solid var(--fui-accent);
    outline-offset: 2px;
}
.st-switch input:disabled ~ * {
    opacity: 0.45;
}
.st-switch__word {
    min-width: 2.2em;
    color: var(--lr-ink-2);
    font-family: var(--fui-mono);
    font-size: 0.78rem;
    font-weight: 600;
}
</style>
