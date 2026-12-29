<script setup lang="ts">
/**
 * What kinds of work use this machine's CPU: a stacked bar as wide as all its cores, the three largest causes,
 * and under a pressed one the sessions it belongs to. Folded, one line, and only while one cause has taken over.
 * Every string and share: owned by `device-readout.ts` `DeviceCauses` — see the note there.
 */
import { computed, ref } from 'vue';
import type { CauseKey, DeviceCauses } from '../engine/terminal/device-readout.ts';

const props = defineProps<{ causes: DeviceCauses; open: boolean }>();

/** The pressed cause, by name: it stays open while its place among the three changes, and closes when it leaves them. */
const pressed = ref<CauseKey | null>(null);
const shown = computed(() => props.causes.top.find((cause) => cause.key === pressed.value) ?? null);
function press(key: CauseKey): void {
    pressed.value = pressed.value === key ? null : key;
}
</script>

<template>
    <div v-if="open" class="causes" :title="causes.title">
        <div class="causes__bar" role="img" :aria-label="causes.title">
            <i v-for="part in causes.segments" :key="part.key" :class="`cause--${part.key}`" :style="{ width: `${part.pct}%` }" />
        </div>
        <div class="causes__top">
            <button
                v-for="cause in causes.top"
                :key="cause.key"
                type="button"
                class="causes__cause"
                :aria-expanded="shown?.key === cause.key"
                :aria-label="`${shown?.key === cause.key ? 'Hide' : 'Show'} the sessions of ${cause.title}`"
                @click="press(cause.key)"
            >
                <i :class="['causes__dot', `cause--${cause.key}`]" aria-hidden="true" />{{ cause.label }} {{ cause.text }}
            </button>
            <span v-if="!causes.top.length">idle</span>
        </div>
        <ul v-if="shown" class="causes__sessions" :aria-label="shown.title">
            <li v-for="session in shown.sessions" :key="session.key">
                <span class="causes__session">{{ session.label }}</span>
                <span>{{ session.text }}</span>
            </li>
        </ul>
    </div>
    <p v-else-if="causes.folded" class="causes causes--folded" :title="causes.title">
        <i :class="['causes__dot', `cause--${causes.folded.key}`]" aria-hidden="true" />{{ causes.folded.label }} {{ causes.folded.text }}
    </p>
</template>

<style scoped>
/* On the device's grid, the row's whole width, as the memory ranking under it is. */
.causes {
    grid-column: 1 / -1;
    margin: 2px 0 0;
    padding: 0 0 0 13px;
    font-size: 11.5px;
}
.causes__bar {
    display: flex;
    gap: 1px;
    height: 4px;
    overflow: hidden;
    border-radius: 2px;
    background: var(--rack-raised);
}
.causes__bar > i {
    flex: 0 1 auto;
    min-width: 1px;
}
.causes__top {
    display: flex;
    flex-wrap: wrap;
    column-gap: 10px;
    opacity: 0.8;
}
.causes__cause {
    min-height: 24px;
    padding: 0;
    border: 0;
    background: transparent;
    color: inherit;
    font: inherit;
    white-space: nowrap;
    cursor: pointer;
}
.causes__cause:hover,
.causes__cause:focus-visible,
.causes__cause[aria-expanded='true'] {
    text-decoration: underline;
    text-underline-offset: 3px;
}
.causes__dot {
    display: inline-block;
    width: 6px;
    height: 6px;
    margin-right: 5px;
    border-radius: 1px;
    vertical-align: 1px;
}
.causes__sessions {
    list-style: none;
    margin: 0 0 3px;
    padding: 0 0 0 11px;
    opacity: 0.8;
}
.causes__sessions li {
    display: flex;
    justify-content: space-between;
    gap: 8px;
}
.causes__session {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
/* Identity, not alarm: no red. Neighbours in the bar's order stay apart for a colour-blind reader on the rack's
   surface, and the names under the bar say the same. `other` is what has no name, so it has no hue. */
.cause--tests {
    background: #338ced;
}
.cause--browsers {
    background: #e76624;
}
.cause--builds {
    background: #00a888;
}
.cause--files {
    background: #d28e05;
}
.cause--agents {
    background: #e24d8b;
}
.cause--tldrack {
    background: #0aac23;
}
.cause--apps {
    background: #9887ef;
}
.cause--other {
    background: #8b939c;
}
@media (pointer: coarse) {
    .causes__cause {
        min-height: 44px;
    }
}
</style>
