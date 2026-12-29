<script setup lang="ts">
/**
 * The DEVICES section's head: one icon per device, a closed section's alarm, and the arrow. A press opens or closes
 * the section, and closing it is what stops the sampling (`devices-client.ts`), so an icon is no button of its own.
 *
 * The word DEVICES is drawn only while there is no icon to draw. The tooltip and the label always carry it, with
 * each device's name, kind and state. The button's own look (`.rack__devices-head`) is shared with MISSIONS: owned
 * by `AgentRackComponent.vue` — see the note there.
 */
import { computed } from 'vue';
import type { DeviceFlag, DeviceIcon } from '../engine/terminal/device-readout.ts';
import DeviceGlyph from './DeviceGlyph.vue';

const props = defineProps<{
    icons: readonly DeviceIcon[];
    /** Owned by `rack-view.ts` `RackPayload.devices_flag` — see the note there. */
    flag: DeviceFlag | null;
    open: boolean;
    disabled: boolean;
}>();
const emit = defineEmits<{ toggle: [] }>();

const heading = computed(() => `DEVICES${props.icons.length ? ` · ${props.icons.length}` : ''}`);
const press = computed(() => (props.open ? 'Hide CPU and memory per machine (stops sampling them)' : 'Show CPU and memory per machine'));
const words = computed(() => [heading.value, ...props.icons.map((icon) => icon.title), press.value]);
</script>

<template>
    <button
        type="button"
        class="rack__devices-head"
        :aria-expanded="open"
        :aria-label="words.join('. ')"
        :disabled="disabled"
        :title="words.join('\n')"
        @click="emit('toggle')"
    >
        <span v-if="icons.length" class="devices-head__icons">
            <DeviceGlyph v-for="icon in icons" :key="icon.key" :icon="icon" />
        </span>
        <span v-else>{{ heading }}</span>
        <span v-if="flag" :class="['devices-head__flag', { 'devices-head__flag--bad': flag.bad }]" :title="flag.title">{{
            flag.text
        }}</span>
        <span aria-hidden="true">{{ open ? '▾' : '▸' }}</span>
    </button>
</template>

<style scoped>
/* A closed section's alarm sits against the arrow and is the one part of the head that gives way: the icons and
   the arrow keep their width, and a narrow rack clips the flag's tail (the device's name, never the number). */
.rack__devices-head > span {
    flex: 0 0 auto;
}
/* Many devices wrap onto a second line before they push the flag out. */
.rack__devices-head > .devices-head__icons {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 7px;
    max-width: 60%;
    padding: 1px 0;
}
.rack__devices-head > .devices-head__flag {
    flex: 0 1 auto;
    min-width: 0;
    margin-left: auto;
    margin-right: 10px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--fui-warn, #f8c146);
}
.rack__devices-head > .devices-head__flag--bad {
    color: var(--fui-bad, #ff7b72);
}
</style>
