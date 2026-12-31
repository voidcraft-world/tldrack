<template>
    <section class="fui-panel st-card" aria-labelledby="st-update-title">
        <div class="st-card__head">
            <h2 id="st-update-title" class="fui-techtext st-card__title" :title="ABOUT">UPDATE</h2>
            <span v-if="headline" class="fui-tag" :class="TAG_CLASS[tag_tone(headline)]" :title="without_code_marks(headline.line)">{{
                headline.tag
            }}</span>
            <span v-else-if="unavailable" class="fui-tag fui-tag--warn" title="Updates are not available on this bridge">UNAVAILABLE</span>
            <span v-for="readout in readouts" :key="readout.key" :class="READOUT_CLASS[readout.tone]" :title="readout.tip">{{
                readout.text
            }}</span>
            <span class="lr-grow"></span>
            <template v-if="view?.supported">
                <button
                    v-if="newer && !flying"
                    type="button"
                    class="board-btn sd-btn--primary sd-btn--big"
                    title="The bridge now serves a newer build of this page. Reload to use it."
                    @click="reload_page"
                >
                    RELOAD
                </button>
                <button
                    type="button"
                    class="board-btn sd-btn--quiet"
                    :disabled="flying"
                    title="Ask the checkout’s remote now, without waiting for the timed check"
                    @click="press('check')"
                >
                    {{ checking ? 'CHECKING…' : 'CHECK NOW' }}
                </button>
                <button
                    type="button"
                    class="board-btn"
                    :class="update_class"
                    :disabled="flying || !view.available"
                    :title="update_tip(view)"
                    @click="arm.press(UPDATE, () => press('apply'))"
                >
                    {{ update_label }}
                </button>
            </template>
        </div>

        <p v-if="!view && !state.unsupported && !state.read_error" class="lr-loading">Asking the bridge…</p>
        <div v-if="state.unsupported" class="sd-line" role="status">
            <template v-if="state.unsupported.status === 404">
                <span class="sd-chip sd-chip--warn" title="This bridge predates self-update. Restart it once by hand, and this card works."
                    >BRIDGE PREDATES SELF-UPDATE</span
                >
                <RestartCommand why="Restart the bridge once by hand." />
            </template>
            <span v-else>{{ state.unsupported.error }}</span>
        </div>
        <p v-else-if="view && !view.supported" class="sd-line" role="status">
            <BridgeSentence :text="view.reason ?? 'it does not run from a git checkout it can pull'" />
        </p>

        <StatusNotes :notes="notes" />

        <div v-if="view?.supported" class="sd-cols">
            <section v-if="view.incoming.length" class="sd-block" aria-labelledby="st-update-incoming">
                <h3 id="st-update-incoming" class="sd-label">
                    Incoming <span class="fui-count" :title="`${view.behind} to pull`">{{ view.behind }}</span>
                </h3>
                <ul class="st-commits sd-commits">
                    <li v-for="commit in view.incoming" :key="commit.sha" class="st-commit" :title="commit.subject">
                        <code>{{ commit.sha }}</code>
                        <span>{{ commit.subject }}</span>
                    </li>
                </ul>
                <span
                    v-if="view.behind > view.incoming.length"
                    class="fui-count"
                    :title="`${view.behind - view.incoming.length} more than the card lists`"
                >
                    +{{ view.behind - view.incoming.length }} more
                </span>
            </section>

            <section class="sd-block" aria-label="What an update does, and when">
                <template v-if="view.available && !flying && plan">
                    <h3 class="sd-label">Update will</h3>
                    <p class="sd-plan">{{ plan }}</p>
                </template>
                <ul class="sd-cells">
                    <SettingRow
                        id="st-update-auto"
                        :name="switches.auto?.title ?? 'Auto-update'"
                        :lines="auto_lines"
                        :open="open === AUTO_UPDATE_KEY"
                        @toggle="toggle(AUTO_UPDATE_KEY)"
                    >
                        <template #readout>
                            <span v-if="switches.auto && auto_cost" class="fui-count" :title="cost_tip(switches.auto)">{{
                                auto_cost
                            }}</span>
                        </template>
                        <SettingSwitch
                            :on="auto_on"
                            :label="switches.auto?.title ?? 'Auto-update'"
                            data-setting="auto_update"
                            :disabled="saving.has(AUTO_UPDATE_KEY)"
                            describedby="st-update-auto-text"
                            @set="(on) => void set_switch(AUTO_UPDATE_KEY, on)"
                        />
                    </SettingRow>
                    <SettingRow
                        id="st-update-timed"
                        :name="switches.check?.title ?? 'Update check'"
                        :lines="check_lines"
                        :open="open === UPDATE_CHECK_KEY"
                        @toggle="toggle(UPDATE_CHECK_KEY)"
                    >
                        <template #readout>
                            <span v-if="!switches.check" class="fui-count" :title="UNREAD_LINE.text">NOT READ</span>
                            <span v-else-if="held" class="sd-chip" :title="HELD">ON BY AUTO</span>
                            <span
                                v-else-if="!switches.check.on"
                                class="fui-count"
                                :title="without_code_marks(`Without it: ${switches.check.without}`)"
                                >NO ⚙ DOT</span
                            >
                            <span v-else-if="check_cost" class="fui-count" :title="cost_tip(switches.check)">{{ check_cost }}</span>
                        </template>
                        <SettingSwitch
                            v-if="switches.check"
                            :on="switches.check.on"
                            :label="switches.check.title"
                            data-setting="update_check"
                            :disabled="saving.has(UPDATE_CHECK_KEY)"
                            describedby="st-update-timed-text"
                            @set="(on) => void set_switch(UPDATE_CHECK_KEY, on)"
                        />
                        <a
                            v-else
                            class="board-btn sd-btn--row"
                            href="#features"
                            title="Open FEATURES: the update check is there, with the other switches of this bridge. A plugin has its switch on PLUGINS."
                        >
                            FEATURES
                        </a>
                    </SettingRow>
                </ul>
            </section>
        </div>
    </section>
</template>

<script setup lang="ts">
/**
 * SETUP's update card: where the checkout stands against its remote, CHECK NOW, UPDATE, and the
 * two switches that decide what asks the remote unasked. The view and its routes: owned by
 * `update/update-client.ts`; every word here that is derived from it: `update/update-status.ts`;
 * when the card reads: `update/update-poller.ts` — see the notes there. The rack's ⚙ draws from
 * the same three. How the card lays those words out (readouts, one line per failure):
 * `update-card-model.ts`.
 *
 * NEVER RELOADS BY ITSELF. A run this card started may end with a newer build of this very page
 * being served. The card then offers RELOAD and waits: the operator may be mid-edit on another tab
 * of the page.
 *
 * UPDATE TAKES TWO PRESSES. It pulls, rebuilds and restarts the bridge, so the first press arms it
 * (amber, with the steps in its title) and the second runs it. CHECK NOW only reads, and is one.
 *
 * THE CARD TELLS THE PAGE WHEN THE BRIDGE CHANGED UNDER IT. Its poll is the only thing on the page
 * that keeps asking, so it is what notices the bridge stop answering, come back, or come back as a
 * new process. Each of those asks the page to read again (`page-bridge.ts` `retry`), which is what
 * puts the banner up, takes it down, and redraws THIS MACHINE after an update. Silence during a
 * run is not one of them: that is the restart, and the card says so itself.
 *
 * THE TWO SWITCHES ARE FEATURE SWITCHES (`features-client.ts`): the same writes FEATURES makes,
 * and the same rows. The card reads the feature list when it mounts (and when the page reads
 * again), takes each write's answer, and draws each switch as the bridge stores it, with the
 * bridge's own sentences and cost. Why the view cannot stand in for the list, and what the row
 * says while auto-update keeps the check running: owned by `update-card-model.ts` — see the note
 * there. With the list unread the auto-update switch still works from the view, as it always did,
 * and the update check is a link to FEATURES.
 */
import './settings-dense.css';

import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';

import { useArmedAction } from '../composables/useArmedAction.ts';
import BridgeSentence from './BridgeSentence.vue';
import RestartCommand from './RestartCommand.vue';
import SettingRow from './SettingRow.vue';
import SettingSwitch from './SettingSwitch.vue';
import StatusNotes from './StatusNotes.vue';
import { cost_readout, feature_lines, type DetailLine } from './feature-rows.ts';
import { fetch_features, set_features, type Feature } from './features-client.ts';
import { use_reload, watch_bridge_changes } from './page-bridge.ts';
import { RESTART_KEEPS } from './restart-words.ts';
import type { StatusNote } from './status-notes.ts';
import {
    AUTO_UPDATE_KEY,
    NO_SWITCHES,
    UPDATE_CHECK_KEY,
    check_held,
    plan_line,
    switches_match,
    tag_tone,
    update_notes,
    update_readouts,
    update_switches,
    update_tip,
    type ReadoutTone,
    type UpdateSwitches,
} from './update-card-model.ts';
import type { UpdateAction } from '../update/update-client.ts';
import { in_flight, only_checking, page_is_newer, update_headline, without_code_marks } from '../update/update-status.ts';
import { useUpdateStatus } from '../update/useUpdateStatus.ts';

/** How often "checked 2 min ago" is recounted. A clock, not a request. */
const CLOCK_MS = 30_000;
/** The arm's key, and how long the first press of UPDATE stays armed. */
const UPDATE = 'update';
const ARM_MS = 4_000;

const ABOUT = `Where this checkout stands against its remote. UPDATE pulls the new commits, rebuilds the page and restarts the bridge. ${RESTART_KEEPS}`;
const TAG_CLASS: Readonly<Record<ReadoutTone, string>> = {
    ok: 'fui-tag--ok',
    warn: 'fui-tag--warn',
    bad: 'sd-tag--bad',
    plain: '',
    dim: '',
};
/** A readout is a boxed value in its hue; a dim one is a plain count, with no box. */
const READOUT_CLASS: Readonly<Record<ReadoutTone, string>> = {
    ok: 'sd-chip sd-chip--ok',
    warn: 'sd-chip sd-chip--warn',
    bad: 'sd-chip sd-chip--bad',
    plain: 'sd-chip',
    dim: 'fui-count',
};
/** A row whose switch the feature list did not give: what the row can still say. */
const UNREAD_LINE: DetailLine = {
    label: '',
    text: 'This switch’s sentences were not read from the bridge. FEATURES lists every switch with what it does and what it costs.',
};
/** Why the check runs over a stored off (`update-card-model.ts` `check_held`). */
const HELD =
    'Auto-update asks the remote by itself, so the check runs while Auto-update is on, whatever this switch says. This switch decides again once Auto-update is off.';

const bridge = use_reload(() => void load_switches());
const update = useUpdateStatus();
const state = update.state;
const arm = useArmedAction(ARM_MS);

const now_ms = ref(Date.now());
let clock: number | null = null;
onMounted(() => {
    clock = window.setInterval(() => {
        if (!document.hidden) now_ms.value = Date.now();
    }, CLOCK_MS);
});
onBeforeUnmount(() => {
    if (clock !== null) window.clearInterval(clock);
});
// An answer is also a moment to recount from.
watch(state, () => {
    now_ms.value = Date.now();
});

const view = computed(() => state.value.view);
const flying = computed(() => in_flight(state.value));
const checking = computed(() => only_checking(state.value));
const headline = computed(() => update_headline(state.value, now_ms.value));
const readouts = computed(() => update_readouts(state.value, now_ms.value));
const newer = computed(() => page_is_newer(state.value));
const plan = computed(() => (view.value ? plan_line(view.value) : ''));
const unavailable = computed(() => state.value.unsupported !== null || view.value?.supported === false);

const update_class = computed(() => {
    if (arm.armed.value === UPDATE) return 'sd-btn--armed sd-btn--big';
    // RELOAD outranks it: a newer page on screen is the first thing to take.
    return view.value?.available && !(newer.value && !flying.value) ? 'sd-btn--primary sd-btn--big' : '';
});
const update_label = computed(() => {
    if (flying.value && !checking.value) return 'UPDATING…';
    return arm.armed.value === UPDATE ? 'UPDATE?' : 'UPDATE';
});
// An armed UPDATE must not outlive a view in which UPDATE can be pressed.
watch(
    () => !flying.value && view.value?.available === true,
    (pressable) => {
        if (!pressable) arm.disarm();
    }
);

function press(action: UpdateAction): void {
    void update.press(action);
}

function reload_page(): void {
    window.location.reload();
}

watch_bridge_changes(bridge, state);

// ── the two switches (the header owns where they are read from) ──────────────
const switches = shallowRef<UpdateSwitches>(NO_SWITCHES);
/** The keys with a write out: their switches wait for the answer. */
const saving = ref<ReadonlySet<string>>(new Set());
const switch_error = ref<string | null>(null);

let switch_reads = 0;

/** Read the stored switches. A failed read keeps the rows on screen: the next one, or a write's answer, redraws them. */
async function load_switches(): Promise<void> {
    const mine = ++switch_reads;
    const result = bridge.note(await fetch_features());
    // A newer read or a write is out: its answer is the one to draw.
    if (mine === switch_reads && result.ok) switches.value = update_switches(result.data.features);
}

// Something other than this card moved a switch: the view says so first. One read per change of the
// view's two facts, never one per poll (a bridge whose view and list disagree for good is read once).
let reread_for = '';
watch(view, (now) => {
    if (!now) return;
    if (switches_match(switches.value, now)) {
        reread_for = '';
        return;
    }
    const facts = `${now.auto}:${now.checks}`;
    if (facts === reread_for) return;
    reread_for = facts;
    void load_switches();
});

const auto_on = computed(() => switches.value.auto?.on ?? view.value?.auto ?? false);
const held = computed(() => check_held(switches.value));
const auto_cost = computed(() => cost_readout(switches.value.auto?.cost ?? ''));
const check_cost = computed(() => cost_readout(switches.value.check?.cost ?? ''));
const auto_lines = computed<DetailLine[]>(() => (switches.value.auto ? feature_lines(switches.value.auto) : [UNREAD_LINE]));
const check_lines = computed<DetailLine[]>(() => {
    const check = switches.value.check;
    if (!check) return [UNREAD_LINE];
    return held.value ? [...feature_lines(check), { label: 'Now', text: HELD }] : feature_lines(check);
});

function cost_tip(feature: Feature): string {
    return without_code_marks(`Costs: ${feature.cost}`);
}

/** The one row whose sentences are open, by its switch's key. */
const open = ref<string | null>(null);
function toggle(key: string): void {
    open.value = open.value === key ? null : key;
}

async function set_switch(key: string, on: boolean): Promise<void> {
    saving.value = new Set([...saving.value, key]);
    switch_error.value = null;
    switch_reads += 1; // a read already out describes the switches before this write
    const result = bridge.note(await set_features({ [key]: on }));
    saving.value = new Set([...saving.value].filter((held_key) => held_key !== key));
    if (!result.ok) {
        switch_error.value = result.kind === 'unreachable' ? null : result.error;
        return;
    }
    // The answer is the whole list after the write: both rows are drawn from it.
    switches.value = update_switches(result.data.features);
    // Switched on: ask the remote now, so the card says where the checkout stands without waiting
    // for the bridge's next timed check.
    if (result.data.features.find((feature) => feature.key === key)?.on) void update.press('check');
    else update.refresh();
}

const notes = computed<StatusNote[]>(() => [
    ...update_notes(state.value),
    ...(switch_error.value ? [{ key: 'switch', tone: 'bad' as const, label: 'SWITCH NOT SAVED', text: switch_error.value }] : []),
]);
</script>
