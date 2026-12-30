<script setup lang="ts">
/**
 * The rack header's Kev button, right beside Settings: on or off at a glance, and beside it how many turns wait where Kev and
 * Laya differ. The words: owned by `kev-view.ts`; when the bridge is asked, and when there is no button at all: owned by
 * `kev-client.ts` — see the notes there. A press is the rack's `'kev'` action; the count opens Laya Review.
 */
import { computed } from 'vue';

import { open_laya_review } from '../laya-review/open.ts';
import type { KevView } from './kev-client.ts';
import { kev_button } from './kev-view.ts';

const props = defineProps<{ kev: KevView; disabled?: boolean }>();
const emit = defineEmits<{ press: [value: 'on' | 'off'] }>();

const button = computed(() => kev_button(props.kev));
</script>

<template>
    <span v-if="button" class="kev" role="group" aria-label="Kev beside Laya">
        <button
            type="button"
            :class="['fui-btn', 'kev__switch', `kev__switch--${button.tone}`]"
            :aria-pressed="button.on"
            :aria-busy="kev.pressing !== null"
            :disabled="disabled || kev.pressing !== null"
            :title="button.title"
            @click="emit('press', button.on ? 'off' : 'on')"
        >
            <i class="kev__lamp" aria-hidden="true"></i>Kev {{ button.word }}
        </button>
        <button
            v-if="button.count"
            type="button"
            class="fui-btn kev__count"
            :aria-label="button.count.title"
            :title="button.count.title"
            @click="open_laya_review(undefined, 'kev')"
        >
            ≠{{ button.count.text }}
        </button>
    </span>
</template>

<style scoped>
.kev {
    display: inline-flex;
    flex: 0 0 auto;
}
/* Set like the Settings button beside it (`AgentRackComponent.vue` `.rack__settings-button`), and tighter, so that the longest
   word and `99+` leave the header one line at 390 px. `[role]` and `.fui-btn` outrank that file's `.rack .fui-btn:not(.row__btn)`,
   whose chunk may load before or after this one. */
.kev[role] .kev__switch.fui-btn,
.kev[role] .kev__count.fui-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    min-height: 32px;
    padding-inline: 6px;
    border-radius: 7px;
    color: var(--rack-text);
    font: 600 12px/1.25 system-ui;
    text-transform: none;
    letter-spacing: normal;
    white-space: nowrap;
}
.kev[role] .kev__switch.fui-btn:not(:last-child) {
    border-top-right-radius: 0;
    border-bottom-right-radius: 0;
}
.kev[role] .kev__count.fui-btn {
    margin-left: -1px;
    padding-inline: 4px;
    border-top-left-radius: 0;
    border-bottom-left-radius: 0;
    font-variant-numeric: tabular-nums;
}
.kev[role] .kev__switch--off.fui-btn {
    color: var(--rack-muted);
}
/* A press on its way is news, not a dead button: it keeps its full colour. */
.kev[role] .kev__switch.fui-btn[aria-busy='true'] {
    opacity: 1;
    cursor: progress;
}
.kev__lamp {
    width: 8px;
    height: 8px;
    border: 1.5px solid currentColor;
    border-radius: 50%;
}
.kev__switch--on .kev__lamp {
    border-color: var(--color-accent-green, #93ffd4);
    background: var(--color-accent-green, #93ffd4);
}
.kev__switch--held .kev__lamp {
    border-color: var(--fui-warn, #f8c146);
    background: var(--fui-warn, #f8c146);
}
.kev__switch--bad .kev__lamp {
    border-color: var(--fui-bad, #ff8a8a);
    background: var(--fui-bad, #ff8a8a);
}
.kev button:focus-visible {
    outline: 1px solid var(--color-accent-green, #93ffd4);
    outline-offset: 1px;
}
@media (pointer: coarse) {
    .kev[role] .kev__switch.fui-btn,
    .kev[role] .kev__count.fui-btn {
        min-height: 44px;
    }
}
</style>
