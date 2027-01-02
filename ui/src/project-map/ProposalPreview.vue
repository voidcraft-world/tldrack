<script setup lang="ts">
/** One follow-up of a goal before anybody else sees it: what would travel, what it rests on and what stays here. Nothing starts from it. */
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import type { MapCaseVerdict } from '@tldrack/schemas/map-cases.ts';
import {
    MAP_PROPOSAL_SIDES,
    MAP_PROPOSAL_TEXT_MAX,
    type MapPreviewFollowupReply,
    type MapQuestionRef,
} from '@tldrack/schemas/map-proposals.ts';
import { case_words, is_map_lost, STALE_WORDS, STATE_WORDS } from './case-client.ts';
import {
    BLOCKED_WORDS,
    changed_lines,
    decision_sender,
    holds_words,
    independent_words,
    keep_typed,
    preview_followup,
    refused_as,
    SIDE_WORDS,
    STAYS_WORDS,
    typed_text,
} from './proposal-client.ts';
import { MapFailure } from './client.ts';
import { CHECKS, OUTCOMES } from './question-words.ts';
import { vMarker } from './marker-field.ts';

const props = defineProps<{ project: string; goal: string; question: MapQuestionRef }>();
const emit = defineEmits<{ close: []; evidence: [id: string, verdict: MapCaseVerdict, record: string]; failed: [error: unknown] }>();

const about = { project: props.project, goal: props.goal, question: props.question };
const reply = shallowRef<MapPreviewFollowupReply>();
/** The plan step that would get it, as `plan/step`, or nothing for a plan that is not there yet. */
const target = ref('');
const text = ref(typed_text(about) ?? '');
const message = ref('');
const busy = ref(false);
/** Whether `reply` is how things are, as far as anybody told this page. */
const fresh = ref(false);
const root = ref<HTMLElement>();
const status = ref<HTMLElement>();
const controller = new AbortController();
const { signal } = controller;
let looking: AbortController | undefined;
const decide = decision_sender();

const place = computed(() => {
    const [plan, step] = target.value.split('/');
    return { ...about, target: plan && step ? { plan, step } : null };
});
const edited = computed(() => text.value.trim() !== (reply.value?.text.draft ?? ''));
const reviewed = computed(() => fresh.value && !!reply.value && text.value.trim() === (reply.value.text.now ?? ''));
const ready = computed(() => reviewed.value && !!reply.value?.key);
const own_changes = computed(() =>
    reply.value?.text.draft && edited.value ? changed_lines(reply.value.text.draft, text.value.trim()) : []
);
const sides = computed(() =>
    MAP_PROPOSAL_SIDES.map((side) => ({ side, rows: reply.value?.evidence.filter((each) => each.side === side) ?? [] }))
);
const parts = computed(() => {
    if (!reply.value) return [];
    const { question, check, stop } = reply.value.parts;
    return [
        { name: 'Question', ...question, none: undefined },
        { name: CHECKS[reply.value.check], ...check, none: undefined },
        { name: 'Stop when', ...stop, none: 'Not specified. You can write one into the text.' },
    ];
});
const approved = computed(() => (reply.value?.kept?.act === 'approve' ? reply.value.kept : undefined));
/** Enough of a digest to tell two apart by eye. */
const short = (digest: string) => digest.replace(/^.*:/, '').slice(0, 8);
const date = (at: number) => new Date(at * 1000).toLocaleString();

function lost(error: unknown) {
    if (signal.aborted) return true;
    if (!is_map_lost(error)) return false;
    emit('failed', error);
    return true;
}

/** Looks at the text in the box, or at the draft when nobody typed one. What was typed is never replaced. */
async function look(note = '') {
    looking?.abort();
    looking = new AbortController();
    const now = AbortSignal.any([signal, looking.signal]);
    const own = text.value.trim() && (!reply.value || edited.value) ? text.value.trim() : undefined;
    fresh.value = false;
    message.value = note || 'Reading what this would say…';
    try {
        const found = await preview_followup(place.value, own, now);
        if (now.aborted) return;
        reply.value = found;
        fresh.value = true;
        if (own === undefined) text.value = found.text.draft ?? '';
        message.value = note;
    } catch (error) {
        if (now.aborted || lost(error)) return;
        const code = refused_as(error);
        if (error instanceof MapFailure && error.erased) message.value = error.erased;
        else if (code === 'unknown_ref')
            message.value = 'The goal does not ask this now, or the step is over. Your words are kept here. Reload goals to compare again.';
        else if (code === 'bad_transition') message.value = 'The goal is not active any more. Your words are kept here.';
        else message.value = 'Could not check this. Your words are kept here. Review again to retry.';
    }
}

function write() {
    keep_typed(about, edited.value && text.value.trim() ? text.value : undefined);
}

async function press(wish: { key: string; text: string } | { if_version: number }, done: string) {
    if (busy.value) return;
    busy.value = true;
    message.value = 'Saving…';
    try {
        await decide(place.value, wish, signal);
        if (signal.aborted) return;
        if ('key' in wish) keep_typed(about, undefined);
        await look(done);
    } catch (error) {
        if (lost(error)) return;
        const code = refused_as(error);
        if (error instanceof MapFailure && error.erased) message.value = error.erased;
        else if (code === 'stale_rev')
            await look('Something changed since you reviewed this. Your words are kept: read it again, then press again.');
        else if (code === 'full') message.value = 'This project has all the approvals and declines that it may have.';
        else if (code) await look('This cannot be approved now. Your words are kept.');
        else message.value = 'Unconfirmed. Press again to repeat the same press.';
    } finally {
        busy.value = false;
        await nextTick();
        if (!signal.aborted) status.value?.focus();
    }
}

function approve() {
    if (!ready.value || !reply.value?.key || reply.value.text.now === null) return;
    return press(
        { key: reply.value.key, text: reply.value.text.now },
        'Approved and kept here. Nothing was sent or started. Texts to hand on carries it further.'
    );
}
function decline() {
    return press({ if_version: reply.value?.kept?.version ?? 0 }, 'Declined. The idea, the goal and the plan stay as they are.');
}
function close() {
    keep_typed(about, undefined);
    emit('close');
}
/** Escape leaves only when that loses nothing. */
function leave() {
    if (!edited.value || text.value.trim() === approved.value?.says?.text) return close();
    message.value = 'Your text is not approved. Close discards it.';
    status.value?.focus();
}

onMounted(async () => {
    const back = !!text.value;
    void look(back ? 'Your unsent text is back.' : '');
    await nextTick();
    root.value?.focus();
    root.value?.scrollIntoView?.({ block: 'nearest' });
});
onUnmounted(() => {
    controller.abort();
    looking?.abort();
});
</script>

<template>
    <section ref="root" class="proposal" aria-label="Handoff preview" tabindex="-1" @keydown.esc.stop.prevent="leave">
        <h4>Hand this on?</h4>
        <p>Nobody has seen this. Approving keeps the text here for you to carry on, and starts nothing.</p>
        <p ref="status" role="status" tabindex="-1">{{ message }}</p>
        <template v-if="reply">
            <p>
                <b>{{ reply.goal.title }}</b> · goal revision {{ reply.goal.rev }} · {{ case_words(reply.case) }} ·
                {{ STATE_WORDS[reply.case.state] }}
            </p>
            <p v-if="approved" class="note" :data-broken="approved.broken.length > 0">
                <b>You approved version {{ approved.version }}</b> · {{ date(approved.at) }} · {{ holds_words(approved) }}
            </p>
            <p v-else-if="reply.kept" class="note"><b>You declined this</b> · {{ date(reply.kept.at) }}</p>

            <h5>What would travel</h5>
            <label
                >For
                <select v-model="target" :disabled="busy" @change="look()">
                    <option value="">A plan that is not there yet</option>
                    <option v-for="each in reply.targets" :key="each.plan + each.step" :value="each.plan + '/' + each.step">
                        {{ each.step }} · {{ each.title }} · {{ each.plan_title }}
                    </option>
                </select>
            </label>
            <label
                >Text
                <textarea
                    v-model="text"
                    v-marker
                    class="map-field"
                    rows="6"
                    :maxlength="MAP_PROPOSAL_TEXT_MAX"
                    :disabled="busy"
                    @input="write"
                />
            </label>
            <p v-if="reply.text.draft === null">
                The question itself stays here, so there is no draft. You can write the text in your own words.
            </p>
            <p v-if="reviewed && reply.text.blocked" class="stop" role="alert">{{ BLOCKED_WORDS[reply.text.blocked] }}</p>
            <p v-else-if="reviewed && reply.text.now && !reply.key" class="stop">
                Nothing that you read against this case can be opened now. A suggestion is no evidence for itself.
            </p>
            <div v-if="reviewed && reply.text.now" class="diff" role="group" aria-label="Reviewed change">
                <p v-if="reply.target">
                    <b>Added to step {{ reply.target.step }}</b> · {{ reply.target.state }} · step revision
                    {{ short(reply.target.revision) }}
                </p>
                <p v-else><b>The start of a new plan</b></p>
                <pre><span v-if="reply.target?.notes">  {{ reply.target.notes }}
</span><ins>{{ reply.text.now.split('\n').map((line) => '+ ' + line).join('\n') }}</ins></pre>
                <details v-if="own_changes.length">
                    <summary>What you changed in the draft</summary>
                    <pre><component :is="mark === '+' ? 'ins' : mark === '−' ? 'del' : 'span'" v-for="({ mark, line }, i) in own_changes" :key="i">{{ mark }} {{ line }}
</component></pre>
                </details>
            </div>
            <div class="bar">
                <button :disabled="busy || reviewed || !text.trim()" @click="look()">Review text</button>
                <button class="go" :disabled="busy || !ready" @click="approve">Approve this text</button>
                <button :disabled="busy || reply.kept?.act === 'decline'" @click="decline">{{ approved ? 'Take back' : 'Decline' }}</button>
                <button :disabled="busy" @click="close">Close</button>
            </div>
            <p v-if="!text.trim()">Enter text to review before approval.</p>
            <p v-else-if="!reviewed">Review the text before you approve it.</p>

            <h5>What it rests on</h5>
            <p :class="{ stop: !reply.independent }">{{ independent_words(reply.independent) }}</p>
            <template v-for="{ side, rows } in sides" :key="side">
                <article v-for="row in rows" :key="row.ref" :data-side="side">
                    <p>
                        <b>{{ SIDE_WORDS[side] }}</b> · {{ row.title ?? 'Cannot be read now' }}
                    </p>
                    <p v-if="row.said">{{ row.said }}</p>
                    <p v-if="row.reason">You read it so · {{ row.reason }}</p>
                    <p v-for="why in row.stale" :key="why"><b>Stale</b> · {{ STALE_WORDS[why] }}</p>
                    <small>
                        {{ row.maker ?? 'author unknown' }}{{ row.same ? ' · same session as the suggestion' : '' }} ·
                        {{
                            row.place
                                ? 'named as: ' + row.place
                                : row.travels
                                  ? 'only on the map, not named'
                                  : 'stays here: a worker may not see it now'
                        }}
                        {{ row.rev ? ' · map r' + row.rev : '' }}{{ row.revision ? ' · measured at ' + row.revision : '' }}
                    </small>
                    <button
                        v-if="side !== 'asks'"
                        @click="emit('evidence', reply.case.id, side === 'against' ? 'contradicts' : 'supports', row.ref)"
                    >
                        Inspect reading →
                    </button>
                </article>
            </template>
            <p v-if="!sides[0].rows.length">Nothing that you read is against it.</p>

            <h5>How it is checked, and when it stops</h5>
            <p v-for="part in parts" :key="part.name">
                <b>{{ part.name }}</b> · {{ part.text ?? part.none ?? 'Not specified' }}
                <small v-if="part.blocked">Stays here: {{ STAYS_WORDS[part.blocked] }}.</small>
            </p>
            <p v-for="outcome in reply.outcomes" :key="outcome.leads_to">
                <b>{{ OUTCOMES[outcome.leads_to] }}</b>{{ outcome.text ? ' · ' + outcome.text : '' }}
            </p>

            <template v-if="reply.also.length || reply.others.length">
                <h5>Asked already</h5>
                <p v-if="reply.also.length">Asking again is no evidence.</p>
                <p v-for="each in reply.also" :key="each.ref">
                    {{ each.title }} · {{ each.state ?? 'on a card' }} · {{ each.maker ?? 'author unknown'
                    }}{{ each.same ? ' · same session' : '' }}
                </p>
                <p v-for="each in reply.others" :key="each.proposal">
                    You {{ each.act === 'approve' ? 'approved' : 'declined' }} it for
                    {{ each.target ? 'step ' + each.target.step : 'a new plan' }}{{ each.goal === goal ? '' : ', under another goal' }} ·
                    {{ date(each.at) }}
                </p>
            </template>
        </template>
        <div v-else class="bar">
            <button v-if="message && !message.startsWith('Reading')" @click="look()">Try again</button>
            <button @click="close">Close</button>
        </div>
    </section>
</template>

<style scoped>
.proposal {
    min-width: 0;
    margin-top: 12px;
    padding: 12px;
    background: var(--rack-base);
    border: 2px solid var(--fui-accent);
    overflow-wrap: anywhere;
    scroll-margin-top: 150px;
}
h4,
h5 {
    margin: 14px 0 4px;
    font-size: 16px;
}
h4 {
    margin-top: 0;
    font-size: 17px;
}
p {
    margin: 6px 0;
}
label {
    display: grid;
    gap: 4px;
    min-width: 0;
    margin-block: 8px;
}
select,
textarea {
    min-width: 0;
    width: 100%;
    min-height: 44px;
}
.note {
    border-inline-start: 4px solid var(--fui-accent);
    padding-inline-start: 8px;
}
.note[data-broken='true'],
.stop {
    border-inline-start: 4px solid currentColor;
    padding-inline-start: 8px;
    font-weight: 700;
}
article {
    border-inline-start: 3px solid var(--rack-muted);
    margin-block: 8px;
    padding-inline-start: 10px;
}
article[data-side='against'] {
    border-inline-start-style: double;
    border-inline-start-width: 6px;
}
small {
    display: block;
    color: var(--rack-muted);
}
pre {
    margin: 6px 0;
    padding: 8px;
    background: var(--rack-surface);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
ins {
    text-decoration: none;
    font-weight: 700;
}
.bar {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
}
.proposal button {
    min-height: 44px;
    margin: 0;
}
.proposal .bar button {
    width: auto;
}
.go:not(:disabled) {
    border-color: var(--fui-accent);
    color: var(--fui-accent);
}
summary {
    min-height: 44px;
    align-content: center;
    cursor: pointer;
}
</style>
