<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import type { RackSession } from '../engine/terminal/multi-terminal-layout.ts';
import { reviewable_lineage } from '../engine/terminal/rack-view.ts';
import type { ProfileInfo } from '../engine/terminal/terminal-status-logic.ts';
import { read_inspection, type Incident, type Inspection } from './diagnostics-client.ts';
import type { ReviewsCommand, ReviewsView } from './review-client.ts';
import ReviewLine from './ReviewLine.vue';

const props = defineProps<{
    origin: string;
    initial: string;
    sessions: RackSession[];
    ended: string[];
    profiles?: ProfileInfo[];
    /** Absent on a bridge without reviews, or with them off. */
    reviews?: ReviewsView;
    /** The rack is frozen. */
    disabled?: boolean;
}>();
const emit = defineEmits<{ close: []; review: [session: string]; act_review: [command: ReviewsCommand] }>();
const dialog = ref<HTMLDialogElement>();
const body = ref<HTMLElement>();
const session = ref(props.initial);
const recent = ref<string[]>([]);
const choices = computed(() => {
    const live = new Set(props.sessions.filter((row) => row.live).map((row) => row.session));
    return [...new Set([...live, ...recent.value, ...props.ended, session.value])].map((name) => ({ name, ended: !live.has(name) }));
});
const data = ref<Inspection>();
const selected = ref<Incident>();
const error = ref('');
const read_at = ref('');
const date = (at: number) => new Date(at * 1000).toLocaleString();
let active: AbortController | undefined;

/** The inspected session's own, by lineage: an ended name has none, and may be another session's by now. */
const review_lineage = computed(() => reviewable_lineage(props, session.value));
const review = computed(() => props.reviews?.recent.find(({ target }) => target.lineage === review_lineage.value) ?? null);

// Pin the inspected session until the operator chooses another, even if the rack moves its focus.
async function inspect(incident?: Incident): Promise<void> {
    active?.abort();
    const controller = new AbortController();
    active = controller;
    selected.value = incident;
    data.value = undefined;
    error.value = '';
    body.value?.scrollTo(0, 0);
    try {
        const result = await read_inspection(
            props.origin,
            incident ? { incident: incident.id } : { session: session.value },
            controller.signal
        );
        if (controller.signal.aborted) return;
        if (!incident) recent.value = result.recent_sessions ?? [];
        read_at.value = new Date().toLocaleTimeString();
        data.value = result;
    } catch (cause) {
        if (!controller.signal.aborted) error.value = cause instanceof Error ? cause.message : 'Inspection unavailable.';
    }
}
onMounted(() => {
    dialog.value?.showModal();
    void inspect();
});
onBeforeUnmount(() => {
    active?.abort();
    dialog.value?.close();
});
</script>

<template>
    <dialog ref="dialog" aria-label="Session inspector" @close="emit('close')">
        <header>
            <strong>Session inspector</strong>
            <button type="button" @click="dialog?.close()">Close ✕</button>
        </header>
        <div class="controls">
            <select v-model="session" aria-label="Session to inspect" @change="inspect()">
                <option v-for="row in choices" :key="row.name" :value="row.name">{{ row.name }}{{ row.ended ? ' (ended)' : '' }}</option>
            </select>
            <button type="button" @click="inspect()">{{ selected ? '← Session' : 'Refresh' }}</button>
        </div>
        <div ref="body" class="body" tabindex="0">
            <!-- On no inspection: a review can be reached when the session’s state cannot be read. -->
            <section v-if="reviews && !selected">
                <h2>Adversarial review</h2>
                <ReviewLine
                    v-if="review"
                    :review="review"
                    :outcome="reviews.outcome"
                    :disabled="disabled"
                    @act="(command) => emit('act_review', command)"
                />
                <button v-if="review_lineage" type="button" class="incident" :disabled="disabled" @click="emit('review', session)">
                    <span
                        >Review its pull request, branch or last turn<small>Shows what it reads, the model and the usage first</small></span
                    >
                    Open →
                </button>
                <button v-else type="button" class="incident" :disabled="disabled" @click="emit('act_review', { do: 'open' })">
                    <span>Every review<small>Reports stay there after a session ends</small></span>
                    Open →
                </button>
            </section>
            <p v-if="error" role="alert" class="warn">{{ error }}</p>
            <p v-else-if="!data" role="status">Reading session…</p>
            <template v-else>
                <section v-if="selected && data.replay" class="replay">
                    <h2>Replayed decision</h2>
                    <p>{{ selected.kind }} · {{ date(selected.at) }} · {{ data.session }}</p>
                    <dl>
                        <dt>Recorded</dt>
                        <dd>{{ data.replay.recorded }}</dd>
                        <dt>Recomputed</dt>
                        <dd>{{ data.replay.computed }}</dd>
                    </dl>
                    <strong role="status" :class="{ warn: !data.replay.match }">
                        {{ data.replay.match ? 'Decisions match' : 'Decisions differ' }}
                    </strong>
                </section>
                <section>
                    <div class="line">
                        <h2>{{ selected ? 'Recorded state' : 'Bridge state' }}</h2>
                        <small v-if="!selected">Read at {{ read_at }}</small>
                    </div>
                    <p>
                        <strong class="state">{{ data.state }}</strong> {{ data.reason }}
                    </p>
                </section>
                <section v-if="!selected && data.instructions">
                    <h2>Instruction context</h2>
                    <template v-if="data.instructions.length">
                        <small>Claude loads observed since bridge start, including repeats</small>
                        <dl>
                            <template v-for="item in data.instructions" :key="item.reason">
                                <dt>{{ item.reason }}</dt>
                                <dd>{{ item.count }}</dd>
                            </template>
                        </dl>
                    </template>
                    <p v-else>No loads observed. Requires Claude’s InstructionsLoaded hook.</p>
                    <small>Run <code>tldrack context</code> in the checkout for file sizes and skill limits.</small>
                </section>
                <section v-if="data.frames.length">
                    <h2>Execution stack</h2>
                    <ol>
                        <li v-for="(frame, index) in data.frames" :key="index">
                            <strong>{{ frame.label }}</strong><span>{{ frame.detail }}</span>
                        </li>
                    </ol>
                </section>
                <section v-if="data.evidence.length">
                    <h2>Observations</h2>
                    <dl>
                        <template v-for="(item, index) in data.evidence" :key="index">
                            <dt>{{ item.label }}</dt>
                            <dd>{{ item.value }}</dd>
                        </template>
                    </dl>
                </section>
                <section v-if="!selected">
                    <div class="line">
                        <h2>Recent incidents</h2>
                        <small>Capture {{ data.recording ? 'on' : 'off' }}</small>
                    </div>
                    <p v-if="!data.recording">Enable incident capture in Settings → Features.</p>
                    <p v-else-if="!data.incidents.length">No incidents recorded for this session.</p>
                    <button v-for="incident in data.incidents" :key="incident.id" class="incident" type="button" @click="inspect(incident)">
                        <span
                            >{{ incident.kind }}<small>{{ date(incident.at) }}</small></span
                        >
                        Replay →
                    </button>
                </section>
            </template>
        </div>
    </dialog>
</template>

<style scoped>
dialog {
    width: min(550px, calc(100vw - 28px));
    max-height: min(800px, calc(100dvh - 28px));
    padding: 0;
    border: 1px solid #555d67;
    background: var(--rack-surface);
    color: var(--rack-text);
    box-shadow: 0 20px 70px #0008;
    font:
        14px/1.5 -apple-system,
        BlinkMacSystemFont,
        'Segoe UI',
        sans-serif;
    overflow-wrap: anywhere;
}
dialog[open] {
    display: flex;
    flex-direction: column;
}
dialog::backdrop {
    background: #121417bc;
}
header,
.controls,
.line,
.incident {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
}
header,
.controls {
    padding: 12px 18px 0;
}
header strong {
    font-size: 16px;
}
.controls {
    padding-bottom: 14px;
}
button,
select {
    min-height: 34px;
    padding: 3px 10px;
    color: inherit;
    background: var(--rack-raised);
    border: 1px solid #525961;
    font: inherit;
    cursor: pointer;
}
select {
    min-width: 0;
    flex: 1;
}
button:hover,
select:hover {
    border-color: var(--color-accent-green);
}
:focus-visible {
    outline: 2px solid var(--color-accent-green);
    outline-offset: -2px;
}
.body {
    overflow: auto;
    background: var(--rack-base);
}
.body > p,
section {
    margin: 0;
    padding: 16px 18px;
    border-top: 1px solid var(--rack-raised);
}
h2 {
    margin: 0;
    font: 600 12px var(--fui-mono);
    text-transform: uppercase;
    letter-spacing: 0.08em;
}
p {
    margin: 8px 0 0;
}
small,
dt,
li span {
    color: var(--rack-muted);
}
small {
    display: block;
    font-size: 12px;
}
.replay strong {
    color: var(--color-accent-green);
}
.state {
    color: var(--fui-slate);
    text-transform: uppercase;
    margin-right: 6px;
}
.warn,
.replay strong.warn {
    color: var(--fui-warn);
}
ol {
    list-style: none;
    margin: 14px 0 0;
    padding: 0 0 0 5px;
}
li {
    position: relative;
    padding: 0 0 12px 20px;
}
li:not(:last-child)::after {
    content: '';
    position: absolute;
    left: 0;
    top: 10px;
    height: 100%;
    background: #67717e;
    width: 1px;
}
li:last-child {
    padding-bottom: 0;
}
li::before {
    content: '';
    position: absolute;
    left: -4px;
    top: 6px;
    z-index: 1;
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: var(--rack-muted);
}
li:last-child::before {
    background: var(--color-accent-green);
}
li span {
    display: block;
    font-size: 13px;
}
dl {
    display: grid;
    grid-template-columns: minmax(7em, 32%) 1fr;
    gap: 6px 14px;
    margin: 10px 0 0;
}
dd {
    margin: 0;
}
.replay strong {
    display: block;
    margin-top: 8px;
}
.incident {
    width: 100%;
    margin-top: 10px;
    text-align: left;
    padding-block: 8px;
}
@media (pointer: coarse) {
    button,
    select {
        min-height: 44px;
    }
}
</style>
