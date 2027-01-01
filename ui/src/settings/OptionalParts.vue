<template>
    <section class="fui-panel st-card" aria-labelledby="st-optional-title">
        <div class="st-card__head">
            <h2
                id="st-optional-title"
                class="fui-techtext st-card__title"
                title="Three parts the bridge keeps a switch for by itself. Each change lands at once."
            >
                Bridge · Optional tools
            </h2>
        </div>
        <ul class="sd-cells sd-cells--one">
            <SettingRow
                id="st-next-step"
                name="Next step suggester"
                :lines="next_step_lines"
                :open="open === 'next-step'"
                @toggle="toggle('next-step')"
            >
                <template #readout>
                    <span v-if="next_step.missing" class="fui-count" :title="MISSING_TIP">NOT ON THIS BRIDGE</span>
                    <span v-else-if="next_step.data" class="fui-count" :title="next_step_cost">{{ next_step.data.model ?? 'OLLAMA' }}</span>
                </template>
                <SettingChoice
                    v-if="next_step.data"
                    name="st-next-step"
                    label="Next step suggester"
                    data-setting="next_step"
                    :options="MODE_OPTIONS"
                    :value="next_step.data.mode"
                    :disabled="next_step.saving"
                    @set="set_mode"
                />
                <template v-if="next_step.problem" #under
                    ><span class="sd-cell__problem" role="alert">{{ next_step.problem }}</span></template
                >
            </SettingRow>

            <SettingRow id="st-notify" name="Phone pushes" :lines="notify_lines" :open="open === 'notify'" @toggle="toggle('notify')">
                <template #readout>
                    <span v-if="notify.missing" class="fui-count" :title="MISSING_TIP">NOT ON THIS BRIDGE</span>
                    <span
                        v-else-if="notify.data && !notify.data.configured"
                        class="sd-chip sd-chip--warn"
                        role="status"
                        :title="NO_TOPIC_TIP"
                        >NO TOPIC</span
                    >
                    <span v-else-if="notify_host" class="fui-count" :title="`Pushes go through the ntfy server at ${notify_host}`">{{
                        notify_host
                    }}</span>
                </template>
                <SettingSwitch
                    v-if="notify.data"
                    :on="notify.data.configured && notify.data.enabled"
                    label="Phone pushes"
                    data-setting="phone_pushes"
                    describedby="st-notify-text"
                    :disabled="!notify.data.configured || notify.saving"
                    @set="set_pushes"
                />
                <template v-if="notify.problem || (notify.data && !notify.data.configured)" #under>
                    <CopyCommand v-if="notify.data && !notify.data.configured" :command="NOTIFY_INIT_COMMAND" :title="NO_TOPIC_TIP" />
                    <span v-if="notify.problem" class="sd-cell__problem" role="alert">{{ notify.problem }}</span>
                </template>
            </SettingRow>

            <SettingRow id="st-metrics" name="Rack metrics" :lines="METRICS_LINES" :open="open === 'metrics'" @toggle="toggle('metrics')">
                <template #readout>
                    <span v-if="metrics.missing" class="fui-count" :title="MISSING_TIP">NOT ON THIS BRIDGE</span>
                    <span
                        v-else-if="metrics.data"
                        class="fui-count"
                        title="Kept in a database on this machine. Names and counts only: never a prompt, a path or terminal text."
                        >LOCAL</span
                    >
                </template>
                <SettingSwitch
                    v-if="metrics.data"
                    :on="metrics.data.enabled"
                    label="Rack metrics"
                    data-setting="rack_metrics"
                    describedby="st-metrics-text"
                    :disabled="metrics.saving"
                    @set="set_metrics"
                />
                <template v-if="metrics.problem" #under
                    ><span class="sd-cell__problem" role="alert">{{ metrics.problem }}</span></template
                >
            </SettingRow>
        </ul>
    </section>
</template>

<script setup lang="ts">
/**
 * FEATURES › Bridge · Optional tools: the next step suggester, the phone pushes and the rack metrics. The
 * routes and what each reply carries: owned by `optional-parts-client.ts` — see the note there.
 *
 * Each part is one row (`SettingRow.vue` owns the row and where its sentences go): its name, a
 * readout of what it runs on, its control. Each row stands alone: a part this bridge lacks says
 * so on its own row and leaves the other two working. A switch moves when the bridge answers,
 * never before.
 *
 * THE PUSH TOPIC IS THE ONE COMMAND LEFT ON THE PAGE. The bridge takes no topic over HTTP
 * (`optional-parts-client.ts` `NOTIFY_INIT_COMMAND` owns why), so a rack with none shows the
 * command under the row, with a COPY, and the switch waits for it.
 */
import './settings-dense.css';

import { computed, reactive, ref } from 'vue';

import CopyCommand from './CopyCommand.vue';
import SettingChoice from './SettingChoice.vue';
import SettingRow from './SettingRow.vue';
import SettingSwitch from './SettingSwitch.vue';
import { down_after, type BridgeResult } from './bridge-call.ts';
import type { DetailLine } from './feature-rows.ts';
import {
    NEXT_STEP_MODES,
    NEXT_STEP_MODE_NOTES,
    NOTIFY_INIT_COMMAND,
    fetch_next_step,
    fetch_notify,
    fetch_rack_metrics,
    set_next_step_mode,
    set_notify,
    set_rack_metrics,
    type NextStepPart,
    type NextStepSwitch,
    type NotifyPart,
    type RackMetricsPart,
} from './optional-parts-client.ts';
import { use_reload } from './page-bridge.ts';

interface Part<T> {
    data: T | null;
    /** Why the last read or press did not take, in the bridge's words. Never "the bridge is down": the banner says that. */
    problem: string | null;
    /** The running bridge has no such route: the row says so in place of a control. */
    missing: boolean;
    saving: boolean;
}
const empty = <T,>(): Part<T> => ({ data: null, problem: null, missing: false, saving: false });

const next_step = reactive(empty<NextStepPart>());
const notify = reactive(empty<NotifyPart>());
const metrics = reactive(empty<RackMetricsPart>());

const MODE_OPTIONS = NEXT_STEP_MODES.map((mode) => ({ value: mode, label: mode.toUpperCase(), title: NEXT_STEP_MODE_NOTES[mode] }));
const MISSING_TIP = 'The running bridge does not have this part.';
/** Why the switch waits, twice: plain for a title, and with the command marked for the row's detail. */
function no_topic_words(command: string): string {
    return `No topic is set, so there is nowhere to push to. Make one in a terminal: ${command}. The topic is the channel’s only secret, so the bridge takes none from a page.`;
}
const NO_TOPIC_TIP = no_topic_words(NOTIFY_INIT_COMMAND);
const METRICS_LINES: readonly DetailLine[] = [
    {
        label: '',
        text: 'Records which rows you select and how long a pane is in front, in a database on this machine, so a change to the rack can be measured.',
    },
    { label: 'Keeps', text: 'Names and counts only: never a prompt, a path or terminal text.' },
    { label: 'Off', text: 'pauses the recording and keeps what is there.' },
];

/** The one row whose sentences are open. */
const open = ref<string | null>(null);
function toggle(key: string): void {
    open.value = open.value === key ? null : key;
}

const next_step_cost = computed(() => {
    const model = next_step.data?.model;
    return `Needs Ollama running on this machine${model ? ` (model ${model})` : ''}: every finished turn is one local model call.`;
});
const next_step_lines = computed<DetailLine[]>(() => [
    {
        label: '',
        text: 'When a turn ends, names the one rack control you would likely press next, with its reason. It never presses anything.',
    },
    { label: 'Costs', text: next_step_cost.value },
    ...(next_step.data ? [{ label: 'Now', text: NEXT_STEP_MODE_NOTES[next_step.data.mode] }] : []),
]);

const notify_lines = computed<DetailLine[]>(() => [
    {
        label: '',
        text: "A push to your phone, through ntfy, when an agent is blocked on you or this machine's disk is low. It says the session's name and how long it waited, or how much space is left, not your prompt or the agent's message. With the session namer on, that name is one to three words taken from your first prompt.",
    },
    ...(notify.data && !notify.data.configured ? [{ label: 'Waits', text: no_topic_words(`\`${NOTIFY_INIT_COMMAND}\``) }] : []),
]);
/** The ntfy server's host, as a readout: `ntfy.sh`. */
const notify_host = computed(() => {
    try {
        return notify.data?.server ? new URL(notify.data.server).host : '';
    } catch {
        return '';
    }
});

/** One result into its row. The last good answer stays on screen under a failed re-read. */
function take<T>(part: Part<T>, result: BridgeResult<T>): void {
    part.missing = !result.ok && result.kind === 'missing';
    if (result.ok) {
        part.data = result.data;
        part.problem = null;
    } else {
        part.problem = result.kind === 'unreachable' || result.kind === 'missing' ? null : result.error;
    }
}

let generation = 0;

async function load(): Promise<void> {
    const mine = ++generation;
    const [step, pushes, recorded] = await Promise.all([fetch_next_step(), fetch_notify(), fetch_rack_metrics()]);
    if (mine !== generation) return;
    // One slow route is not a down bridge: the page hears "down" only when none of the three answered.
    const results: Array<BridgeResult<unknown>> = [step, pushes, recorded];
    bridge.note(results.find((result) => down_after(result) === null) ?? step);
    take(next_step, step);
    take(notify, pushes);
    take(metrics, recorded);
}

const bridge = use_reload(() => void load());

/** One press: hold the row's control, write, and draw what the bridge answered. */
async function press<T>(part: Part<T>, write: () => Promise<BridgeResult<T>>): Promise<void> {
    part.saving = true;
    generation += 1; // a read already out describes the part before this press
    const result = bridge.note(await write());
    part.saving = false;
    take(part, result);
}

function set_mode(mode: NextStepSwitch): void {
    // The reply names the mode alone, so the model shown beside it is kept from the last read.
    void press(next_step, async () => {
        const result = await set_next_step_mode(mode);
        return result.ok ? { ok: true, data: { ...next_step.data, mode: result.data.mode } } : result;
    });
}

function set_pushes(enabled: boolean): void {
    void press(notify, () => set_notify(enabled));
}

function set_metrics(enabled: boolean): void {
    void press(metrics, () => set_rack_metrics(enabled));
}
</script>
