<script setup lang="ts">
/**
 * One device in DEVICES. Its name line is the one control that opens it. Folded, a device is that line and its meters;
 * open, also what it runs (PROCESSES), what its CPU and memory go to, LEASE and TESTS.
 *
 * What a folded line still says (the busiest job, a readout that needs a look), and every other string here: owned by
 * `device-readout.ts` — see the note there. Which devices are open is the rack's to remember.
 *
 * A rented machine's row adds one line (`DeviceCloudLine.vue`), open or folded. While it is off that line is the row.
 */
import { computed } from 'vue';
import type { DeviceRow } from '../engine/terminal/device-readout.ts';
import type { CloudVerb } from '@tldrack/schemas/cloud-host.ts';
import DeviceCauses from './DeviceCauses.vue';
import DeviceCloudLine from './DeviceCloudLine.vue';

const props = defineProps<{ device: DeviceRow; open: boolean; expanded_jobs: ReadonlySet<string>; disabled?: boolean }>();
const emit = defineEmits<{ toggle: []; toggle_job: [key: string]; cloud: [verb: CloudVerb] }>();

/** A device that reports nothing past its meters has nothing to open, whatever was remembered for it. */
const opened = computed(() => props.open && props.device.folded !== null);
/** What the folded line says; an open device says it in full below. */
const folded = computed(() => (opened.value ? null : props.device.folded));
const spoken = computed(() =>
    [
        props.device.label,
        props.device.status,
        folded.value?.busiest?.title,
        ...(folded.value?.marks ?? []).map((mark) => `${mark.label}: ${mark.title}`),
    ]
        .filter(Boolean)
        .join('. ')
);
const lines = computed(() =>
    [
        { kind: 'LEASE', line: props.device.lease },
        { kind: 'TESTS', line: props.device.test_gate },
    ].flatMap(({ kind, line }) => (line ? [{ kind, ...line }] : []))
);
</script>

<template>
    <li :class="['device', `device--${device.tone}`]" :title="device.title" :aria-label="device.title">
        <component
            v-if="device.cloud?.state !== 'off'"
            :is="device.folded ? 'button' : 'div'"
            class="device__name"
            v-bind="device.folded ? { type: 'button', 'aria-expanded': opened, 'aria-label': spoken } : {}"
            @click="device.folded && emit('toggle')"
        >
            <span class="device__chev" aria-hidden="true">{{ device.folded ? (opened ? '▾' : '▸') : '' }}</span>
            <i class="device__dot" aria-hidden="true" />
            <span class="device__label">{{ device.label }}</span>
            <span v-if="device.status" class="device__status">{{ device.status }}</span>
            <span v-if="folded?.busiest" class="device__busiest" :title="folded.busiest.title">{{ folded.busiest.text }}</span>
            <span v-for="mark in folded?.marks" :key="mark.label" class="device__mark" :title="mark.title">! {{ mark.label }}</span>
        </component>
        <DeviceCloudLine
            v-if="device.cloud"
            :label="device.cloud.state === 'off' ? device.label : null"
            :cloud="device.cloud"
            :disabled="disabled"
            @press="(verb) => emit('cloud', verb)"
        />
        <template v-for="meter in device.meters" :key="meter.label">
            <span class="device__kind">{{ meter.label }}</span>
            <span class="device__value">{{ meter.text }}</span>
            <span :class="['device__pct', { 'device__pct--warn': meter.warn, 'device__pct--bad': meter.bad }]">{{
                meter.pct_text ?? (meter.pct === null ? '—' : `${meter.pct}%`)
            }}</span>
            <span
                :class="['fui-meter', 'device__meter', { 'fui-meter--warn': meter.warn, 'fui-meter--bad': meter.bad }]"
                aria-hidden="true"
            >
                <i class="fui-meter__fill" :style="{ width: `${meter.pct ?? 0}%` }" />
            </span>
            <!-- Always a cell, empty without a readout: the grid places a meter's cells by count. -->
            <span :class="['device__side', { 'device__side--warn': meter.side?.warn, 'device__side--bad': meter.side?.bad }]">
                <template v-if="meter.side"
                    ><span class="device__kind">{{ meter.side.label }}</span> {{ meter.side.text }}</template
                >
            </span>
        </template>
        <template v-if="opened">
            <template v-if="device.jobs">
                <p class="device__line" :title="device.jobs.title" :aria-label="device.jobs.title">
                    <span class="device__line-kind">PROCESSES</span>
                    <span
                        v-if="!device.jobs.rows.length"
                        :class="['device__line-text', { 'device__line-text--warn': device.jobs.failed }]"
                        >{{ device.jobs.summary }}</span
                    >
                </p>
                <ul v-if="device.jobs.rows.length" class="device__jobs">
                    <li v-for="job in device.jobs.rows" :key="job.key" :class="['job', `job--${job.tone}`]">
                        <button
                            type="button"
                            class="job__head"
                            :aria-expanded="expanded_jobs.has(job.key)"
                            :title="job.title"
                            :aria-label="job.title"
                            @click="emit('toggle_job', job.key)"
                        >
                            <span class="job__status">{{ job.status }}</span>
                            <span class="job__label">{{ job.label }}</span>
                            <span class="job__text">{{ job.text }}</span>
                            <span class="job__chev" aria-hidden="true">{{ expanded_jobs.has(job.key) ? '▾' : '▸' }}</span>
                        </button>
                        <ul v-if="expanded_jobs.has(job.key)" class="job__groups">
                            <li
                                v-for="group in job.groups"
                                :key="group.key"
                                :class="{ 'job__group--held': group.held }"
                                :title="group.title"
                                :aria-label="group.title"
                            >
                                <span class="job__group-name">{{ group.name }}</span>
                                <span>{{ group.text }}</span>
                            </li>
                        </ul>
                    </li>
                    <li v-if="device.jobs.more" class="device__memory-more">+{{ device.jobs.more }} MORE</li>
                </ul>
            </template>
            <DeviceCauses v-if="device.causes" :causes="device.causes" />
            <ul v-if="device.memory" class="device__memory" aria-label="Memory by agent">
                <li v-for="row in device.memory.rows" :key="row.key" :title="row.title" :aria-label="row.title">
                    <span class="device__memory-name">{{ row.label }}</span>
                    <span>{{ row.text }}</span>
                </li>
                <li v-if="device.memory.more" class="device__memory-more">+{{ device.memory.more }} MORE</li>
                <li
                    v-if="device.memory.orphans"
                    class="device__memory-orphans"
                    :title="device.memory.orphans.title"
                    :aria-label="device.memory.orphans.title"
                >
                    <span>ORPHANS</span>
                    <span>{{ device.memory.orphans.text }}</span>
                </li>
            </ul>
            <p v-for="line in lines" :key="line.kind" class="device__line" :title="line.title" :aria-label="line.title">
                <span class="device__line-kind">{{ line.kind }}</span>
                <span :class="['device__line-text', { 'device__line-text--warn': line.warn }]">{{ line.summary }}</span>
            </p>
        </template>
    </li>
</template>

<style scoped>
/* The name line, then CPU/RAM | value | % | meter | GPU/SWAP — one row per meter. The last cell is the row's
   second readout (`device-readout.ts` `DeviceSide`): it takes its text's width, the bar gives way. */
.device {
    display: grid;
    grid-template-columns: auto auto auto minmax(28px, 1fr) auto;
    column-gap: 8px;
    row-gap: 2px;
    align-items: center;
    font-size: 12.5px;
    font-variant-numeric: tabular-nums;
}
/* The name line, on the row's whole width: the button that opens the device, or plain where there is nothing to open. */
.device__name {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    min-height: 24px;
    padding: 0;
    border: 0;
    background: transparent;
    color: inherit;
    font: inherit;
    text-align: left;
}
button.device__name {
    cursor: pointer;
}
.device__chev {
    flex: 0 0 1em;
    color: var(--color-accent-green, #93ffd4);
    opacity: 0.65;
}
button.device__name:hover .device__chev,
button.device__name:focus-visible .device__chev {
    opacity: 1;
}
/* What a folded device says (`device-readout.ts` `DeviceFolded`), at the line's end. The job's name gives way first. */
.device__busiest {
    flex: 0 1000 auto;
    min-width: 0;
    margin-left: auto;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 11.5px;
    letter-spacing: 0.04em;
    opacity: 0.8;
}
.device__mark {
    flex: 0 0 auto;
    color: #f8c146;
    font-size: 11px;
    letter-spacing: 0.06em;
}
.device__label + .device__mark,
.device__status + .device__mark {
    margin-left: auto;
}
.device__label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    letter-spacing: 0.04em;
}
.device__dot {
    flex: 0 0 auto;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--color-accent-green, #93ffd4);
}
.device--wait .device__dot {
    background: rgba(244, 247, 255, 0.35);
}
.device--bad .device__dot {
    background: #ff7b72;
}
.device--wait .device__value,
.device--wait .device__pct,
.device--wait .device__meter {
    opacity: 0.5;
}
.device__status {
    font-size: 11px;
    letter-spacing: 0.06em;
    opacity: 0.6;
}
.device--bad .device__status {
    color: #ff7b72;
    opacity: 0.9;
}
.device__kind {
    font-size: 11px;
    letter-spacing: 0.06em;
    opacity: 0.55;
}
.device__value {
    text-align: right;
    white-space: nowrap;
}
.device__pct {
    text-align: right;
    min-width: 3.2em;
    opacity: 0.8;
}
.device__pct--warn {
    color: #f8c146;
    opacity: 1;
}
.device__meter {
    height: 3px;
}
.device__side {
    text-align: right;
    white-space: nowrap;
    font-size: 11.5px;
    opacity: 0.8;
}
.device__side--warn {
    color: #f8c146;
    opacity: 1;
}
/* A disk's second step, after the amber every meter has: after the `--warn` rules, so it wins where both are set. */
.device__pct--bad,
.device__side--bad {
    color: var(--fui-bad, #ff7b72);
    opacity: 1;
}
.device--wait .device__side {
    opacity: 0.5;
}
/* Who holds that memory: a ranking under the meters, on the row's whole width. */
.device__memory {
    grid-column: 1 / -1;
    list-style: none;
    margin: 2px 0 0;
    padding: 0 0 0 13px;
    display: flex;
    flex-direction: column;
    gap: 1px;
    font-size: 11.5px;
    opacity: 0.8;
}
.device__memory li {
    display: flex;
    justify-content: space-between;
    gap: 8px;
}
.device__memory-name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.device__memory-more {
    opacity: 0.6;
    letter-spacing: 0.06em;
}
.device__memory-orphans {
    color: #f8c146;
    letter-spacing: 0.04em;
}
.device__line-kind {
    letter-spacing: 0.06em;
    opacity: 0.55;
}
.device__line-text {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.device__line-text--warn {
    color: #f8c146;
    letter-spacing: 0.04em;
}
/* PROCESSES, LEASE and TESTS: a readout, not a control. Amber when it needs a look. */
.device__line {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    gap: 6px;
    margin: 0;
    min-height: 22px;
    padding: 0 0 0 13px;
    font-size: 11.5px;
    opacity: 0.8;
}
/* What a compute host runs: a row per job, each opening to its processes. Running wears the rack's green, held the
   amber every wait wears, idle stays quiet. */
.device__jobs {
    grid-column: 1 / -1;
    list-style: none;
    margin: 0;
    padding: 0 0 0 13px;
    display: flex;
    flex-direction: column;
    font-size: 11.5px;
}
.job__head {
    display: grid;
    grid-template-columns: 7ch minmax(0, 1fr) auto 1em;
    align-items: center;
    gap: 6px;
    width: 100%;
    min-height: 28px;
    padding: 0;
    border: 0;
    background: transparent;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.job__label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    letter-spacing: 0.04em;
}
.job__text {
    white-space: nowrap;
    opacity: 0.8;
}
.job__chev {
    opacity: 0.45;
}
.job__head:hover .job__chev,
.job__head:focus-visible .job__chev {
    opacity: 1;
}
.job--run .job__status {
    color: var(--color-accent-green, #93ffd4);
}
.job--held {
    color: #f8c146;
}
.job--idle .job__head,
.job--other .job__head {
    opacity: 0.6;
}
.job__groups {
    list-style: none;
    margin: 0 0 4px;
    padding: 0 0 0 calc(7ch + 6px);
    display: flex;
    flex-direction: column;
    gap: 1px;
    opacity: 0.8;
}
.job__groups li {
    display: flex;
    justify-content: space-between;
    gap: 8px;
}
.job__group-name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.job__group--held {
    color: #f8c146;
}
@media (pointer: coarse) {
    button.device__name,
    .job__head {
        min-height: 44px;
    }
}
</style>
