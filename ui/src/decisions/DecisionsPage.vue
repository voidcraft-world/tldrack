<script setup lang="ts">
/**
 * DECISIONS: every decision a lead has waiting on the operator, on one page, whole and at reading
 * size, with the answers the rack's card gives.
 *
 * WHY A WINDOW. The rack draws a lead's decisions on the opened row's card: one lead at a time, in a
 * pane a few hundred pixels wide. That is the right place to notice a decision and a poor place to
 * read six hundred characters and choose. Here every run with something waiting is listed (a held run
 * too: it waits for the operator's own prompt, and here it is drawn wherever its lead went), a detail
 * is never cut, and the type is a reading size on any monitor. The card is the rack's own component
 * (`agent-rack/LeadDecisionsCard.vue`, `reader`), so a verb means here exactly what it means there.
 *
 * It talks only to the bridge, whose guards are the gate. Two reads are polled (`/lead/state`, and
 * `/snapshot` for the leads' names), and a press posts the route the rack posts, with the same
 * decision secret (`agent-rack/lead-client.ts` `post_decision`): this page is one more browser page
 * of the operator's, not a new way in. Nothing is kept in the page, so a reload shows the same.
 * Which runs are listed and in what order: `decisions-model.ts`.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';

import LeadDecisionsCard from '../agent-rack/LeadDecisionsCard.vue';
import {
    decision_notice,
    fetch_lead_state,
    held_label,
    held_title,
    hold_blocks,
    post_decision,
    type DecisionRequest,
    type LeadState,
} from '../agent-rack/lead-client.ts';
import { fetch_plugin_state } from '../agent-rack/plugin-poller.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { RACK_PAGE } from '../config/pages.ts';
import { snapshot_sessions } from '../utils/snapshot-sessions.ts';
import { decision_counts, decision_groups, decisions_title, display_groups, type DecisionSessionRow } from './decisions-model.ts';

/** The rack's own cadence for `/lead/state` (`lead-client.ts` `LEAD_POLL_MS`). */
const POLL_MS = 4000;

const base_url = (path: string): string => `${bridge_origin()}${path}`;
const page = (name: string): string => new URL(name, window.location.href).href;

const lead = ref<LeadState | null>(null);
/** The clock a HELD tag's age reads: moved on every poll. */
const now_s = ref(Date.now() / 1000);
const sessions = ref<DecisionSessionRow[]>([]);
/** The first poll came back, with or without an answer: until then the page claims nothing. */
const asked = ref(false);
/** False once a poll came back empty-handed: an older bridge, or none. The last list stays, frozen. */
const reachable = ref(true);
/** A press is on its way: every answer is off until the bridge has said what it did with it. */
const sending = ref(false);
/** One line under the header: why the last press was refused, or which steps it reopened. */
const notice = ref<{ text: string; bad: boolean } | null>(null);

async function poll(): Promise<void> {
    const [next_lead, next_sessions] = await Promise.all([
        fetch_lead_state(base_url),
        fetch_plugin_state(base_url, '/snapshot', snapshot_sessions),
    ]);
    reachable.value = next_lead !== null;
    if (next_lead) lead.value = next_lead;
    if (next_sessions) sessions.value = next_sessions;
    now_s.value = Date.now() / 1000;
    asked.value = true;
}

let timer: number | null = null;
/** A window brought back to the front reads at once, not up to a poll later. */
function on_visible(): void {
    if (!document.hidden) void poll();
}
onMounted(() => {
    void poll();
    timer = window.setInterval(() => {
        if (!document.hidden) void poll();
    }, POLL_MS);
    document.addEventListener('visibilitychange', on_visible);
});
onBeforeUnmount(() => {
    if (timer !== null) window.clearInterval(timer);
    document.removeEventListener('visibilitychange', on_visible);
});

const groups = computed(() => decision_groups(lead.value, sessions.value));
const blocking_only = ref(false);
const displayed = computed(() => display_groups(groups.value, blocking_only.value));
const counts = computed(() => decision_counts(groups.value));
const frozen = computed(() => !reachable.value || sending.value);

watch(
    [groups, asked],
    () => {
        document.title = decisions_title(asked.value ? groups.value : null);
    },
    { immediate: true }
);

/** One verb, exactly as the rack sends it; then read again, so an answered decision leaves at once. */
async function decide(request: DecisionRequest): Promise<void> {
    if (frozen.value) return;
    // Looking at a file must leave the current choice and draft in place.
    const changes_decision = request.verb !== 'reveal';
    if (changes_decision) sending.value = true;
    try {
        const result = await post_decision(base_url, request);
        const text = decision_notice(result, request.verb);
        notice.value = text ? { text, bad: !result.ok } : null;
        if (changes_decision) await poll();
    } finally {
        if (changes_decision) sending.value = false;
    }
}
</script>

<template>
    <div class="nv-board decisions">
        <header class="nv-head fui-panel decisions__head">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <strong class="fui-techtext decisions__title">DECISIONS</strong>
            <span v-if="counts.waiting > 0" class="fui-tag">{{ counts.waiting }} waiting</span>
            <span
                v-if="counts.blocking > 0"
                class="fui-tag fui-tag--warn"
                title="A blocking decision keeps its steps parked until you answer"
                >{{ counts.blocking }} blocking</span
            >
            <span
                v-if="counts.held > 0"
                class="fui-tag"
                title="A held run waits for your own prompt to its coordinator. Only your words lift a hold"
                >{{ counts.held }} held</span
            >
            <span class="decisions__grow"></span>
            <label class="decisions__filter" title="Show blocking decisions and keep held runs visible">
                <input v-model="blocking_only" type="checkbox" />
                Blocking only
            </label>
            <a class="board-btn" :href="page(RACK_PAGE)" title="Back to the rack"
                ><span class="fui-corner tl"></span><span class="fui-corner br"></span>RACK</a
            >
        </header>

        <p
            v-if="notice"
            class="fui-callout decisions__line"
            :class="{ 'fui-callout--warn': notice.bad }"
            :role="notice.bad ? 'alert' : 'status'"
        >
            {{ notice.text }}
        </p>
        <p v-if="!reachable" class="fui-callout fui-callout--warn decisions__line" role="alert">
            The bridge is not answering, or it does not support coordinators.
            {{
                groups.length > 0
                    ? 'This list is the last one it sent, and its answers are off until it answers again.'
                    : 'Start it, and this page fills by itself.'
            }}
        </p>
        <p v-else-if="asked && groups.length === 0" class="decisions__empty">
            <b>Nothing waits on you.</b> When a coordinator asks for a decision, it appears here and on the coordinator's row. Its robot
            hops in the office until you answer or defer it.
        </p>

        <p v-else-if="blocking_only && counts.blocking === 0 && counts.waiting > 0" class="decisions__empty" role="status">
            No blocking decisions. Clear “Blocking only” to see all waiting decisions.
        </p>

        <main class="decisions__list">
            <section
                v-for="group in displayed"
                v-show="group.hold || group.decisions.length"
                :key="group.run.id"
                class="decisions__group"
                :aria-label="`Run ${group.run.id}`"
            >
                <p class="decisions__who">
                    <b>{{ group.lead ?? 'No coordinator session' }}</b>
                    <span
                        v-if="!group.run.lead_live"
                        class="fui-tag"
                        title="No live session leads this run: an answer is recorded, and the run takes it up when a coordinator resumes it"
                        >COORDINATOR NOT RUNNING</span
                    >
                    <!-- The operator's hold, its age and what waits behind it: owned by bridge/tldrack/lead/runs.py
                         § A HELD RUN — see the note there. Here on the run's own entry, wherever its lead went. -->
                    <span
                        v-if="group.hold"
                        :class="['fui-tag', { 'fui-tag--warn': hold_blocks(group.hold) }]"
                        role="status"
                        :title="held_title(group.hold, now_s)"
                        :aria-label="held_title(group.hold, now_s)"
                        >{{ held_label(group.hold, now_s) }}</span
                    >
                </p>
                <LeadDecisionsCard
                    reader
                    v-if="group.run.decisions.length > 0"
                    v-show="group.decisions.length > 0"
                    :run="group.run"
                    :decisions="group.decisions"
                    :frozen="frozen"
                    @decide="decide"
                />
            </section>
        </main>
    </div>
</template>

<style scoped>
/* A reading size, a little larger on a wide monitor: the one variable the card's every size is an
   `em` of (`agent-rack/LeadDecisionsCard.vue` owns the scale). */
.decisions {
    --fui-accent: rgba(157, 218, 255, 0.9);
    --canvas-card-font: clamp(16px, 13px + 0.35vw, 19px);
}
.decisions__head {
    position: relative;
}
.decisions__title {
    font-size: 0.95rem;
    color: var(--fui-text);
}
.decisions__grow {
    flex: 1 1 auto;
}
.decisions__filter {
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
    min-height: 2rem;
    font-size: 0.95rem;
    cursor: pointer;
}
.decisions__filter input {
    margin: 0;
    width: 1rem;
    height: 1rem;
    accent-color: var(--fui-accent);
}
.decisions a.board-btn {
    text-decoration: none;
}
/* One column, about eighty characters to a line: a paragraph is read, not scanned. */
.decisions__list,
.decisions__line,
.decisions__empty {
    box-sizing: border-box;
    width: min(100%, 50rem);
    margin-inline: auto;
}
.decisions__list {
    display: flex;
    flex-direction: column;
    gap: 18px;
}
.decisions__line {
    margin-block: 0;
    font-size: 1rem;
}
.decisions__empty {
    margin-block: 8px;
    font-size: 1rem;
    line-height: 1.5;
    color: var(--fui-text-dim);
}
.decisions__empty b {
    color: var(--fui-text);
}
.decisions__group {
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
}
.decisions__who {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 10px;
    margin: 0 2px;
    font-size: 1rem;
    color: var(--rack-text, #edf0f3);
    overflow-wrap: anywhere;
}
/* The card, given the room a page has. */
.decisions__group :deep(.lead) {
    gap: 0.8em;
    padding: 1em 1.15em;
    border-radius: 4px;
}
.decisions__group :deep(.lead__item + .lead__item) {
    padding-top: 0.9em;
}
</style>
