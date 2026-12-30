<script setup lang="ts">
/**
 * One device as an icon: its shape is what it is, its hue how it is. What decides either: owned by
 * `engine/terminal/device-readout.ts` — see ONE ICON PER DEVICE there.
 *
 * The hue is never the only sign: a machine that is up has a lit screen, one still connecting an empty one, one
 * that is down is struck through, one that needs a look wears a dot, and a rented one that is off is a faint outline.
 * Static, no idle motion. The words are the tooltip's here and the head's label's (`DevicesHead.vue`), so the drawing itself is hidden from a screen reader.
 */
import type { DeviceIcon } from '../engine/terminal/device-readout.ts';

defineProps<{ icon: DeviceIcon }>();
</script>

<template>
    <span :class="['device-glyph', `device-glyph--${icon.kind}`, `device-glyph--${icon.state}`]" :title="icon.title" aria-hidden="true">
        <svg viewBox="0 0 18 14">
            <template v-if="icon.kind === 'laptop'">
                <rect class="device-glyph__body" x="4" y="2" width="10" height="7.5" rx="1" />
                <path d="M1.5 12 H16.5" />
            </template>
            <template v-else-if="icon.kind === 'desktop'">
                <rect class="device-glyph__body" x="2.5" y="1.5" width="13" height="8" rx="1" />
                <path d="M9 9.5 V12.3 M5.8 12.3 H12.2" />
            </template>
            <path
                v-else-if="icon.kind === 'cloud'"
                class="device-glyph__body"
                d="M5 12 H13 A2.8 2.8 0 0 0 13.4 6.4 A4.4 4.4 0 0 0 5 5.7 A3.2 3.2 0 0 0 5 12 Z"
            />
            <rect v-else class="device-glyph__body" x="4" y="2.5" width="10" height="9" rx="2" stroke-dasharray="2 1.6" />
            <path v-if="icon.state === 'down'" class="device-glyph__slash" d="M3 13 L15 1" />
            <circle v-if="icon.state === 'attention'" class="device-glyph__dot" cx="15.4" cy="2.4" r="2.2" />
        </svg>
    </span>
</template>

<style scoped>
.device-glyph {
    flex: 0 0 auto;
    display: inline-flex;
    color: var(--color-accent-green, #93ffd4);
}
.device-glyph svg {
    width: 18px;
    height: 14px;
    overflow: visible;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.3;
    stroke-linecap: round;
    stroke-linejoin: round;
}
.device-glyph--up .device-glyph__body,
.device-glyph--attention .device-glyph__body {
    fill: currentColor;
    fill-opacity: 0.35;
}
.device-glyph--connecting {
    color: var(--rack-muted);
}
.device-glyph--off {
    color: var(--rack-muted);
    opacity: 0.45;
}
.device-glyph--attention {
    color: var(--fui-warn, #f8c146);
}
.device-glyph--down {
    color: var(--fui-bad, #ff7b72);
}
.device-glyph__dot {
    fill: currentColor;
    stroke: none;
}
</style>
