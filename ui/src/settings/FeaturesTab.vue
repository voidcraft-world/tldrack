<template>
    <section class="sd-bar" aria-labelledby="st-preset-title">
        <h2
            id="st-preset-title"
            class="fui-techtext st-card__title"
            title="Each preset sets this browser and the bridge in one press, and takes two presses."
        >
            Presets
        </h2>
        <button
            v-for="preset in PRESETS"
            :key="preset"
            type="button"
            class="board-btn sd-btn--big"
            :class="{ 'sd-btn--armed': arm.armed.value === preset }"
            :disabled="applying"
            :title="preset_tip(preset, plans[preset])"
            @click="arm.press(preset, () => void apply_preset(preset))"
        >
            {{ arm.armed.value === preset ? `Apply ${PRESET_LABELS[preset]}?` : PRESET_LABELS[preset] }}
            <span v-if="in_place(preset)" class="sd-btn__count sd-btn__count--done" aria-hidden="true">✓</span>
            <span v-else class="sd-btn__count" aria-hidden="true">{{ plans[preset].moves }}</span>
        </button>
        <StatusNotes :notes="preset_notes" />
        <div v-if="review" class="st-sample" role="status">
            <strong>Review changes before applying</strong>
            <span>This browser · {{ review.browser.join(', ') || 'No changes' }}</span>
            <span v-if="!review.bridge_read">Bridge unavailable. Only this browser will change.</span>
            <span v-if="review.bridge_off.length">Bridge off · {{ review.bridge_off.join(', ') }}</span>
            <span v-if="review.bridge_on.length">Bridge on · {{ review.bridge_on.join(', ') }}</span>
            <button type="button" class="board-btn" @click="arm.disarm()">Cancel</button>
        </div>
    </section>

    <div class="sd-pair">
        <section class="fui-panel st-card" aria-labelledby="st-browser-title">
            <div class="st-card__head">
                <h2
                    id="st-browser-title"
                    class="fui-techtext st-card__title"
                    title="What this device draws. Another device on the same bridge keeps its own answers."
                >
                    This browser
                </h2>
                <span
                    v-if="!stored"
                    class="sd-chip sd-chip--warn"
                    role="status"
                    title="This browser stored nothing for the page (a private window, or blocked site data), so these choices hold for this visit only."
                >
                    THIS VISIT ONLY
                </span>
            </div>
            <ul class="sd-cells sd-cells--one">
                <SettingRow
                    id="st-office"
                    name="3D office"
                    :lines="BROWSER_LINES.office"
                    :open="open === 'browser:office'"
                    @toggle="toggle('browser:office')"
                >
                    <template #readout
                        ><span class="fui-count" title="Costs a GPU: the scene is drawn on every frame while the office is on screen"
                            >GPU</span
                        ></template
                    >
                    <SettingSwitch
                        :on="prefs.office"
                        label="3D office"
                        describedby="st-office-text"
                        @set="(on) => set_prefs({ ...prefs, office: on })"
                    />
                </SettingRow>
                <SettingRow
                    id="st-office-quality"
                    name="Office quality"
                    :lines="BROWSER_LINES.quality"
                    :open="open === 'browser:quality'"
                    @toggle="toggle('browser:quality')"
                >
                    <SettingChoice
                        name="st-office-quality"
                        label="Office quality"
                        :options="QUALITY_OPTIONS"
                        :value="prefs.office_quality"
                        @set="(quality) => set_prefs({ ...prefs, office_quality: quality })"
                    />
                </SettingRow>
                <SettingRow
                    id="st-motion"
                    name="Motion"
                    :lines="BROWSER_LINES.motion"
                    :open="open === 'browser:motion'"
                    @toggle="toggle('browser:motion')"
                >
                    <SettingSwitch
                        :on="prefs.motion"
                        label="Motion"
                        describedby="st-motion-text"
                        @set="(on) => set_prefs({ ...prefs, motion: on })"
                    />
                </SettingRow>
                <SettingRow
                    id="st-effects"
                    name="Shader effects"
                    :lines="BROWSER_LINES.effects"
                    :open="open === 'browser:effects'"
                    @toggle="toggle('browser:effects')"
                >
                    <SettingSwitch
                        :on="prefs.effects"
                        label="Shader effects"
                        describedby="st-effects-text"
                        @set="(on) => set_prefs({ ...prefs, effects: on })"
                    />
                </SettingRow>
            </ul>
        </section>

        <OptionalParts />
    </div>

    <section v-if="!features" class="fui-panel st-card" aria-labelledby="st-bridge-title">
        <div class="st-card__head">
            <h2 id="st-bridge-title" class="fui-techtext st-card__title">Bridge · All devices</h2>
        </div>
        <StatusNotes :notes="bridge_notes" />
        <div v-if="problem?.restart" class="sd-line">
            <RestartCommand :why="RESTART_TO_LIST" />
        </div>
        <p v-if="!problem && loading" class="lr-loading">Reading the bridge’s switches…</p>
        <p v-else-if="!problem" class="lr-loading" title="Nothing read yet">
            <span aria-hidden="true">—</span><span class="st-sr">Nothing read yet</span>
        </p>
    </section>

    <template v-else>
        <StatusNotes :notes="bridge_notes" />
        <div v-if="problem?.restart" class="sd-line">
            <RestartCommand :why="RESTART_TO_LIST" />
        </div>
        <p v-if="groups.length === 0 && !plugins" class="lr-loading">This bridge offers no switches.</p>

        <h3>Bridge · All devices</h3>
        <section
            v-for="(group, group_index) in groups"
            :key="group.id"
            class="fui-panel st-card"
            :aria-labelledby="`st-group-${group_index}`"
        >
            <div class="st-card__head">
                <h2 :id="`st-group-${group_index}`" class="fui-techtext st-card__title" :title="group.about || undefined">
                    {{ group.title }}
                </h2>
                <span class="fui-count" :title="`${group.tally.on} of ${group.tally.total} on`"
                    >{{ group.tally.on }}/{{ group.tally.total }} ON</span
                >
                <span
                    v-if="group.tally.restart_only"
                    class="fui-count"
                    title="Each of these is read once, when the bridge starts: a change waits for the next start."
                >
                    AT NEXT START
                </span>
                <template v-if="group.tally.pending">
                    <span
                        class="sd-chip sd-chip--warn"
                        role="status"
                        :title="`${group.tally.pending} saved ${group.tally.pending === 1 ? 'change waits' : 'changes wait'} for the bridge’s next start.`"
                    >
                        {{ group.tally.pending }} {{ group.tally.pending === 1 ? 'WAITS' : 'WAIT' }} FOR A RESTART
                    </span>
                    <a class="board-btn sd-btn--row" href="#plugins" :title="RESTART_DOOR_TIP">RESTART ON PLUGINS →</a>
                </template>
            </div>
            <ul class="sd-cells" :class="{ 'sd-cells--tight': group.features.length > TIGHT_OVER }">
                <SettingRow
                    v-for="(feature, index) in group.features"
                    :id="`st-feature-${group_index}-${index}`"
                    :key="feature.key"
                    :name="feature.title"
                    :lines="feature_lines(feature)"
                    :open="open === feature.key"
                    @toggle="toggle(feature.key)"
                >
                    <template #readout>
                        <span v-if="cost_readout(feature.cost)" class="fui-count" :title="without_code_marks(`Costs: ${feature.cost}`)">
                            {{ cost_readout(feature.cost) }}
                        </span>
                        <span
                            v-if="waits_for_restart(feature)"
                            class="sd-chip sd-chip--warn"
                            :title="`Saved. It applies at the next start: ${RESTART_COMMAND}`"
                            >RESTART</span
                        >
                    </template>
                    <SettingSwitch
                        :on="feature.on"
                        :label="feature.title"
                        :disabled="saving.has(feature.key)"
                        :describedby="`st-feature-${group_index}-${index}-text`"
                        @set="(on) => void write({ [feature.key]: on })"
                    />
                    <template v-if="feature.key === AUTO_CLEANUP_KEY" #under><AutoCleanupWait /></template>
                </SettingRow>
            </ul>
        </section>

        <section v-if="plugins" class="sd-bar" aria-labelledby="st-plugins-door">
            <h2 id="st-plugins-door" class="fui-techtext st-card__title" :title="PLUGINS_ABOUT">PLUGINS</h2>
            <span class="fui-count" :title="`${plugins.on} of ${plugins.total} plugins switched on`"
                >{{ plugins.on }}/{{ plugins.total }} ON</span
            >
            <span
                v-if="plugins.pending"
                class="sd-chip sd-chip--warn"
                role="status"
                :title="`${plugins.pending} saved ${plugins.pending === 1 ? 'change waits' : 'changes wait'} for the bridge’s next start. ${RESTART_DOOR_TIP}`"
            >
                {{ plugins.pending }} {{ plugins.pending === 1 ? 'WAITS' : 'WAIT' }} FOR A RESTART
            </span>
            <a
                class="board-btn sd-btn--row"
                href="#plugins"
                title="Open the PLUGINS tab: each plugin’s switch, whether it loaded, and RESTART BRIDGE"
                >OPEN →</a
            >
        </section>
    </template>
</template>

<script setup lang="ts">
/**
 * FEATURES: one place to switch off the parts of the rack that cost a CPU or a GPU.
 *
 *   PRESETS       LITE and DEFAULTS: both halves in one press, armed. Each button counts the
 *                 switches it would move now, and its title names them (`feature-rows.ts`).
 *   THIS BROWSER  what this device draws: `config/rack-prefs.ts` owns the three switches and why
 *                 they are per device. Saved on change; the rack in another tab follows.
 *   OPTIONAL      three parts with routes of their own: `OptionalParts.vue`, beside THIS BROWSER.
 *   THE BRIDGE    what the bridge runs, a card per group: `features-client.ts`. A switch moves
 *                 when the bridge says it did, never before (`use-feature-switches.ts`).
 *   PLUGINS       one line: how many plugins are on, how many saved answers wait for a restart,
 *                 and the door to the PLUGINS tab (`PluginsTab.vue`), which owns their switches.
 *                 The presets still set them: a preset is every switch of the bridge at once.
 *
 * ONE SWITCH IS ONE ROW: its name, its cost as a readout, the switch. What it does, what it costs
 * and what is lost without it are the name's title and the detail a press on the name opens
 * (`SettingRow.vue` owns that contract). One detail is open at a time on the tab.
 *
 * A `restart` switch on this tab says that it waits, and where the restart is: the one button
 * that makes it is PLUGINS' RESTART BRIDGE (`plugin-rows.ts` owns when it is offered, which is for
 * any switch of the bridge that waits). A group here with a saved change that waits links there,
 * and the command for a terminal is in that link's title.
 */
import './settings-dense.css';

import { computed, onBeforeUnmount, ref } from 'vue';

import { useArmedAction } from '../composables/useArmedAction.ts';
import { FUI_MOTION_FLAGS } from '../config/fui-motion-flags.ts';
import {
    DEFAULT_RACK_PREFS,
    LITE_RACK_PREFS,
    load_rack_prefs,
    save_rack_prefs,
    watch_rack_prefs,
    type OfficeQuality,
    type RackPrefs,
} from '../config/rack-prefs.ts';
import { without_code_marks } from '../update/update-status.ts';
import AutoCleanupWait from './AutoCleanupWait.vue';
import OptionalParts from './OptionalParts.vue';
import RestartCommand from './RestartCommand.vue';
import SettingChoice from './SettingChoice.vue';
import SettingRow from './SettingRow.vue';
import SettingSwitch from './SettingSwitch.vue';
import StatusNotes from './StatusNotes.vue';
import { AUTO_CLEANUP_KEY } from './auto-cleanup-client.ts';
import { cost_readout, feature_lines, group_tally, preset_plan, preset_tip, type DetailLine, type PresetId } from './feature-rows.ts';
import {
    PLUGINS_ABOUT,
    RESTART_COMMAND,
    changes_needed,
    default_changes,
    group_features,
    lite_changes,
    waits_for_restart,
} from './features-client.ts';
import { PLUGINS_GROUP } from './plugin-rows.ts';
import type { StatusNote } from './status-notes.ts';
import { switch_notes } from './switch-notes.ts';
import { use_feature_switches } from './use-feature-switches.ts';

const ARM_MS = 30_000;
const RESTART_TO_LIST = 'Restart the bridge by hand, and its switches are listed here.';
const RESTART_DOOR_TIP = `PLUGINS has RESTART BRIDGE, pressed twice. Or in a terminal: ${RESTART_COMMAND}`;
/** A group with more switches than this draws them narrower (every plugin of a full rack). */
const TIGHT_OVER = 8;
const PRESETS: readonly PresetId[] = ['lite', 'defaults'];
const PRESET_LABELS: Readonly<Record<PresetId, string>> = { lite: 'Lite', defaults: 'Defaults' };
const QUALITY_OPTIONS: ReadonlyArray<{ value: OfficeQuality; label: string; title: string }> = [
    { value: 'sharp', label: 'SHARP', title: 'Supersampled: the sharpest picture, the most GPU' },
    { value: 'light', label: 'LIGHT', title: 'The display’s own pixels, about 30 frames a second' },
];
/** This browser's rows, in the page's words. */
const BROWSER_LINES: Readonly<Record<'office' | 'quality' | 'motion' | 'effects', readonly DetailLine[]>> = {
    office: [
        { label: '', text: 'Every agent at a desk, in the rack’s canvas pane.' },
        { label: 'Without it', text: 'The 3D library is never loaded and nothing is drawn per frame.' },
    ],
    quality: [
        { label: 'Sharp', text: 'supersamples the scene on every frame.' },
        { label: 'Light', text: 'draws the display’s own pixels, about 30 times a second.' },
    ],
    effects: [
        { label: 'Terminal', text: 'Choose a preset and adjust its intensity in Terminal FX. Native keeps the screen unchanged.' },
        { label: 'Office', text: 'Hover over a team to see dependencies, or choose a thermal view for activity, context or CPU.' },
        {
            label: 'Repo',
            text: 'Merge Singularity sends sparks to the base island when an open PR merges. Reduced motion skips the animation.',
        },
    ],
    motion: [
        { label: '', text: 'The panels’ transitions.' },
        { label: 'Either way', text: 'the scanner on a control that is still working keeps running.' },
    ],
};

/** The one row whose sentences are open, on the whole tab. */
const open = ref<string | null>(null);
function toggle(key: string): void {
    open.value = open.value === key ? null : key;
}

// ── this browser ─────────────────────────────────────────────────────────────
const prefs = ref<RackPrefs>(load_rack_prefs());
/** False once a save stored nothing: the page then says the choice is for this visit. */
const stored = ref(true);

function set_prefs(next: RackPrefs): void {
    prefs.value = next;
    stored.value = save_rack_prefs(next);
    // The browser tells every tab but the writer, so the writer applies its own switch: how a
    // page follows MOTION is owned by styles/motion-pref.ts — see the note there.
    FUI_MOTION_FLAGS.enabled = next.motion;
}

// A change made in another tab (a second settings page) lands here too.
const stop_watching = watch_rack_prefs((next) => {
    prefs.value = next;
});
onBeforeUnmount(stop_watching);

// ── the bridge ───────────────────────────────────────────────────────────────
// The list, its reads and its writes: owned by use-feature-switches.ts — see the note there.
const { view: features, loading, problem, saving, write_error, write } = use_feature_switches();

const all_groups = computed(() => group_features(features.value?.features ?? []));
/** The groups this tab draws as cards: every group but the plugins, which PLUGINS draws. */
const groups = computed(() =>
    all_groups.value.filter((group) => group.id !== PLUGINS_GROUP).map((group) => ({ ...group, tally: group_tally(group.features) }))
);
/** The plugins as counts, for their one line; null when this bridge offers none. */
const plugins = computed(() => {
    const group = all_groups.value.find((candidate) => candidate.id === PLUGINS_GROUP);
    return group ? group_tally(group.features) : null;
});

/** What is wrong with the bridge's half, one line each (`switch-notes.ts`). */
const bridge_notes = computed<StatusNote[]>(() => switch_notes(features.value, problem.value, write_error.value));

// ── presets ──────────────────────────────────────────────────────────────────
const arm = useArmedAction(ARM_MS);
const applying = ref(false);
/** Why a preset's last press landed on one half only. A press that landed whole needs no line: its button turns to ✓. */
const preset_failure = ref<string | null>(null);

/** What each preset would move right now: the count on its button, the names in its title. */
const plans = computed(() => ({
    lite: preset_plan('lite', prefs.value, features.value?.features ?? null),
    defaults: preset_plan('defaults', prefs.value, features.value?.features ?? null),
}));

const review = computed(() => {
    const preset = PRESETS.find((id) => id === arm.armed.value);
    return preset ? plans.value[preset] : null;
});

/** In place: nothing to move, with both halves read. */
function in_place(preset: PresetId): boolean {
    const plan = plans.value[preset];
    return plan.moves === 0 && plan.bridge_read;
}

const preset_notes = computed<StatusNote[]>(() =>
    preset_failure.value ? [{ key: 'preset', tone: 'bad', label: 'HALF SET', text: preset_failure.value }] : []
);

async function apply_preset(preset: PresetId): Promise<void> {
    preset_failure.value = null;
    set_prefs({ ...(preset === 'lite' ? LITE_RACK_PREFS : DEFAULT_RACK_PREFS) });
    const list = features.value?.features;
    if (!list) {
        preset_failure.value = 'This browser is set. The bridge’s switches were not read, so none of them changed.';
        return;
    }
    const changes = preset === 'lite' ? lite_changes(list) : default_changes(list);
    applying.value = true;
    const done = changes_needed(list, changes) === 0 || (await write(changes));
    applying.value = false;
    if (!done) preset_failure.value = 'This browser is set. The bridge did not take its half: its switches are as they were.';
}
</script>
