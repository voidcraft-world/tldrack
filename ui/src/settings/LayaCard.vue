<template>
    <section class="fui-panel st-card" aria-labelledby="st-laya-title">
        <div class="st-card__head">
            <h2 id="st-laya-title" class="fui-techtext st-card__title" :title="ABOUT">LAYA</h2>
            <button
                v-if="view"
                type="button"
                class="ly-tag"
                :aria-expanded="open"
                :aria-controls="open ? 'st-laya-line' : undefined"
                :title="view.line"
                @click="open = !open"
            >
                <span class="fui-tag" :class="TAG_CLASS[view.tone]">{{ view.tag }}</span>
            </button>
            <span v-else-if="card?.kind === 'off'" class="sd-chip" :title="OFF_TIP">OFF</span>
            <span class="lr-grow"></span>
            <a v-if="card?.kind === 'off'" class="board-btn sd-btn--row" href="#plugins" :title="OFF_TIP">PLUGINS →</a>
            <template v-if="view">
                <button
                    v-if="view.start"
                    type="button"
                    class="board-btn"
                    :disabled="busy !== null"
                    title="Load the model now, so the next verdict does not wait for it"
                    @click="run('start')"
                >
                    <span class="fui-corner tl"></span><span class="fui-corner br"></span>{{ busy === 'start' ? 'STARTING…' : 'START' }}
                </button>
                <button
                    v-if="view.install"
                    type="button"
                    class="board-btn"
                    :class="{ 'sd-btn--armed': arm.armed.value === INSTALL }"
                    :disabled="busy !== null"
                    :title="`${INSTALL_COSTS} Press twice to start it.`"
                    @click="arm.press(INSTALL, () => void run('install'))"
                >
                    <span class="fui-corner tl"></span><span class="fui-corner br"></span>{{ install_label }}
                </button>
            </template>
        </div>
        <p v-if="!card" class="lr-loading">Asking the plugin…</p>
        <p v-else-if="card.kind === 'failed' && card.failure.kind !== 'unreachable'" class="fui-callout fui-callout--warn" role="alert">
            {{ card.failure.error }}
        </p>
        <template v-else-if="view">
            <StatusNotes :notes="armed_line" />
            <p v-if="open" id="st-laya-line" class="st-card__line" role="status">{{ view.line }}</p>
            <pre v-if="view.error" class="st-fix st-fix--log">{{ view.error }}</pre>
        </template>
        <p v-if="note" class="lr-status" :class="{ 'lr-status--bad': !note.ok }" role="status">{{ note.text }}</p>
    </section>
</template>

<script setup lang="ts">
/**
 * SETUP's Laya card: the state of the local review model, INSTALL and START. The routes and
 * what each state means: owned by `laya-install-client.ts` — see the note there.
 *
 * THE CARD'S POLL. While the state is `installing` or `starting` the card asks again every
 * two seconds, because those two states end by themselves and the operator is waiting on them.
 * In every other state, and whenever the browser tab is hidden, no timer is set: the next read is
 * the page's own (`page-bridge.ts` `use_reload`), which also picks the poll back up on return.
 *
 * INSTALL is armed: the first press says what it costs, on the button and as a status line
 * (`armed-notes.ts` owns why), and the second starts the download.
 *
 * THE STATE IS A TAG, AND ITS SENTENCE IS ONE PRESS AWAY. The card draws no sentence by default:
 * the tag says the state in a word and a hue (green ready, amber still to install, red failed),
 * its title is the sentence, and a press on the tag opens that sentence under the head, since a
 * finger has no hover. The plugin's own error text is never folded away.
 *
 * WHAT LAYA IS, and what to do while its plugin is off, are titles: on the card's name, and on the
 * OFF chip and its door to the PLUGINS tab (`PluginsTab.vue` owns the switch).
 */
import './settings-dense.css';

import { computed, onBeforeUnmount, ref } from 'vue';

import { useArmedAction } from '../composables/useArmedAction.ts';
import StatusNotes from './StatusNotes.vue';
import { ARMED_READ_MS, armed_note } from './armed-notes.ts';
import {
    LAYA_DOWNLOAD,
    LAYA_POLL_MS,
    fetch_laya_status,
    laya_card_of,
    laya_card_view,
    laya_lifecycle,
    laya_should_poll,
    type LayaCard,
    type LayaLifecycle,
    type LayaTone,
} from './laya-install-client.ts';
import { use_reload } from './page-bridge.ts';

const INSTALL = 'install';
/** What INSTALL costs: the armed line, and the button's title. */
const INSTALL_COSTS = `Downloads ${LAYA_DOWNLOAD}: the runtime, then the base model.`;
/** One hue per meaning: green ready, amber still to install, red failed. A state that ends by itself has none. */
const TAG_CLASS: Readonly<Record<LayaTone, string>> = { ok: 'fui-tag--ok', warn: 'fui-tag--warn', fail: 'sd-tag--bad', busy: '', idle: '' };
const ABOUT =
    'The local review model, a plugin of the bridge. It reads a finished turn and marks the row ✅ done or ⚠️ needs you. Nothing it reads leaves this machine.';
const OFF_TIP = 'The laya plugin is off on this bridge. Switch it on under PLUGINS; it mounts at the bridge’s next start.';

const card = ref<LayaCard | null>(null);
const busy = ref<LayaLifecycle | null>(null);
const note = ref<{ ok: boolean; text: string } | null>(null);
const arm = useArmedAction(ARMED_READ_MS);
/** The state's sentence is open under the head (the header owns the contract). */
const open = ref(false);

const view = computed(() => (card.value?.kind === 'status' ? laya_card_view(card.value.status) : null));
const install_label = computed(() => {
    if (busy.value === 'install') return 'INSTALLING…';
    return arm.armed.value === INSTALL ? `INSTALL? ${LAYA_DOWNLOAD.toUpperCase()}` : 'INSTALL';
});

const armed_line = computed(() => (arm.armed.value === INSTALL ? [armed_note(install_label.value, INSTALL_COSTS)] : []));

let timer: number | null = null;
let generation = 0;

function stop_poll(): void {
    if (timer !== null) window.clearTimeout(timer);
    timer = null;
}

/** One more read in two seconds, when the state on screen is one that ends by itself. */
function schedule(): void {
    stop_poll();
    const current = card.value;
    if (current?.kind !== 'status' || !laya_should_poll(current.status.state)) return;
    if (document.visibilityState !== 'visible') return;
    timer = window.setTimeout(() => void load(), LAYA_POLL_MS);
}

async function load(): Promise<void> {
    const mine = ++generation;
    const result = bridge.note(await fetch_laya_status());
    if (mine !== generation) return;
    card.value = laya_card_of(result);
    schedule();
}

const bridge = use_reload(() => void load());

async function run(action: LayaLifecycle): Promise<void> {
    busy.value = action;
    note.value = null;
    generation += 1; // a status read already out describes the state before this press
    // Not handed to `bridge.note`: a slow START is not a down bridge. The status read below is.
    const result = await laya_lifecycle(action);
    busy.value = null;
    if (result.ok) {
        card.value = { kind: 'status', status: result.data };
        schedule();
    } else {
        note.value = { ok: false, text: result.error };
        await load();
    }
}

onBeforeUnmount(stop_poll);
</script>

<style scoped>
/* The state tag as a press target: the button is bare, and the tag inside it keeps the kit's look. */
.ly-tag {
    display: inline-flex;
    padding: 0;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    cursor: pointer;
}
.ly-tag:focus-visible {
    outline: 2px solid var(--fui-accent);
    outline-offset: 2px;
}
</style>
