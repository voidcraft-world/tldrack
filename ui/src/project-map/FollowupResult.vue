<script setup lang="ts">
/**
 * What came of a check that the operator approved, back beside the question: what they asked, what answered it, what that changed, what is uncertain
 * and what is next. What counts as an answer: owned by bridge/tldrack/project_map/followup.py, see the note there. Nothing is settled here. The one
 * thing to press is whether work that no id proves came of the text.
 */
import { computed, h, inject, nextTick, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import type { MapFollowupReply, MapTrailName, MapWork } from '@tldrack/schemas/map-followup.ts';
import type { MapCorrection } from '@tldrack/schemas/map-links.ts';
import { PLAYBOOKS_PAGE } from '../config/pages.ts';
import { PLAYBOOKS_WINDOW } from '../playbooks/run-address.ts';
import { GROUP_WORDS, STALE_WORDS, case_words, is_map_lost } from './case-client.ts';
import {
    BOOK_WORDS,
    LEFT_WORDS,
    ROLE_WORDS,
    STANDING_WORDS,
    answer_words,
    came_page,
    change_words,
    sessions_words,
    trace_followup,
    trail_key,
} from './followup-client.ts';
import { correct_link } from './link-client.ts';
import { SIDE_WORDS, holds_words, refused_as } from './proposal-client.ts';
import { OUTCOMES, read_words } from './question-words.ts';
import { SHOW_GOAL } from './selection.ts';

const props = defineProps<{ project: string }>();
/** The approval that is followed. The recap keeps it while it reads itself anew. */
const follow = defineModel<MapTrailName>('follow');
const emit = defineEmits<{ open: [id: string, event: MouseEvent]; failed: [error: unknown] }>();
const show_goal = inject(SHOW_GOAL, null);
const reply = shallowRef<MapFollowupReply>();
const busy = ref(false);
const message = ref('');
const status = ref<HTMLElement>();
const controller = new AbortController();
const { signal } = controller;

const trail = computed(() => reply.value?.trail);
const said = computed(() => trail.value?.approval.says);
/** What each way that it can go leads to. */
const outcomes = computed(() =>
    said.value?.outcomes.map(({ leads_to, text }) => [OUTCOMES[leads_to], text].filter(Boolean).join(': ')).join(' / ')
);
const answer = computed(() => trail.value && answer_words(trail.value));
const shown = computed(() => trail.value && trail_key({ ...trail.value.approval, question: trail.value.question }));
/** There is a link that is the operator's to say, or that they said. */
const judged = computed(() => trail.value?.work.some(({ standing }) => standing !== 'exact'));
const when = (at: number) => new Date(at * 1000).toLocaleString();
const place = (target: { step: string } | null) => (target ? 'step ' + target.step : 'a new plan');

/** What a reference of the trail is called. What cannot be read has no name any more. */
const titles = computed(() => {
    const { before = [], work = [], results = [] } = trail.value ?? {};
    return new Map<string, string | null>(
        [...before, ...results].map(({ ref: id, title }) => [id, title] as const).concat(work.map((each) => [each.source, each.title]))
    );
});
/** One of them by name, with its door where the map or the findings page has one. */
function Named({ of }: { of: string }) {
    const title = titles.value.get(of);
    if (!title) return h('span', titles.value.has(of) ? 'a record that cannot be read now' : 'another result you read');
    const page = came_page(of);
    if (page) return h('a', { href: page }, title);
    return of.startsWith('review-')
        ? h('b', title)
        : h('button', { class: 'name', onClick: (event: MouseEvent) => emit('open', of, event) }, title);
}

async function read(change?: { work: MapWork; action: MapCorrection['action'] }) {
    if (busy.value) return;
    busy.value = true;
    message.value = trail.value ? 'Checking the latest evidence…' : '';
    try {
        const { link } = change?.work ?? {};
        if (change && link) await correct_link(props.project, link.record, link, change.action, signal);
        const found = await trace_followup(props.project, follow.value, signal);
        if (signal.aborted) return;
        reply.value = found;
        message.value = change ? 'Saved. No result and no idea changed.' : '';
    } catch (error) {
        if (signal.aborted) return;
        if (is_map_lost(error)) return emit('failed', error);
        if (refused_as(error) === 'unknown_ref' && !change) follow.value = undefined;
        message.value =
            change && refused_as(error)
                ? 'The evidence or its link changed since. Read it again before you answer.'
                : 'Could not read what came of it.';
        if (!change) reply.value = undefined;
    } finally {
        busy.value = false;
        if (change && !signal.aborted) await nextTick(() => status.value?.focus());
    }
}
function pick(key: string) {
    const found = reply.value?.followed.find((each) => trail_key(each) === key);
    if (!found) return;
    const { question, proposal, version } = found;
    follow.value = { question, proposal, version };
    void nextTick(() => read());
}
onMounted(() => read());
onUnmounted(() => controller.abort());
</script>

<template>
    <section v-if="trail || message" :aria-busy="busy" class="followup" aria-label="What came of an approved check">
        <h3>What came of a check you approved</h3>
        <p v-if="message" ref="status" role="status" tabindex="-1">
            {{ message }} <button v-if="!busy" @click="read()">Read it again</button>
        </p>
        <template v-if="trail && answer">
            <label v-if="reply!.followed.length > 1"
                >Approved check
                <select :value="shown" :disabled="busy" @change="pick(($event.target as HTMLSelectElement).value)">
                    <option v-for="each in reply!.followed" :key="trail_key(each)" :value="trail_key(each)">
                        {{ each.asks ?? 'Words removed' }} · {{ place(each.target) }} · {{ when(each.at) }}
                    </option>
                </select>
            </label>
            <p v-if="reply!.more">{{ reply!.more }} earlier approvals are not listed.</p>

            <div class="sides">
                <div>
                    <h4>You asked</h4>
                    <p class="asked">{{ said?.question ?? 'The words were removed with a source.' }}</p>
                    <p>
                        <small>
                            Approved {{ when(trail.approval.at) }} for
                            {{ trail.step ? `${trail.step.plan_title}, ${place(trail.approval.target)}` : place(trail.approval.target) }}
                            <template v-if="trail.goal"> · Goal: {{ trail.goal.title }}</template>
                        </small>
                    </p>
                    <template v-if="said">
                        <p><b>What to observe</b> · {{ said.check ?? 'Not specified' }}</p>
                        <p><b>It decides</b> · {{ outcomes }}</p>
                        <p><b>Stop when</b> · {{ said.stop ?? 'Not specified' }}</p>
                    </template>
                    <details>
                        <summary>The reasoning as you approved it</summary>
                        <pre v-if="said">{{ said.text }}</pre>
                        <p>{{ holds_words(trail.approval) }}</p>
                        <p v-for="each in trail.before" :key="each.ref" :data-shown="each.ref">
                            {{ SIDE_WORDS[each.side] }} · <Named :of="each.ref" />
                        </p>
                    </details>
                </div>
                <div>
                    <h4>What came back</h4>
                    <p :class="['state', trail.answer.state]" :data-state="trail.answer.state">
                        <b>{{ answer[0] }}</b>
                    </p>
                    <p>
                        {{ answer[1] }}
                        <template v-if="trail.answer.state === 'answered' || trail.answer.state === 'contested'">
                            {{ sessions_words(trail.answer.sessions) }}</template
                        >
                    </p>
                    <article v-for="each in trail.results" :key="each.ref" :data-shown="each.ref" :class="each.role">
                        <small
                            >{{ ROLE_WORDS[each.role]
                            }}<template v-if="each.role === 'answer' && each.reading">
                                · {{ GROUP_WORDS[each.reading.verdict] }}</template
                            ></small
                        >
                        <template v-if="each.title">
                            <Named :of="each.ref" />
                            <p>{{ each.said ?? 'It has no summary of its own.' }}</p>
                            <p v-if="each.limits">Limits · {{ each.limits }}</p>
                            <button v-if="each.source" @click="emit('open', each.source, $event)">Read its source</button>
                            <a v-if="each.link" :href="each.link" target="_blank" rel="noreferrer">Pull request</a>
                        </template>
                        <template v-if="each.reading">
                            <p>Your reading · {{ each.reading.reason }}</p>
                            <p v-for="why in each.reading.stale" :key="why">{{ STALE_WORDS[why] }}</p>
                        </template>
                        <template v-for="other in each.others" :key="other.case">
                            <p>{{ read_words(other, trail.approval.goal) }} · {{ other.reading.reason }}</p>
                            <p v-for="why in other.reading.stale" :key="why">{{ STALE_WORDS[why] }}</p>
                        </template>
                        <p>
                            <small>
                                <template v-if="each.conditions">{{ each.conditions }} · </template
                                ><template v-if="each.maker">{{ each.maker }} · </template
                                ><template v-if="each.at !== null">{{ when(each.at) }} · </template
                                >{{
                                    each.by
                                        ? 'Came of this text: ' + STANDING_WORDS[each.by.standing].toLowerCase()
                                        : 'No id ties it to this text'
                                }}
                            </small>
                        </p>
                    </article>
                    <p v-if="trail.more">{{ trail.more }} more results are not listed.</p>
                    <p v-if="trail.nearby">
                        {{ trail.nearby }} later {{ trail.nearby === 1 ? 'result' : 'results' }} beside this case
                        {{ trail.nearby === 1 ? 'was' : 'were' }} not read against it, and nothing ties
                        {{ trail.nearby === 1 ? 'it' : 'them' }} to this text.
                    </p>
                </div>
            </div>

            <h4>What changed</h4>
            <p v-if="trail.case">
                <b>{{ change_words(trail.case) }}</b> · {{ case_words(trail.case) }}
            </p>
            <p v-else>The case is not in the goal any more.</p>
            <p v-if="trail.record">
                Saved {{ trail.record.kind }} ·
                <button class="name" @click="emit('open', trail.record.ref, $event)">{{ trail.record.title }}</button>
                <template v-if="trail.record.state"> · still {{ trail.record.state }}</template
                >. Only you settle it.
            </p>

            <template v-if="trail.left.length || trail.gap">
                <h4>Still uncertain</h4>
                <ul>
                    <li v-for="each in trail.left" :key="each.why + each.ref">{{ LEFT_WORDS[each.why] }} · <Named :of="each.ref" /></li>
                    <li v-if="trail.gap">Some of this could not be read now.</li>
                </ul>
            </template>

            <h4>Next question</h4>
            <template v-if="trail.next">
                <p>
                    <b>{{ trail.next.same ? 'The same one, still' : 'A different one' }}</b> ·
                    {{ trail.next.asks?.text ?? case_words(trail.next) }}
                </p>
                <template v-if="trail.next.asks">
                    <p v-if="trail.next.asks.check">
                        {{ trail.next.asks.came_back ? 'Check that came back' : 'Check' }} · {{ trail.next.asks.check }}
                    </p>
                    <p>Stop when · {{ trail.next.asks.stop ?? 'Not specified' }}</p>
                </template>
                <p>
                    Case: {{ case_words(trail.next) }}. Follows from
                    <template v-for="(each, i) in trail.next.cites" :key="each">{{ i ? ' and ' : '' }}<Named :of="each" /></template>.
                </p>
            </template>
            <p v-else>{{ trail.stop ? 'Nothing of this goal is left to check.' : 'Nothing known justifies another check.' }}</p>
            <button v-if="show_goal && trail.goal" @click="show_goal($event, trail.goal.id)">Open the goal and its cases</button>

            <details v-if="trail.work.length || trail.books?.length || trail.approval.target || trail.books === null" :open="judged">
                <summary>Where the text went</summary>
                <p v-if="trail.approval.target && !trail.work.length">No LEAD run delivers its step yet.</p>
                <div v-for="each in trail.work" :key="each.source" class="work">
                    <p>
                        <button class="name" @click="emit('open', each.source, $event)">
                            {{ each.run }} · {{ each.step }} · {{ each.title }}
                        </button>
                        {{ each.state }} · {{ STANDING_WORDS[each.standing] }}
                    </p>
                    <div v-if="each.link" class="map-bar">
                        <template v-if="each.standing === 'suggested'">
                            <button :disabled="busy" @click="read({ work: each, action: 'confirm' })">Yes, it came of this</button>
                            <button :disabled="busy" @click="read({ work: each, action: 'reject' })">No, it did not</button>
                        </template>
                        <button v-else :disabled="busy" @click="read({ work: each, action: 'undo' })">Undo your answer</button>
                    </div>
                    <p v-else-if="each.standing === 'suggested'">
                        <small>{{
                            trail.approval.there
                                ? 'You can confirm it once it has a result.'
                                : 'The step does not have this text, so nothing proves it.'
                        }}</small>
                    </p>
                </div>
                <div v-for="each in trail.books" :key="(each.id ?? '') + (each.draft ?? '')" class="work">
                    <p>
                        <a
                            :href="PLAYBOOKS_PAGE + (each.draft ? '#draft=' + each.draft : '#playbook=' + each.id)"
                            :target="PLAYBOOKS_WINDOW"
                            >{{ each.title }}</a
                        >
                        {{ BOOK_WORDS[each.state]
                        }}<template v-if="each.standing === 'suggested'"> · approved for another question too</template>
                    </p>
                    <p v-for="run in each.runs" :key="run.run">
                        <a :href="PLAYBOOKS_PAGE + '#run=' + run.run" :target="PLAYBOOKS_WINDOW">{{ run.run }}</a>
                        run {{ run.state }} · its step is {{ run.step }} · {{ when(run.at) }}
                    </p>
                </div>
                <p v-if="trail.books === null">PLAYBOOKS is off, so a draft or a run there is not shown.</p>
            </details>
        </template>
    </section>
</template>

<style scoped>
.followup {
    padding: 16px;
    border-bottom: 1px solid var(--line);
    overflow-wrap: anywhere;
}
h3,
h4 {
    margin: 14px 0 6px;
    font: 700 15px var(--fui-mono);
}
h3 {
    margin-top: 0;
    color: var(--fui-accent);
}
.sides {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr));
    gap: 0 24px;
}
.asked {
    font-size: 18px;
}
.state,
article,
.work {
    padding: 4px 12px;
    border-inline-start: 3px solid var(--rack-muted);
}
article,
.work {
    margin-block: 10px;
}
.answered,
.contested,
.answer {
    border-color: var(--fui-accent);
    background: var(--lit);
}
.unread,
.contested {
    border-inline-start-style: dashed;
}
small {
    color: var(--rack-muted);
    font-size: 14px;
}
article > small {
    display: block;
}
pre {
    margin: 6px 0;
    padding: 8px;
    background: var(--rack-base);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
button,
select,
summary {
    min-height: 44px;
    max-width: 100%;
    text-align: start;
    overflow-wrap: anywhere;
}
/* A record is read as its title, and not as one more thing to press. */
.name {
    padding-inline: 0;
    border-color: transparent;
    background: none;
    color: var(--fui-accent);
    text-decoration: underline;
}
select {
    display: block;
    width: 100%;
}
a {
    display: inline-flex;
    align-items: center;
    min-height: 44px;
}
summary {
    line-height: 44px;
    cursor: pointer;
}
ul {
    margin: 6px 0;
    padding-inline-start: 20px;
}
</style>
