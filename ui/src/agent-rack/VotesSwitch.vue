<script setup lang="ts">
/**
 * The rack header's Votes button, right beside Settings, and the panel it opens: a real switch for each extra voter, Kev and
 * Opus, with what it does in plain sight. The words: owned by `votes-view.ts`; when the bridge is asked, and when there is no
 * button at all: owned by `votes-client.ts` — see the notes there.
 *
 * THE BUTTON NEVER FLIPS A SWITCH: it opens and closes the panel, and opening asks the bridge once for today's figures. A press
 * on a switch is the rack's `'votes'` action; a switch that is moving stays focusable, and its owner drops a second press. The ≠ count opens the list in Laya Review.
 *
 * Two roots on purpose: the panel is a sibling of the header's buttons, so it takes a line of its own under them, and Tab goes
 * from the button into it.
 */
import { computed, ref } from 'vue';

import { open_laya_review } from '../laya-review/open.ts';
import SettingSwitch from '../settings/SettingSwitch.vue';
import { VOTES_READ, votes_press, type VotesView } from './votes-client.ts';
import { VOTES_INTRO, VOTES_STALE, voter_rows, votes_button } from './votes-view.ts';

const props = defineProps<{ votes: VotesView; disabled?: boolean }>();
const emit = defineEmits<{ press: [value: string] }>();

const button = computed(() => votes_button(props.votes));
const rows = computed(() => voter_rows(props.votes));
const is_open = ref(false);
const button_el = ref<HTMLButtonElement | null>(null);

function toggle(): void {
    is_open.value = !is_open.value;
    if (is_open.value) emit('press', VOTES_READ);
}
function close(): void {
    is_open.value = false;
    button_el.value?.focus();
}
</script>

<template>
    <span v-if="button" class="votes" role="group" aria-label="Votes beside Laya" @keydown.esc="is_open = false">
        <button
            ref="button_el"
            type="button"
            :class="['fui-btn', 'votes__button', `votes__button--${button.tone}`]"
            :aria-expanded="is_open"
            aria-controls="rack-votes"
            :title="button.title"
            @click="toggle"
        >
            <i class="votes__lamp" aria-hidden="true"></i>{{ button.label }}
        </button>
        <button
            v-if="button.count"
            type="button"
            class="fui-btn votes__count"
            :aria-label="button.count.title"
            :title="button.count.title"
            @click="open_laya_review(undefined, 'votes')"
        >
            ≠{{ button.count.text }}
        </button>
    </span>
    <section v-if="button" v-show="is_open" id="rack-votes" class="votes__panel" aria-label="Votes" @keydown.esc.prevent="close">
        <p>{{ VOTES_INTRO }}</p>
        <p v-if="votes.stale" class="votes__held" role="status">{{ VOTES_STALE }}</p>
        <div v-for="row in rows" :key="row.voter" class="votes__row" role="group" :aria-label="row.name" :aria-busy="row.moving">
            <strong>{{ row.name }}</strong>
            <SettingSwitch
                :on="row.on"
                :label="row.name"
                :data-setting="`laya.votes.${row.voter}`"
                :describedby="`rack-votes-${row.voter}`"
                :disabled="disabled"
                @set="(on) => emit('press', votes_press(row.voter, on))"
            />
            <p :id="`rack-votes-${row.voter}`">{{ row.what }}</p>
            <p :class="`votes__${row.tone}`" aria-live="polite">{{ row.state }}</p>
            <p v-if="row.figures.length" class="votes__figures">
                <span v-for="figure in row.figures" :key="figure">{{ figure }}</span>
            </p>
            <p v-if="row.counts" class="votes__quiet">{{ row.counts }}</p>
        </div>
    </section>
</template>

<style scoped>
.votes {
    display: inline-flex;
    flex: 0 0 auto;
}
/* Set like the Settings button beside it (`AgentRackComponent.vue` `.rack__settings-button`), and tighter, so that the longest
   label and `99+` leave the header one line at 390 px. `[role]` and `.fui-btn` outrank that file's `.rack .fui-btn:not(.row__btn)`,
   whose chunk may load before or after this one. */
.votes[role] .votes__button.fui-btn,
.votes[role] .votes__count.fui-btn {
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
.votes[role] .votes__button.fui-btn:not(:last-child) {
    border-top-right-radius: 0;
    border-bottom-right-radius: 0;
}
.votes[role] .votes__count.fui-btn {
    margin-left: -1px;
    padding-inline: 4px;
    border-top-left-radius: 0;
    border-bottom-left-radius: 0;
    font-variant-numeric: tabular-nums;
}
.votes[role] .votes__button--off.fui-btn {
    color: var(--rack-muted);
}
.votes[role] .votes__button.fui-btn[aria-expanded='true'] {
    border-color: var(--rack-text);
    background: var(--rack-raised);
    color: var(--rack-text);
}
/* A ring is off, a disc is on, a square has stopped: the shape says it too. */
.votes__lamp {
    width: 8px;
    height: 8px;
    border: 1.5px solid currentColor;
    border-radius: 50%;
}
.votes__button--on .votes__lamp {
    border-color: var(--color-accent-green, #93ffd4);
    background: var(--color-accent-green, #93ffd4);
}
.votes__button--bad .votes__lamp {
    border-color: var(--fui-bad, #ff8a8a);
    border-radius: 1px;
    background: var(--fui-bad, #ff8a8a);
}
.votes button:focus-visible {
    outline: 1px solid var(--color-accent-green, #93ffd4);
    outline-offset: 1px;
}

/* A line of its own at the end of the wrapping header, dressed as Quick view (`.rack__settings`) is. */
.votes__panel {
    --lr-rule: var(--rack-muted);
    --lr-well: var(--rack-surface);
    --lr-ink-2: var(--rack-text);
    --lr-ink-3: var(--rack-muted);
    --lr-on-fill: color-mix(in srgb, var(--color-accent-green, #93ffd4) 22%, transparent);
    --fui-accent: var(--color-accent-green, #93ffd4);

    display: grid;
    flex: 1 0 100%;
    order: 1;
    gap: 12px;
    box-sizing: border-box;
    min-width: 0;
    padding: 14px;
    border-radius: 10px;
    background: var(--rack-base);
    color: var(--rack-text);
    font-size: 14px;
    line-height: 1.4;
}
.votes__panel p {
    margin: 0;
    overflow-wrap: anywhere;
}
.votes__row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    gap: 4px 12px;
    padding-top: 10px;
    border-top: 1px solid var(--rack-raised);
}
.votes__row p {
    grid-column: 1 / -1;
}
.votes__figures {
    display: flex;
    flex-wrap: wrap;
    gap: 0 14px;
}
.votes__on {
    color: var(--color-accent-green, #93ffd4);
}
.votes__held {
    color: var(--fui-warn, #f8c146);
}
.votes__bad {
    color: var(--fui-bad, #ff8a8a);
}
.votes__off,
.votes__quiet {
    color: var(--rack-muted);
}
@media (pointer: coarse) {
    .votes[role] .votes__button.fui-btn,
    .votes[role] .votes__count.fui-btn,
    .votes__row :deep(.st-switch) {
        min-height: 44px;
    }
}
</style>
