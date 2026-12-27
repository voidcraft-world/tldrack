<script setup lang="ts">
/**
 * SCRIPT RUNS, under the rack's session list beside MEMORY: what each `tldrack run` script is doing, live. Folded, the
 * head is a readout (running, runs this hour, the share of bytes kept out of the agents' context); open, one row per
 * run, running first, and an opened row draws its run as a timeline (`ScriptRunTimeline.vue`). Drawn only while the
 * operator has the runner on. When it reads, and why a late answer is dropped: owned by `script-runs-client.ts` —
 * see the note there. What each row says: owned by `script-run-timeline.ts`.
 *
 * EVERY NAME IS TEXT. A session name, a script's file name and an error are interpolated, never bound as HTML.
 */
import './rack-panel-action.css';
import { computed, defineAsyncComponent, onBeforeUnmount, ref, watch } from 'vue';

import { display_state_color_css } from '../config/terminal-status-flags.ts';
import SectionHead from './SectionHead.vue';
// Types only: owned by `script-runs-client.ts` — see OFF THE FIRST PAINT there.
import type { ScriptRunsView } from './script-runs-client.ts';
import {
    bridge_now_s,
    bytes_text,
    call_age_ms,
    call_text,
    current_call_text,
    deadline_fraction,
    format_ms,
    run_elapsed_s,
    run_state,
    script_name,
    state_look,
    type ScriptRunContext,
    type ScriptRunEvents,
} from './script-run-timeline.ts';

// The open row's timeline is drawn only once a row is opened: its own chunk.
const ScriptRunTimeline = defineAsyncComponent(() => import('./ScriptRunTimeline.vue'));

const props = defineProps<
    ScriptRunContext & {
        runs: ScriptRunsView;
        /** Drawn on a page of its own, always open: owned by `SectionHead.vue` — see the note there. */
        always_open?: boolean;
    }
>();
const emit = defineEmits<ScriptRunEvents>();

/** The rack rows' own hues for these meanings (`config/terminal-status-flags.ts`). */
const RACK_HUES = { busy: display_state_color_css('busy'), done: display_state_color_css('done') };

// A page clock that moves only while something running is on screen: the elapsed figure, the current call's age and
// the deadline meter. It asks the bridge nothing; the client's reads keep the facts fresh.
const now_ms = ref(Date.now());
let clock: ReturnType<typeof setInterval> | null = null;
const live = computed(() => props.runs.open && props.runs.runs.some((run) => run.outcome === null));
watch(
    live,
    (on) => {
        if (on && clock === null) {
            now_ms.value = Date.now();
            clock = setInterval(() => (now_ms.value = Date.now()), 1000);
        } else if (!on && clock !== null) {
            clearInterval(clock);
            clock = null;
        }
    },
    { immediate: true }
);
onBeforeUnmount(() => {
    if (clock !== null) clearInterval(clock);
});
// A new payload is news: read the clock with it, so a folded head's "this hour" is never a stale minute behind.
watch(
    () => props.runs,
    () => (now_ms.value = Date.now())
);

const now_s = computed(() => bridge_now_s(now_ms.value, props.runs.clock_offset_s));

function session_label(name: string): string {
    return props.labels[name] ?? name;
}

const head = computed(() => {
    const head = props.runs.head;
    const share = head.kept_share === null ? null : Math.round(head.kept_share * 100);
    return {
        ...head,
        empty: head.total === 0,
        share,
        share_title:
            share === null
                ? 'No finished run has reported both byte figures yet'
                : `Across the ${head.total} runs in the ring: ${bytes_text(head.kept_bytes)} stayed in the scripts, ` +
                  `${bytes_text(head.context_bytes)} entered the agents' context (${share}% kept out)`,
    };
});

const rows = computed(() =>
    props.runs.runs.map((run) => {
        const state = run_state(run);
        const look = state_look(state, RACK_HUES);
        const name = script_name(run);
        const totals = run.trace?.totals ?? null;
        const elapsed_ms = run_elapsed_s(run, now_s.value) * 1000;
        const current = state === 'running' ? (run.trace?.current ?? null) : null;
        const died = run.trace?.died_in ?? null;
        return {
            id: run.id,
            session: run.session,
            label: session_label(run.session),
            selectable: run.session in props.labels,
            name,
            state,
            look,
            took: format_ms(elapsed_ms),
            calls: totals ? `${totals.calls}` : '—',
            errors: totals?.errors ?? 0,
            kept: bytes_text(totals?.intermediate_bytes ?? null),
            context: bytes_text(run.context_bytes),
            current: current ? call_text(current) : '',
            current_age: current ? format_ms(call_age_ms(current, now_s.value) ?? 0) : '',
            current_title: current ? current_call_text(current, now_s.value) : '',
            fraction: state === 'running' ? deadline_fraction(run, now_s.value) : 0,
            limit: run.timeout_s,
            died: died && state !== 'ok' && state !== 'running' ? `${died.group}.${died.verb}` : '',
            open: props.runs.row?.id === run.id,
            title:
                `${run.id} · ${name}${run.script_path ? ` (${run.script_path})` : ''} · ${look.word} · ` +
                `started ${new Date(run.started_at * 1000).toLocaleString()} · limit ${run.timeout_s} s` +
                (totals ? ` · ${totals.calls} calls, ${totals.errors} failed` : ' · no trace reported'),
        };
    })
);

/** An open row whose run has left the rows drawn (paged past, or out of the ring) still draws under the list. */
const orphan_row = computed(() => {
    const row = props.runs.row;
    return row && !props.runs.runs.some((run) => run.id === row.id) ? row : null;
});

function toggle_row(id: string): void {
    emit('act', props.runs.row?.id === id ? 'row-close' : `row:${id}`);
}
</script>

<template>
    <!-- The busy hue rides a custom property, not CSS `v-bind()`: that would add Vue's `useCssVars` to the runtime
         chunk every page loads first (`scripts/bundle_size.py`). -->
    <section class="script-runs" :style="{ '--run-busy': RACK_HUES.busy }" @click.stop @contextmenu.stop>
        <SectionHead
            class="script-runs__head"
            :data-running="head.running ? '' : undefined"
            name="SCRIPT RUNS"
            :open="runs.open"
            :disabled="disabled"
            :title="runs.open ? 'Hide script runs (stops reading their traces)' : 'Show what each rack script is doing'"
            :always_open="always_open"
            @toggle="emit('act', runs.open ? 'close' : 'open')"
        >
            <span class="script-runs__title">
                SCRIPT RUNS
                <span
                    class="fui-tag fui-tag--warn script-runs__tag"
                    title="The script runner is on trial: off by default, and this view may change"
                    >EXP</span
                >
            </span>
            <span v-if="head.empty" class="script-runs__readout script-runs__readout--dim">no runs yet</span>
            <span v-else class="script-runs__readout">
                <span
                    v-if="head.running"
                    class="script-runs__running"
                    :style="{ color: RACK_HUES.busy }"
                    :title="`${head.running} running now`"
                    >▶ {{ head.running }}</span
                >
                <span :title="`${head.last_hour} started in the last hour, of ${head.total} in the ring`">{{ head.last_hour }}/h</span>
                <span v-if="head.share !== null" class="script-runs__share" :title="head.share_title">
                    <span class="fui-meter script-runs__share-meter" aria-hidden="true"
                        ><i class="fui-meter__fill" :style="{ width: `${head.share}%` }"
                    /></span>
                    {{ head.share }}%
                </span>
            </span>
        </SectionHead>
        <template v-if="runs.open">
            <p v-if="runs.status === 'loading'" class="script-runs__note">reading…</p>
            <p v-else-if="runs.status === 'failed'" class="script-runs__note script-runs__note--bad" role="status">
                Could not read the runs: {{ runs.error }}. Trying again.
            </p>
            <p v-if="runs.status !== 'loading' && !rows.length" class="script-runs__note">No script has run since the bridge started.</p>
            <ul v-if="rows.length" class="script-runs__list">
                <li v-for="row in rows" :key="row.id" class="run" :data-state="row.state" :data-open="row.open || undefined">
                    <span class="run__mark" :style="{ color: row.look.hue }" :title="row.look.word" :aria-label="row.look.word">{{
                        row.look.mark
                    }}</span>
                    <button
                        v-if="row.selectable"
                        type="button"
                        class="run__session"
                        :disabled="disabled"
                        :title="`Open ${row.label} on the rack`"
                        @click="emit('select', row.session)"
                    >
                        {{ row.label }}
                    </button>
                    <span v-else class="run__session run__session--gone" :title="`${row.session} is not on the rack now`">{{
                        row.label
                    }}</span>
                    <button
                        type="button"
                        class="run__open"
                        :aria-expanded="row.open"
                        :disabled="disabled"
                        :title="row.title"
                        @click="toggle_row(row.id)"
                    >
                        <span class="run__name">{{ row.name }}</span>
                        <span class="run__took">{{ row.took }}</span>
                        <span class="run__calls" :title="`${row.calls} rack calls${row.errors ? `, ${row.errors} failed` : ''}`">
                            ⇄{{ row.calls }}<b v-if="row.errors" class="run__errors">✕{{ row.errors }}</b>
                        </span>
                        <span
                            class="run__bytes"
                            title="Bytes the rack calls returned into the script → bytes the run put in the agent's context"
                        >
                            {{ row.kept }} → {{ row.context }}
                        </span>
                    </button>
                    <span
                        v-if="row.current"
                        class="run__now"
                        :title="`Inside ${row.current_title} now · ${row.took} of its ${row.limit} s limit`"
                    >
                        <span class="run__current">{{ row.current }}</span>
                        <span class="run__age">{{ row.current_age }}</span>
                        <span
                            class="fui-meter run__deadline"
                            :class="{ 'fui-meter--warn': row.fraction >= 0.8 }"
                            role="progressbar"
                            aria-label="Elapsed against the deadline"
                            aria-valuemin="0"
                            aria-valuemax="100"
                            :aria-valuenow="Math.round(row.fraction * 100)"
                        >
                            <i class="fui-meter__fill" :style="{ width: `${row.fraction * 100}%` }" />
                        </span>
                    </span>
                    <span
                        v-else-if="row.died"
                        class="run__now run__died"
                        :style="{ color: row.look.hue }"
                        :title="`The run ended inside ${row.died}`"
                        >✕ in {{ row.died }}</span
                    >
                    <ScriptRunTimeline
                        v-if="row.open && runs.row"
                        class="run__detail"
                        :detail="runs.row"
                        :now_s="now_s"
                        :labels="labels"
                        :memory_drawn="memory_drawn"
                        :disabled="disabled"
                        @act="(value) => emit('act', value)"
                        @select="(session) => emit('select', session)"
                        @open_key="(key) => emit('open_key', key)"
                    />
                </li>
            </ul>
            <ScriptRunTimeline
                v-if="orphan_row"
                class="run__detail"
                :detail="orphan_row"
                :now_s="now_s"
                :labels="labels"
                :memory_drawn="memory_drawn"
                :disabled="disabled"
                @act="(value) => emit('act', value)"
                @select="(session) => emit('select', session)"
                @open_key="(key) => emit('open_key', key)"
            />
            <p v-if="runs.unreadable" class="script-runs__note">{{ runs.unreadable }} runs this page cannot read are left out.</p>
            <button
                v-if="runs.more"
                type="button"
                class="script-runs__more rack-panel-action"
                :disabled="disabled"
                title="Draw the next, older runs"
                @click="emit('act', 'more')"
            >
                +{{ runs.more }} MORE
            </button>
        </template>
    </section>
</template>

<style scoped>
/* Its limit and its scroll are the band's: owned by `section-band.ts` — see the note there. Sized by the
   space it is given, so the timeline and its TOUCHED column reflow on a phone and in a narrow rack alike. */
.script-runs {
    display: flex;
    flex-direction: column;
    gap: 4px;
    /* Its top rule and the head's bottom rule: owned by AgentRackComponent.vue — see ONE RULE PER BOUNDARY there. */
    container-type: inline-size;
}
/* `.script-runs__head`'s look: owned by AgentRackComponent.vue — see the DEVICES head there. Opaque so rows scroll
   under it; the child combinator outranks that shared rule whichever stylesheet loads last. While a script runs, the
   head wears the busy hue's left edge, so a folded section still says "something is going". */
.script-runs > .script-runs__head {
    position: sticky;
    top: 0;
    z-index: 1;
    flex: 0 0 auto;
    gap: 8px;
    background: var(--rack-surface);
}
/* An inset edge, not a border: the label keeps MEMORY's alignment. */
.script-runs > .script-runs__head[data-running] {
    box-shadow: inset 2px 0 0 var(--run-busy);
}
.script-runs__title {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    flex: 0 0 auto;
}
.script-runs__tag {
    font-size: 9px;
    padding: 0 4px;
    line-height: 1.5;
}
.script-runs__readout {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    margin-left: auto;
    overflow: hidden;
    white-space: nowrap;
    font-variant-numeric: tabular-nums;
    letter-spacing: 0.04em;
    text-transform: none;
}
.script-runs__readout--dim {
    opacity: 0.55;
    text-transform: none;
    letter-spacing: 0;
}
.script-runs__running {
    font-weight: 700;
}
.script-runs__share {
    display: inline-flex;
    align-items: center;
    gap: 4px;
}
.script-runs__share-meter {
    width: 36px;
    height: 6px;
    --fui-meter-color: var(--color-accent-green, #93ffd4);
}
.script-runs__note {
    margin: 0;
    padding: 0 6px;
    font-size: 11.5px;
    opacity: 0.6;
}
.script-runs__note--bad {
    color: var(--fui-bad, #ff7b72);
    opacity: 1;
}
.script-runs__list {
    list-style: none;
    margin: 0;
    padding: 0 6px;
    display: flex;
    flex-direction: column;
    gap: 2px;
}
.script-runs__more {
    align-self: flex-start;
    margin: 0 6px 4px;
}

/* One run: mark | session | the rest, which opens the row. A running row's current call and deadline meter take the
   line under it; an opened row's timeline the whole width after that. */
.run {
    display: grid;
    grid-template-columns: 14px minmax(48px, max-content) minmax(0, 1fr);
    align-items: center;
    gap: 0 6px;
    font-size: 12px;
    font-variant-numeric: tabular-nums;
}
/* The rule parts an open run from the next; the last has none to part (ONE RULE PER BOUNDARY, AgentRackComponent.vue). */
.run[data-open] {
    padding-bottom: 4px;
}
.run[data-open]:not(:last-child) {
    border-bottom: 1px solid var(--rack-raised);
}
.run__mark {
    text-align: center;
    font-weight: 700;
}
.run[data-state='running'] .run__mark {
    animation: run-beat 1.2s steps(2, jump-none) infinite;
}
html.fui-motion-off .run[data-state='running'] .run__mark {
    animation: none;
}
@keyframes run-beat {
    50% {
        opacity: 0.35;
    }
}
.run__session {
    max-width: 14ch;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    padding: 0;
    background: transparent;
    border: 0;
    color: var(--rack-text);
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.run__session:hover:not(:disabled),
.run__session:focus-visible {
    text-decoration: underline;
}
.run__session--gone {
    cursor: default;
    opacity: 0.6;
}
.run__open {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto auto auto;
    align-items: center;
    gap: 0 8px;
    min-width: 0;
    padding: 1px 0;
    background: transparent;
    border: 0;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.run__open:hover:not(:disabled) .run__name,
.run__open[aria-expanded='true'] .run__name {
    color: var(--rack-text);
}
.run__name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--rack-muted);
    font-family: var(--fui-mono);
    font-size: 11.5px;
}
.run__took,
.run__calls,
.run__bytes {
    white-space: nowrap;
    font-size: 11.5px;
    opacity: 0.75;
}
.run__errors {
    margin-left: 3px;
    color: var(--fui-bad, #ff7b72);
    font-weight: 600;
}
.run__now {
    grid-column: 2 / -1;
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto minmax(36px, 18%);
    align-items: center;
    gap: 0 8px;
    font-size: 11.5px;
}
.run__current {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-family: var(--fui-mono);
    color: var(--run-busy);
}
.run__age {
    white-space: nowrap;
    color: var(--run-busy);
    font-variant-numeric: tabular-nums;
}
.run__deadline {
    height: 6px;
    --fui-meter-color: var(--run-busy);
}
.run__deadline.fui-meter--warn {
    --fui-meter-color: var(--fui-warn, #f8c146);
}
.run__died {
    display: block;
    font-family: var(--fui-mono);
}
.run__detail {
    grid-column: 1 / -1;
    margin-top: 4px;
}

/* A narrow rack (a phone, or a slim side column): the figures drop under the script's name, so nothing is clipped. */
@container (max-width: 340px) {
    .run__open {
        grid-template-columns: minmax(0, 1fr) auto;
    }
    .run__calls,
    .run__bytes {
        grid-row: 2;
    }
    .run__calls {
        grid-column: 1;
        justify-self: start;
    }
}
@media (pointer: coarse) {
    .run__session,
    .run__open {
        min-height: 32px;
    }
}
</style>
