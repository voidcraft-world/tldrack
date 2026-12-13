<template>
    <section class="sd-bar" aria-label="What the bridge mounted, and the restart">
        <template v-if="view">
            <span class="sd-chip sd-chip--ok" :title="`${tally.loaded} mounted and running on this bridge, the built-in ones included. ${PLUGINS_ABOUT}`">
                {{ tally.loaded }} LOADED
            </span>
            <span v-if="tally.off" class="fui-count" :title="`${tally.off} not mounted at this start: switched off, or never switched on`">{{ tally.off }} OFF</span>
            <span
                v-if="tally.failed"
                class="sd-chip sd-chip--bad"
                role="status"
                :title="`${tally.failed} did not mount: the row says why, and the full line is in the bridge’s log`"
            >
                {{ tally.failed }} FAILED
            </span>
            <span v-if="tally.idle" class="sd-chip sd-chip--warn" role="status" :title="IDLE_TIP">{{ tally.idle }} IDLE</span>
            <span v-if="tally.unknown" class="fui-count" :title="UNSAID_WHY">{{ tally.unknown }} NOT SAID</span>
        </template>
        <span class="lr-grow"></span>
        <template v-if="offered">
            <span v-if="reason" class="sd-chip sd-chip--warn" role="status" :title="reason.tip">{{ reason.text }}</span>
            <button
                v-if="door === 'button'"
                type="button"
                class="board-btn sd-btn--big"
                :class="restart.armed.value ? 'sd-btn--armed' : 'sd-btn--primary'"
                :disabled="flying || switches.saving.value.size > 0"
                :title="restart.tip.value"
                @click="restart.press()"
            >
                {{ restart.label.value }}
            </button>
            <template v-else-if="door === 'command'">
                <span class="sd-chip sd-chip--warn" :title="by_hand_why">BY HAND</span>
                <RestartCommand :why="by_hand_why" />
            </template>
        </template>
    </section>

    <p class="st-card__about">The status shows what is running. Switches choose what loads at the next restart. Idle plugins need separate permission.</p>
    <div v-if="pending.length" class="st-sample" role="status">
        <strong>Pending restart</strong>
        <span v-for="item in pending" :key="item">{{ item }}</span>
        <template v-if="discard_keys.length">
            <span>Switches are saved now. Discard restores pending plugin switches for all devices. It leaves settings.json alone and never grants permissions.</span>
            <button class="board-btn" type="button" :disabled="flying || switches.loading.value || switches.saving.value.size > 0"
                @click="arm.press(DISCARD, () => void switches.write(restore))">
                {{ arm.armed.value === DISCARD ? 'Confirm discard' : 'Discard plugin changes' }}
            </button>
        </template>
        <button v-if="restart.armed.value || arm.armed.value === DISCARD" class="board-btn" type="button" @click="arm.disarm()">Cancel</button>
    </div>
    <StatusNotes :notes="notes" />
    <div v-if="switches.problem.value?.restart" class="sd-line">
        <RestartCommand :why="RESTART_TO_LIST" />
    </div>

    <section class="fui-panel st-card" aria-label="Every plugin of this bridge">
        <template v-if="!view">
            <p v-if="!switches.problem.value && switches.loading.value" class="lr-loading">Reading the bridge’s plugins…</p>
            <p v-else class="lr-loading" title="Nothing read yet"><span aria-hidden="true">—</span><span class="st-sr">Nothing read yet</span></p>
        </template>
        <p v-else-if="drawn.length === 0" class="lr-loading" :title="NONE_TIP"><span aria-hidden="true">—</span><span class="st-sr">{{ NONE_TIP }}</span></p>
        <ul v-else class="sd-cells sd-cells--line" :class="{ 'sd-cells--tight': drawn.length > TIGHT_OVER }">
            <SettingRow
                v-for="(entry, index) in drawn"
                :id="`st-plugin-${index}`"
                :key="entry.row.id"
                :name="entry.row.name"
                :lines="entry.lines"
                :open="open === entry.row.id"
                @toggle="toggle(entry.row.id)"
            >
                <template #readout>
                    <span class="pl-mark" :title="entry.mark.tip" aria-hidden="true">
                        <span class="st-mark" :class="`st-mark--${entry.mark.level}`">{{ entry.mark.mark }}</span>
                        <span v-if="entry.mark.word" class="pl-mark__word" :class="`st-mark--${entry.mark.word_level}`">{{ entry.mark.word }}</span>
                    </span>
                    <span v-if="entry.waits" class="sd-chip sd-chip--warn" :title="waits_tip(entry.row)">RESTART</span>
                    <button
                        v-if="entry.enable"
                        type="button"
                        class="board-btn sd-btn--row"
                        :class="{ 'sd-btn--armed': arm.armed.value === entry.arm_key }"
                        :disabled="writing(entry.row)"
                        :title="enable_tip(entry.row)"
                        @click="press_enable(entry.arm_key, entry.enable)"
                    >
                        {{ arm.armed.value === entry.arm_key ? 'ENABLE?' : 'ENABLE' }}
                    </button>
                </template>
                <SettingSwitch
                    v-if="entry.row.feature"
                    :on="entry.row.feature.on"
                    :label="entry.row.name"
                    :disabled="writing(entry.row)"
                    :describedby="`st-plugin-${index}-text`"
                    @set="(on) => void switches.write(switch_changes(entry.row, on))"
                />
                <span v-else class="fui-count" title="Built into the bridge: it has no directory, so it has no switch">BUILT IN</span>
                <template v-if="entry.ask" #under>
                    <span class="fui-count" :title="entry.ask.tip">{{ entry.ask.label }}</span>
                    <CopyCommand v-if="entry.ask.line" :command="entry.ask.line" :title="entry.ask.tip" into="settings.json" />
                </template>
            </SettingRow>
        </ul>
    </section>
</template>

<script setup lang="ts">
/**
 * PLUGINS: what the bridge mounts. One row per plugin, with whether it loaded, and one press to
 * restart the bridge when a saved switch waits for it. The rows, the marks and every word here:
 * owned by `plugin-rows.ts` — see the note there.
 *
 *   HEAD   N LOADED · N OFF · N FAILED · N IDLE (each but the first only above zero), and, only
 *          when a restart would change something, what it is for and RESTART BRIDGE. No heading:
 *          the lit tab above is the subject.
 *   ROWS   name · load mark · RESTART while a saved answer waits · ENABLE · the switch. A
 *          built-in plugin has BUILT IN where a switch would be. ENABLE is on a row that is on and
 *          whose plugin still waits for a yes of its own, where the bridge lets this page say it;
 *          where it does not, the row says what settings.json needs (the line to add, with COPY,
 *          or the key to set), and takes the card's whole line so it is read whole. What the
 *          plugin does, what it costs and what is lost without it are the name's title and the
 *          detail a press on the name opens (`SettingRow.vue` owns that contract). The mark is
 *          hidden from a screen reader: the row's own text ends with the same sentence, as its
 *          "Now" line.
 *
 * A SWITCH IS THE SAME WRITE FEATURES MAKES (`POST /features`, keys the bridge offered), and so is
 * ENABLE. The tab sends back the row's keys as given. It never names a directory, a module or a
 * package, and it installs nothing: `bridge/tldrack/features.py` owns why a page can do no more
 * than that, and `plugin-rows.ts` which keys one press sends, and why the switch never sends
 * ENABLE's.
 *
 * RESTART BRIDGE AND ENABLE TAKE TWO PRESSES, on one arm for the tab. A restart is the operator's
 * call, and ENABLE tells a plugin to reach other machines or spend a model call. The first press
 * arms the button (amber, `RESTART BRIDGE?`, `ENABLE?`) and puts what the second press does on
 * screen as a status line (`armed-notes.ts` owns why); the second asks the bridge. The restart's
 * press, and what the button gives way to on a bridge that cannot restart itself or predates the
 * action: owned by `use-restart-press.ts` — see the note there. There the command is drawn with
 * its COPY, under the word BY HAND.
 *
 * THE TAB TELLS THE PAGE WHEN THE BRIDGE CHANGED UNDER IT, as SETUP's update card does and with the
 * same poll: owned by `UpdateCard.vue` — see the note there. That is what re-reads the rows after a
 * restart, so the marks are the new process's and the button goes away.
 *
 * A SETTING MAY BE EDITED OUTSIDE THE PAGE, so while a row asks for one the rows are read again
 * each time the window takes focus: the operator comes back from their editor to a row that knows.
 */
import './settings-dense.css';

import { computed, onBeforeUnmount, ref, watch } from 'vue';

import { watch_page_return } from '../agent-rack/page-return.ts';
import { useArmedAction } from '../composables/useArmedAction.ts';
import CopyCommand from './CopyCommand.vue';
import RestartCommand from './RestartCommand.vue';
import SettingRow from './SettingRow.vue';
import SettingSwitch from './SettingSwitch.vue';
import StatusNotes from './StatusNotes.vue';
import { ARMED_READ_MS, armed_note } from './armed-notes.ts';
import { PLUGINS_ABOUT, waits_for_restart } from './features-client.ts';
import {
    enable_arm_key,
    enable_changes,
    enable_consequence,
    enable_tip,
    load_mark,
    load_unsaid,
    needs_setting,
    plugin_lines,
    plugin_rows,
    plugin_tally,
    restart_notes,
    restart_offered,
    restart_reason,
    restart_stake,
    setting_ask,
    setting_saved,
    switch_changes,
    waits_on_restart,
    type PluginRow,
} from './plugin-rows.ts';
import type { StatusNote } from './status-notes.ts';
import { switch_notes } from './switch-notes.ts';
import { use_feature_switches } from './use-feature-switches.ts';
import { RESTART, use_restart_press } from './use-restart-press.ts';

/** More rows than this are drawn narrower (every plugin of a full rack). */
const TIGHT_OVER = 8;

const UNSAID_WHY = 'This bridge did not say whether its plugins loaded: it predates this tab, or could not tell. Run this once in a terminal, and the rows and RESTART BRIDGE work from then on.';
const IDLE_TIP = 'Mounted and doing nothing: the plugin’s own setting keeps it off. Its row has ENABLE, or the line to add to settings.json.';
const NONE_TIP = 'This bridge has no plugin to mount: no plugin list names one, and there is no checkout beside it.';
const RESTART_TO_LIST = 'Restart the bridge by hand, and its plugins are listed here.';
const BY_HAND = 'This bridge cannot restart itself. Run this in a terminal, and the saved switches apply.';

const switches = use_feature_switches();
const bridge = switches.bridge;
const DISCARD = 'discard';
const arm = useArmedAction(ARMED_READ_MS);

const view = computed(() => switches.view.value);
const rows = computed(() => (view.value ? plugin_rows(view.value) : []));
/** Each row with what the template draws of it, worked out once per list. */
const drawn = computed(() =>
    rows.value.map((row) => ({
        row,
        mark: load_mark(row),
        lines: plugin_lines(row),
        ask: setting_ask(row),
        enable: enable_changes(row),
        arm_key: enable_arm_key(row),
        waits: waits_on_restart(row),
    })),
);
const pending = computed(() => [
    ...(view.value?.features ?? []).filter(waits_for_restart).map(feature => feature.title + (feature.on ? ' · On' : ' · Off')),
    ...rows.value.filter(setting_saved).map(row => row.name + ' · Enable'),
]);
// Pending switches differ from the bridge's startup state. A separate permission may
// only be withdrawn when the bridge still offers its key, never inferred or granted.
const restore = computed(() => {
    const changes: Record<string, boolean> = {};
    for (const row of rows.value) {
        if (row.pending && row.feature) changes[row.id] = !row.feature.on;
        if (setting_saved(row) && row.enable_key) changes[row.enable_key] = false;
    }
    return changes;
});
const discard_keys = computed(() => Object.keys(restore.value));
watch(restore, () => {
    if (arm.armed.value === DISCARD || restart.armed.value) arm.disarm();
});
const tally = computed(() => plugin_tally(rows.value));
const stake = computed(() => restart_stake(view.value, rows.value));
const reason = computed(() => restart_reason(stake.value));
/** The bridge gave the rows no load state: the head shows the command, whatever else is true. */
const unsaid = computed(() => load_unsaid(rows.value));
const offered = computed(() => restart_offered(stake.value) || unsaid.value);
/** Why the head shows a command where the button would be. */
const by_hand_why = computed(() => (unsaid.value ? UNSAID_WHY : BY_HAND));

const restart = use_restart_press({ arm, unsaid: () => unsaid.value });
const state = restart.state;
const flying = restart.flying;
const door = restart.door;
const refused = restart.refused;

/** The one row whose sentences are open. */
const open = ref<string | null>(null);
function toggle(id: string): void {
    open.value = open.value === id ? null : id;
}

function waits_tip(row: PluginRow): string {
    if (row.pending) return `Saved ${row.feature?.on ? 'on' : 'off'}. It applies at the bridge’s next start: RESTART BRIDGE, above.`;
    return 'Its own setting is now said. The plugin reads it at the bridge’s next start: RESTART BRIDGE, above.';
}

/** A write of this row is out, or a run is going: its switch and its ENABLE wait for the answer. */
function writing(row: PluginRow): boolean {
    const saving = switches.saving.value;
    return flying.value || saving.has(row.id) || (row.enable_key !== null && saving.has(row.enable_key));
}

// ── a setting edited outside the page (the header owns why) ──────────────────
const asks_for_setting = computed(() => rows.value.some((row) => needs_setting(row) || setting_saved(row)));
// Being shown again already re-reads (`page-bridge.ts` `use_reload`); a focus is the extra chance.
const stop_watching = watch_page_return((how) => {
    if (how === 'focus' && asks_for_setting.value) switches.reload();
});
onBeforeUnmount(stop_watching);

// ── the two presses (the header owns why) ────────────────────────────────────
/** ENABLE on one row: the first press arms it, the second writes the plugin's own yes. */
function press_enable(key: string, changes: Record<string, boolean>): void {
    arm.press(key, () => void switches.write(changes));
}

// An arm must not outlive its button: the restart's goes when the head stops offering it, and an
// ENABLE's when a re-read finds its row no longer asks. (`use-restart-press.ts` drops the restart's
// when the button itself gives way.)
watch(offered, (now) => {
    if (!now && restart.armed.value) arm.disarm();
});
watch(drawn, (list) => {
    arm.retain([RESTART, DISCARD, ...list.filter((entry) => entry.enable !== null).map((entry) => entry.arm_key)]);
});

/** What the second press of the armed button does, as the tab's first status line. */
const armed_line = computed<StatusNote[]>(() => {
    const key = arm.armed.value;
    if (key === null) return [];
    if (key === RESTART) return [armed_note(restart.label.value, restart.consequence)];
    const entry = drawn.value.find((candidate) => candidate.arm_key === key);
    return entry ? [armed_note(`ENABLE ${entry.row.name.toUpperCase()}?`, enable_consequence(entry.row))] : [];
});

// ── the page is told when the bridge changed under it (the header names the owner) ──
const down = computed(() => state.value.no_view_since !== null && !flying.value);
const boot_id = computed(() => state.value.view?.boot_id ?? null);
watch(down, () => bridge.retry());
watch(boot_id, (now, before) => {
    if (now !== null && before !== null) bridge.retry();
});

const notes = computed<StatusNote[]>(() => [
    ...armed_line.value,
    ...switch_notes(view.value, switches.problem.value, switches.write_error.value),
    ...restart_notes(state.value, refused.value, offered.value),
]);
</script>

<style scoped>
/* A row's load state: the page's own mark (`st-mark`, settings.css), and beside it a short word
   when the row asks for the operator (a failure's error class, a missing setting). The word gives
   way before the row does: it is cut with an ellipsis, and its sentence is the mark's title. */
.pl-mark {
    display: inline-flex;
    flex: 0 1 auto;
    align-items: baseline;
    gap: 5px;
    min-width: 0;
    font-size: 1rem;
    white-space: nowrap;
}
.pl-mark__word {
    min-width: 0;
    overflow: hidden;
    font-family: var(--fui-mono);
    font-size: 0.78rem;
    font-weight: 700;
    letter-spacing: 0.04em;
    text-overflow: ellipsis;
}
</style>
