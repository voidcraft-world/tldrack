<script setup lang="ts">
/**
 * One opened SCRIPT RUNS row: the run as a timeline lane, the same calls as a dense list for exact reading, what it
 * touched, and its source on demand. The lane's maths and every word: owned by `script-run-timeline.ts` — see the
 * note there. When the trace and the source are read: owned by `script-runs-client.ts`.
 *
 * EVERY NAME IS TEXT. A target, a key, a session name and the script itself are interpolated, never bound as HTML:
 * the source is shown as the characters it is, in a `<pre>`.
 */
import './rack-panel-action.css';
import { computed, ref, watch } from 'vue';

// Types only: owned by `script-runs-client.ts` — see OFF THE FIRST PAINT there.
import type { ScriptRunDetail } from './script-runs-client.ts';
import {
    DISPLAY_GROUPS,
    GROUP_LOOK,
    bytes_text,
    call_text,
    display_group,
    event_title,
    failed,
    format_ms,
    lane_layout,
    outcome_text,
    touched,
    type DisplayGroup,
    type ScriptRunContext,
    type ScriptRunEvents,
} from './script-run-timeline.ts';

const props = defineProps<
    ScriptRunContext & {
        detail: ScriptRunDetail;
        /** The bridge's clock now, epoch seconds (`script-run-timeline.ts` § TIMES ARE THE BRIDGE'S). */
        now_s: number;
    }
>();
const emit = defineEmits<ScriptRunEvents>();

/** Track height in the lane, px. */
const TRACK_PX = 12;

/** The bar tapped last: its words show under the lane (a phone has no hover). Forgotten with the row. */
const picked = ref<number | null>(null);
watch(
    () => props.detail.id,
    () => (picked.value = null)
);

const run = computed(() => props.detail.run);
const lane = computed(() => (run.value ? lane_layout({ run: run.value, events: props.detail.events, now_s: props.now_s }) : null));
const got = computed(() => touched(props.detail.events));
const dropped = computed(() => run.value?.trace?.dropped ?? 0);
const died_seq = computed(() => run.value?.trace?.died_in?.seq ?? null);

const groups_used = computed<DisplayGroup[]>(() => {
    const seen = new Set((lane.value?.bars ?? []).map((bar) => bar.group));
    return DISPLAY_GROUPS.filter((group) => seen.has(group));
});

const figures = computed(() => {
    const totals = run.value?.trace?.totals;
    if (!run.value || !totals) return null;
    return {
        calls: totals.calls,
        errors: totals.errors,
        kept: bytes_text(totals.intermediate_bytes),
        context: bytes_text(run.value.context_bytes),
        sessions: totals.sessions,
        keys_read: totals.keys_read,
        keys_written: totals.keys_written,
    };
});

const died = computed(() => {
    const call = run.value?.trace?.died_in;
    return call ? `${call.group}.${call_text(call)}` : '';
});

const picked_text = computed(() => {
    if (picked.value === null) return '';
    return lane.value?.bars.find((bar) => bar.seq === picked.value)?.title ?? '';
});

const rows = computed(() =>
    props.detail.events.map((event) => {
        const group = display_group(event);
        return {
            seq: event.seq,
            group,
            look: GROUP_LOOK[group],
            text: call_text(event),
            at: `+${format_ms(event.start_ms)}`,
            took: format_ms(event.ms),
            bytes: bytes_text(event.bytes),
            outcome: outcome_text(event),
            failed: failed(event),
            died: event.seq === died_seq.value,
            rev: event.rev,
            title: event_title(event),
        };
    })
);

function session_label(name: string): string {
    return props.labels[name] ?? name;
}

function pick(seq: number): void {
    picked.value = picked.value === seq ? null : seq;
}
</script>

<template>
    <div class="trace" :data-status="detail.status">
        <p v-if="detail.status === 'loading'" class="trace__note">reading the trace…</p>
        <p v-else-if="detail.status === 'gone'" class="trace__note">{{ detail.error || "This run has left the bridge's ring." }}</p>
        <p v-else-if="detail.status === 'failed'" class="trace__note trace__note--bad" role="status">
            Could not read the trace: {{ detail.error }}. Trying again.
        </p>
        <p v-if="run && !run.trace" class="trace__note">This run's runner reported no trace.</p>

        <div v-if="figures" class="trace__figures">
            <span :title="`${figures.calls} rack calls in all${figures.errors ? `, ${figures.errors} did not end ok` : ''}`"
                >⇄ {{ figures.calls }}<b v-if="figures.errors" class="trace__bad"> ✕{{ figures.errors }}</b></span
            >
            <span title="Bytes the rack calls returned into the script → bytes the run put in the agent's context"
                >{{ figures.kept }} → {{ figures.context }}</span
            >
            <span :title="`${figures.sessions} sessions named in its calls`">◉ {{ figures.sessions }}</span>
            <span :title="`${figures.keys_read} memory keys read, ${figures.keys_written} written`"
                >▤ {{ figures.keys_read }}R {{ figures.keys_written }}W</span
            >
        </div>
        <p v-if="died" class="trace__died" title="The call the run was inside when it failed">✕ died in {{ died }}</p>

        <div class="trace__body">
            <div class="trace__time">
                <div v-if="lane && lane.bars.length" class="trace__legend" aria-label="Call groups">
                    <span
                        v-for="group in groups_used"
                        :key="group"
                        class="trace__key"
                        :title="GROUP_LOOK[group].word"
                        :style="{ color: GROUP_LOOK[group].hue }"
                        >{{ GROUP_LOOK[group].glyph }}</span
                    >
                    <span class="trace__key trace__key--fail" title="Did not end ok: refused, error, timeout, or cut at the run's end"
                        >✕</span
                    >
                </div>
                <div
                    v-if="lane && lane.bars.length"
                    class="trace__lane"
                    :style="{ height: `${lane.tracks * TRACK_PX + 2}px` }"
                    role="list"
                    aria-label="The run's calls over time"
                >
                    <i
                        v-for="tick in lane.ticks"
                        :key="tick.left_pct"
                        class="trace__grid"
                        :style="{ left: `${tick.left_pct}%` }"
                        aria-hidden="true"
                    />
                    <button
                        v-for="bar in lane.bars"
                        :key="bar.seq"
                        type="button"
                        role="listitem"
                        class="trace__bar"
                        :class="{
                            'trace__bar--failed': bar.failed,
                            'trace__bar--died': bar.died,
                            'trace__bar--live': bar.live,
                            'trace__bar--picked': picked === bar.seq,
                        }"
                        :style="{
                            left: `${bar.left_pct}%`,
                            width: `${bar.width_pct}%`,
                            top: `${bar.track * TRACK_PX + 1}px`,
                            '--bar-hue': GROUP_LOOK[bar.group].hue,
                        }"
                        :title="bar.title"
                        :aria-label="bar.title"
                        @click="pick(bar.seq)"
                    />
                </div>
                <div v-if="lane && lane.bars.length" class="trace__axis" aria-hidden="true">
                    <span class="trace__tick" style="left: 0">0</span>
                    <span v-for="tick in lane.ticks" :key="tick.left_pct" class="trace__tick" :style="{ left: `${tick.left_pct}%` }">{{
                        tick.label
                    }}</span>
                    <span class="trace__tick trace__tick--end">{{ format_ms(lane.span_ms) }}</span>
                </div>
                <p v-if="picked_text" class="trace__picked">{{ picked_text }}</p>
                <p v-else-if="lane && !lane.bars.length && detail.status === 'ready'" class="trace__note">No rack calls yet.</p>

                <ol v-if="rows.length" class="trace__list">
                    <li
                        v-for="row in rows"
                        :key="row.seq"
                        class="call"
                        :class="{ 'call--failed': row.failed, 'call--died': row.died, 'call--picked': picked === row.seq }"
                        :title="row.title"
                    >
                        <span class="call__glyph" :style="{ color: row.look.hue }" :title="row.look.word">{{ row.look.glyph }}</span>
                        <span class="call__text">{{ row.text }}</span>
                        <span class="call__at">{{ row.at }}</span>
                        <span class="call__took">{{ row.took }}</span>
                        <span class="call__bytes">{{ row.bytes }}</span>
                        <span class="call__outcome"
                            >{{ row.failed ? '✕' : '✓' }}<template v-if="row.rev !== undefined"> r{{ row.rev }}</template></span
                        >
                    </li>
                </ol>
                <p
                    v-if="dropped"
                    class="trace__note"
                    :title="`The trace keeps a run's first calls as events; ${dropped} more were counted in the totals and not kept`"
                >
                    +{{ dropped }} more calls
                </p>
            </div>

            <div v-if="got.sessions.length || got.keys.length" class="trace__touched">
                <div v-if="got.sessions.length" class="touched">
                    <span class="touched__head" title="Sessions its calls named">◉ SESSIONS</span>
                    <template v-for="name in got.sessions" :key="name">
                        <button
                            v-if="name in labels"
                            type="button"
                            class="touched__item touched__item--link"
                            :disabled="disabled"
                            :title="`Open ${session_label(name)} on the rack`"
                            @click="emit('select', name)"
                        >
                            {{ session_label(name) }}
                        </button>
                        <span v-else class="touched__item" :title="`${name} is not on the rack now`">{{ session_label(name) }}</span>
                    </template>
                </div>
                <div v-if="got.keys.length" class="touched">
                    <span class="touched__head" title="Shared-memory keys it read (R) and wrote (W), with the revision written"
                        >▤ KEYS</span
                    >
                    <span v-for="key in got.keys" :key="`${key.scope}:${key.key}`" class="touched__key">
                        <button
                            v-if="key.openable && memory_drawn"
                            type="button"
                            class="touched__item touched__item--link"
                            :disabled="disabled"
                            :title="`Open ${key.key} in MEMORY`"
                            @click="emit('open_key', key.key)"
                        >
                            {{ key.key }}
                        </button>
                        <span
                            v-else
                            class="touched__item"
                            :title="key.scope === 'rack' ? key.key : `${key.scope} scope: not in the rack's MEMORY section`"
                            >{{ key.key }}</span
                        >
                        <span class="touched__marks">
                            <template v-if="key.scope !== 'rack'">{{ key.scope }} · </template>
                            <template v-if="key.read">R</template><template v-if="key.written"> W r{{ key.rev }}</template
                            ><template v-if="key.deleted"> ✕del</template>
                        </span>
                    </span>
                </div>
            </div>
        </div>

        <div v-if="run && run.script_sha256" class="trace__source">
            <button
                type="button"
                class="trace__source-toggle rack-panel-action"
                :aria-expanded="detail.source.open"
                :disabled="disabled"
                :title="detail.source.open ? 'Hide the script' : 'Read the script this run ran, from its own copy on this machine'"
                @click="emit('act', detail.source.open ? 'source-close' : 'source-open')"
            >
                SOURCE {{ detail.source.open ? '▾' : '▸' }}
            </button>
            <template v-if="detail.source.open">
                <p v-if="detail.source.status === 'loading'" class="trace__note">reading…</p>
                <p v-else-if="detail.source.status === 'gone' || detail.source.status === 'failed'" class="trace__note trace__note--bad">
                    {{ detail.source.error }}
                </p>
                <pre v-if="detail.source.text !== undefined" class="trace__code">{{ detail.source.text }}</pre>
                <p v-if="detail.source.truncated" class="trace__note">Cut at 64 KB of {{ bytes_text(detail.source.bytes) }}.</p>
            </template>
        </div>
    </div>
</template>

<style scoped>
.trace {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
    font-size: 11.5px;
}
.trace__note {
    margin: 0;
    font-size: 11.5px;
    opacity: 0.6;
}
.trace__note--bad,
.trace__bad {
    color: var(--fui-bad, #ff7b72);
    opacity: 1;
}
.trace__figures {
    display: flex;
    flex-wrap: wrap;
    gap: 2px 12px;
    font-variant-numeric: tabular-nums;
    opacity: 0.85;
}
.trace__died {
    margin: 0;
    color: var(--fui-bad, #ff7b72);
    font-family: var(--fui-mono);
}

/* The lane beside what it touched; a narrow rack puts TOUCHED under the lane, which keeps its full width. */
.trace__body {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 6px 10px;
}
@container (min-width: 480px) {
    .trace__body {
        grid-template-columns: minmax(0, 1fr) minmax(110px, 32%);
    }
}
.trace__time {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
}

.trace__legend {
    display: flex;
    gap: 8px;
    font-size: 12px;
}
.trace__key {
    cursor: help;
}
.trace__key--fail {
    color: var(--fui-bad, #ff7b72);
}

.trace__lane {
    position: relative;
    border-radius: 2px;
    background: color-mix(in srgb, currentColor 6%, transparent);
    overflow: hidden;
}
.trace__grid {
    position: absolute;
    top: 0;
    bottom: 0;
    width: 1px;
    background: color-mix(in srgb, currentColor 12%, transparent);
}
.trace__bar {
    position: absolute;
    height: 10px;
    padding: 0;
    border: 0;
    border-radius: 2px;
    background: color-mix(in srgb, var(--bar-hue) 70%, transparent);
    cursor: pointer;
}
.trace__bar:hover,
.trace__bar:focus-visible,
.trace__bar--picked {
    background: var(--bar-hue);
    outline: 1px solid var(--rack-text);
    outline-offset: 0;
    z-index: 1;
}
/* A failed call is marked on the bar itself: a red edge and a red notch at its end, the group's hue kept. */
.trace__bar--failed {
    box-shadow: inset 0 0 0 1px var(--fui-bad, #ff7b72);
}
.trace__bar--failed::after {
    content: '';
    position: absolute;
    top: 0;
    right: 0;
    bottom: 0;
    width: 3px;
    min-width: 3px;
    background: var(--fui-bad, #ff7b72);
}
.trace__bar--died {
    box-shadow:
        inset 0 0 0 2px var(--fui-bad, #ff7b72),
        0 0 6px color-mix(in srgb, var(--fui-bad, #ff7b72) 60%, transparent);
}
/* The call it is inside now: marching stripes, like a meter that is working (`.fui-meter--march`). */
.trace__bar--live {
    background-image: repeating-linear-gradient(90deg, rgba(255, 255, 255, 0.28) 0 4px, transparent 4px 12px);
    background-size: 12px 100%;
    animation: trace-march 900ms steps(8, jump-none) infinite;
}
html.fui-motion-off .trace__bar--live {
    animation: none;
}
@keyframes trace-march {
    to {
        background-position: 12px 0;
    }
}

.trace__axis {
    position: relative;
    height: 12px;
    font-size: 10px;
    opacity: 0.55;
    font-variant-numeric: tabular-nums;
}
.trace__tick {
    position: absolute;
    top: 0;
    transform: translateX(-50%);
    white-space: nowrap;
}
.trace__tick[style*='left: 0'] {
    transform: none;
}
.trace__tick--end {
    right: 0;
    transform: none;
}
.trace__picked {
    margin: 0;
    font-family: var(--fui-mono);
    font-size: 11px;
    overflow-wrap: anywhere;
}

.trace__list {
    list-style: none;
    margin: 2px 0 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    max-height: 180px;
    overflow-y: auto;
}
.call {
    display: grid;
    grid-template-columns: 12px minmax(0, 1fr) auto auto auto auto;
    gap: 0 6px;
    font-family: var(--fui-mono);
    font-size: 11px;
    line-height: 1.5;
    font-variant-numeric: tabular-nums;
}
.call__text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.call__at,
.call__took,
.call__bytes {
    opacity: 0.6;
    text-align: right;
}
.call__outcome {
    min-width: 2ch;
}
.call--failed .call__outcome,
.call--failed .call__text {
    color: var(--fui-bad, #ff7b72);
}
.call--died {
    background: color-mix(in srgb, var(--fui-bad, #ff7b72) 12%, transparent);
}
.call--picked {
    background: color-mix(in srgb, currentColor 10%, transparent);
}
@container (max-width: 340px) {
    .call {
        grid-template-columns: 12px minmax(0, 1fr) auto auto;
    }
    .call__at,
    .call__bytes {
        display: none;
    }
}

.trace__touched {
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
}
.touched {
    display: flex;
    flex-direction: column;
    gap: 1px;
    min-width: 0;
}
.touched__head {
    font-size: 10px;
    letter-spacing: 0.08em;
    opacity: 0.55;
}
.touched__key {
    display: flex;
    justify-content: space-between;
    gap: 6px;
    min-width: 0;
}
.touched__item {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    padding: 0;
    background: transparent;
    border: 0;
    color: inherit;
    font: inherit;
    font-family: var(--fui-mono);
    text-align: left;
}
.touched__item--link {
    color: var(--color-accent-green, #93ffd4);
    cursor: pointer;
}
.touched__item--link:hover:not(:disabled),
.touched__item--link:focus-visible {
    text-decoration: underline;
}
.touched__marks {
    flex: 0 0 auto;
    opacity: 0.7;
    font-variant-numeric: tabular-nums;
}

.trace__source {
    display: flex;
    flex-direction: column;
    gap: 3px;
}
.trace__source-toggle {
    align-self: flex-start;
}
.trace__source-toggle[aria-expanded='true'] {
    color: var(--rack-text);
    background: var(--rack-raised);
}
.trace__code {
    margin: 0;
    padding: 4px 6px;
    max-height: 260px;
    overflow: auto;
    background: rgba(244, 247, 255, 0.05);
    border-radius: 4px;
    font-family: var(--fui-mono);
    font-size: 11px;
    white-space: pre;
    tab-size: 4;
}
@media (pointer: coarse) {
    .trace__bar {
        min-width: 8px;
    }
    .touched__item--link,
    .trace__source-toggle {
        min-height: 32px;
    }
}
</style>
