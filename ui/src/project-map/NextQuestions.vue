<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, ref, watch } from 'vue';
import type { MapGoal } from '@tldrack/schemas/map-goals.ts';
import type { MapCaseGroup } from '@tldrack/schemas/map-cases.ts';
import { case_words } from './case-client.ts';
import type { MapQuestion, MapQuestionsReply } from '@tldrack/schemas/map-questions.ts';
import { MAP_LINE_MAX, type MapRecord, type SourceRef } from '@tldrack/schemas/project-map.ts';
import IdeaActions from './IdeaActions.vue';
import RevisitList from './RevisitList.vue';
import RevisitNotice from './RevisitNotice.vue';
import { CHECKS, OUTCOMES, came_back_words, read_words } from './question-words.ts';
import { record_words } from './record-words.ts';

const ProposalPreview = defineAsyncComponent(() => import('./ProposalPreview.vue'));

const props = defineProps<{ reply: MapQuestionsReply; reading?: boolean; goal?: MapGoal }>();
defineEmits<{
    evidence: [id: string, group: MapCaseGroup, record: string];
    open: [id: string, event: MouseEvent];
    refresh: [];
    failed: [error: unknown];
}>();
const directions = {
    conflict: ['Resolve contrary evidence', 'A reading challenges this case. Check the disagreement before extending the result.'],
    stale: ['Recheck earlier support', 'The earlier reading no longer establishes this case. Check it again before extending the result.'],
    deepen: [
        'Test another condition',
        'The same claim has support under other conditions. Test its limits before trying a different claim.',
    ],
    widen: [
        'Explore another case',
        'This case tests a different claim. It can extend coverage but cannot show where the first result breaks down.',
    ],
};
const options = computed(
    () =>
        props.reply.comparison?.checks.map((item) => {
            const target = props.goal?.cases.find((row) => row.id === item.case);
            const related = item.question === null ? undefined : props.reply.questions[item.question];
            const cites = [item.basis, item.against].filter((cite) => cite !== null);
            return { ...item, title: target && case_words(target), related, cites, back: related && came_back(related) };
        }) ?? []
);
/** The option whose question is being made a text to hand on. An earlier moment has none: what is approved is how things are now. */
const handing = ref<string>();
const handed = computed(() => options.value.find((item) => item.case === handing.value)?.related);
const can_hand = computed(() => props.reply.comparison?.as_of === null);
const hand_buttons = new Map<string, HTMLElement>();
watch(
    () => props.reply,
    () => (handing.value = undefined)
);
function stop_handing() {
    const button = handing.value ? hand_buttons.get(handing.value) : undefined;
    handing.value = undefined;
    void nextTick(() => button?.focus());
}
const kinds = {
    contrary: 'Contrary evidence',
    criterion: 'Changed criterion',
    next_decision: 'Next decision',
    missing_check: 'Missing proof',
    idea: 'Open idea',
    revisit: 'Closed, and something came since',
};
const ahead = {
    near: 'Closer to your last inspection',
    consequence: 'More at stake',
    cost: 'Lower cost to check',
    newest: 'More recent evidence',
};
/** Newer results in sight before a press: the first ones and the newest. The rest open between them. */
const NEWER_SHOWN = 5;
const makers = { session: 'same session', step: 'same step' };
const omitted = {
    routine: 'no decision would change',
    no_check: 'no test',
    no_scope: 'no scope',
    answered: 'already answered',
    parked: 'parked',
    proposed: 'draft only',
    unavailable: 'source unavailable',
};
const items = computed(
    () => new Map<string, MapRecord | SourceRef>([...props.reply.records, ...props.reply.sources].map((item) => [item.id, item]))
);
function label(id: string) {
    const item = items.value.get(id);
    if (!item) return 'Unavailable';
    return 'locator' in item
        ? [item.locator.kind, item.title, item.coverage.state].join(' · ')
        : [record_words(item), item.title, 'r' + item.rev].join(' · ');
}

/** What came back of the check that the operator approved for a question. A measured reading has none of it. */
function came_back(question: MapQuestion) {
    const words = props.reading ? undefined : came_back_words(question);
    if (!words) return undefined;
    const { count, results } = words;
    const rows = results.map(({ ref: id, readings }) => ({
        id,
        title: items.value.get(id)?.title ?? 'A result',
        reads: readings.map((read) => ({ case: read.case, said: read_words(read, props.goal?.id), reason: read.reading.reason })),
    }));
    return { ...words, rows, more: count - results.length };
}

/** What came after the question, in words that only say so: owned by bridge/tldrack/project_map/questions.py, see the note there. */
function newer_results({ newer: all, came_back: back }: MapQuestion) {
    // What came back of its own check is said above, by more than its time.
    const told = new Set(props.reading ? [] : back?.results.map((result) => result.ref));
    const named = all?.results.filter((result) => !told.has(result.ref)) ?? [];
    const newer = all && { results: named, count: all.count - all.results.length + named.length };
    if (!newer?.count) return undefined;
    const rows = newer.results.flatMap(({ ref: id }) => {
        const item = items.value.get(id);
        return item && 'outcome' in item ? [{ id, title: item.title, outcome: item.outcome ?? item.limits ?? 'No outcome recorded' }] : [];
    });
    const unlisted = newer.count - newer.results.length;
    // Whose the ones are that are not named is not said.
    const [by, ...others] = new Set(newer.results.map((result) => result.by));
    return {
        said: newer.count + (newer.count === 1 ? ' newer result' : ' newer results'),
        whose: by && !unlisted && !others.length ? makers[by] : 'same session or step',
        rows,
        in_sight: rows.length > NEWER_SHOWN ? [...rows.slice(0, NEWER_SHOWN - 1), ...rows.slice(-1)] : rows,
        more: Math.max(0, newer.count - NEWER_SHOWN),
        unlisted,
    };
}

const questions = ref<HTMLElement>();
function alternatives() {
    questions.value?.querySelector<HTMLButtonElement>('.compare')?.focus();
}
function dismiss(key?: string) {
    if (key) dismissed.value.add(key);
    else dismissed.value.clear();
    if (!props.reading) void nextTick(() => questions.value?.querySelector<HTMLElement>('.check, .compare, .restore')?.focus());
}
const expanded = ref(new Set<string>());
/** The questions whose newer results are all in sight. */
const listed = ref(new Set<string>());
const dismissed = ref(new Set<string>());
const choices = computed(() =>
    props.reply.questions
        .map((q, index) => {
            const key = [q.id, q.kind, q.at_stake.ref].join('/');
            const record = props.reply.records.find((item) => item.id === q.id);
            const origin = record?.evidence.find((id) => props.reply.sources.some((source) => source.id === id));
            const refs = new Set([q.id, q.at_stake.ref, q.why_now.ref, ...q.evidence, ...q.also]);
            refs.delete(q.check.ref);
            return {
                q,
                key,
                index,
                record,
                origin,
                back: came_back(q),
                newer: newer_results(q),
                evidence: [...refs].filter((id) => id !== null),
            };
        })
        .filter(({ key }) => !dismissed.value.has(key))
);

/** Why a closed choice came up. What that says of it, and the check, is the notice's. */
const notice_of = ({ id, kind }: MapQuestion) =>
    kind === 'revisit' ? props.reply.revisits?.notices.find(({ branch }) => branch.id === id) : undefined;
/** The closed choices that are not in sight: those that found no slot today, and those that were dismissed. */
const held_back = computed(() => (props.reply.revisits ? props.reply.revisits.more + props.reply.revisits.dismissed : 0));
const invited = computed(() => props.reply.revisits?.notices.map(({ branch }) => branch.id) ?? []);

function suggestion(q: MapQuestion) {
    const line = q.question.replace(/\s+/g, ' ').trim();
    return {
        title: line.slice(0, MAP_LINE_MAX),
        detail: line.length > MAP_LINE_MAX ? q.question : q.at_stake.text,
        test: q.check.kind === 'test' ? (q.check.text ?? undefined) : undefined,
        revisit: q.stop ?? undefined,
    };
}
</script>

<template>
    <section v-if="goal && reply.comparison && !reading" class="questions" aria-label="Next checks">
        <h3>Next checks · {{ goal.title }}</h3>
        <p v-if="reply.gap || reply.unread">Only visible readings are compared. Some history could not be checked.</p>
        <p v-if="reply.comparison.stop">
            Stop here. Every case in scope has current support. Recheck if support changes or contrary evidence appears.
        </p>
        <p v-else-if="!options.length">No check to recommend from these readings. An unmeasured case alone does not justify more work.</p>
        <template v-else>
            <div class="directions">
                <article v-for="(item, index) in options" :key="item.case">
                    <small>{{ index ? 'Alternative ' + index : 'First choice' }} · {{ directions[item.kind][0] }}</small>
                    <h4>{{ item.title }}</h4>
                    <p>{{ directions[item.kind][1] }}</p>
                    <p v-if="item.related">
                        Related question · {{ item.related.question }}
                        <template v-if="item.related.check.text"
                            ><br />{{
                                item.back && item.back.state !== 'open' ? 'Check that came back' : CHECKS[item.related.check.kind]
                            }}
                            · {{ item.related.check.text }}</template
                        >
                    </p>
                    <template v-if="item.back">
                        <p v-for="row in item.back.rows" :key="row.id" class="back">
                            <b>{{ row.title }}</b> · {{ row.reads.map((read) => read.said).join(' · ') || 'Not read yet' }}
                        </p>
                        <p>{{ item.back.said }}</p>
                    </template>
                    <p>Cost · {{ item.related?.order.cost === 'read' ? 'Review existing evidence' : 'Unknown' }}</p>
                    <p v-if="item.basis?.case !== item.case && !item.against">No current evidence for or against this case.</p>
                    <button
                        v-for="cite in item.cites"
                        :key="cite.ref"
                        @click="$emit('evidence', cite.case, cite.reading.verdict, cite.ref)"
                    >
                        <b
                            >{{ cite.reading.verdict === 'contradicts' ? 'Against' : cite.case === item.case ? 'For' : 'Starting point' }}
                            {{ cite.reading.stale.length ? ' · stale' : '' }}</b
                        >
                        · {{ case_words(cite.reading.case) }}<br />
                        {{ cite.reading.reason }} · Inspect reading →
                    </button>
                    <button
                        v-if="item.related && can_hand"
                        :ref="(el) => el && hand_buttons.set(item.case, el as HTMLElement)"
                        :aria-expanded="handing === item.case"
                        @click="handing === item.case ? stop_handing() : (handing = item.case)"
                    >
                        Prepare a handoff
                    </button>
                    <p v-if="item.kind === 'conflict'">
                        A passing result alone leaves the contradiction open. Review whether the contrary reading still applies.
                    </p>
                </article>
            </div>
            <ProposalPreview
                v-if="handed && can_hand"
                :key="handing"
                :project="reply.project.id"
                :goal="goal.id"
                :question="{ id: handed.id, kind: handed.kind, ref: handed.at_stake.ref }"
                @close="stop_handing"
                @evidence="(id, group, record) => $emit('evidence', id, group, record)"
                @failed="$emit('failed', $event)"
            />
            <p v-if="options.length > 1">
                <b>What would change the order?</b> Current support for “{{ options[0].title }}” with no remaining contradiction moves “{{
                    options[1].title
                }}” up.
                <template v-if="options[0].kind !== 'conflict'">A contradiction in the alternative would also put it first.</template>
                <template v-if="options[0].kind === options[1].kind">Ties follow the goal’s case order.</template>
            </p>
            <p>Stop when every case in scope has current support and none is contradicted.</p>
        </template>
    </section>
    <div v-else-if="!goal" ref="questions" class="questions">
        <h3>What should we answer next?</h3>
        <button v-if="!reading && choices.length > 1" class="alternatives" @click="alternatives">
            Jump to alternatives · {{ choices.length - 1 }} ↓
        </button>
        <p v-if="reply.gap || reply.unread" role="status">
            <span v-if="reply.gap">Some history could not be checked. </span>
            <span v-if="reply.unread">Unread runs · {{ reply.unread }}</span>
        </p>
        <p v-if="!reply.questions.length && !reply.gap && !reply.unread && !reply.left_out.length && !held_back">
            No next question yet. Older runs may have no recorded next decision.
            <template v-if="!reading">Explore the run index or search all turn cards below.</template>
        </p>
        <article v-for="({ q, key, index, record, origin, back, newer, evidence }, position) in choices" :key="key" :data-shown="q.id">
            <small>
                {{ index ? 'Alternative ' + index : 'First choice' }} · {{ kinds[q.kind] }}<span v-if="back"> · its check came back</span
                ><span v-if="newer && position && !expanded.has(key)"> · {{ newer.said }}</span>
            </small>
            <h2 v-if="!position">{{ q.question }}</h2>
            <h2 v-else>
                <button
                    class="compare"
                    :aria-expanded="expanded.has(key)"
                    @click="expanded.has(key) ? expanded.delete(key) : expanded.add(key)"
                >
                    {{ expanded.has(key) ? '−' : '+' }} {{ q.question }}
                </button>
            </h2>
            <div v-show="!position || expanded.has(key)">
                <div v-if="back" class="newer back">
                    <b>The check you approved came back</b>
                    <template v-for="row in back.rows" :key="row.id">
                        <button :data-shown="row.id" @click="$emit('open', row.id, $event)">
                            <b>{{ row.title }}</b>
                            <span>{{ row.reads.length ? 'You read it' : 'Not read yet' }}</span>
                        </button>
                        <p v-for="read in row.reads" :key="read.case">{{ read.said }} · {{ read.reason }}</p>
                    </template>
                    <p v-if="back.more">{{ back.more }} more not listed here.</p>
                    <p>{{ back.said }}</p>
                </div>
                <div v-if="newer" class="newer">
                    <b>{{ newer.said }}</b> · {{ newer.whose }}{{ newer.rows.length > 1 ? ', oldest first' : '' }}
                    <template v-for="(row, place) in listed.has(key) ? newer.rows : newer.in_sight" :key="row.id">
                        <p v-if="newer.unlisted && listed.has(key) && place === newer.rows.length - 1">
                            {{ newer.unlisted }} more not listed here.
                            <template v-if="!reading">Look under TURN CARDS or INDEXED RUNS below.</template>
                        </p>
                        <button
                            :data-shown="row.id"
                            :aria-label="`Inspect · ${row.title} · ${row.outcome}`"
                            @click="$emit('open', row.id, $event)"
                        >
                            <b>{{ row.title }}</b>
                            <span>{{ row.outcome }}</span>
                        </button>
                        <!-- With the row before it, which stays: a press would lose the focus if this were drawn anew. -->
                        <button
                            v-if="newer.more && place === NEWER_SHOWN - 2"
                            :aria-expanded="listed.has(key)"
                            @click="listed.has(key) ? listed.delete(key) : listed.add(key)"
                        >
                            {{ listed.has(key) ? '−' : '+' }} {{ newer.more }} more before the newest
                        </button>
                    </template>
                </div>
                <RevisitNotice
                    v-if="notice_of(q)"
                    :project="reply.project.id"
                    :notice="notice_of(q)!"
                    @open="(id, event) => $emit('open', id, event)"
                    @failed="$emit('failed', $event)"
                />
                <template v-else>
                    <p v-if="q.at_stake.text !== q.question && q.kind !== 'next_decision'"><b>At stake</b> · {{ q.at_stake.text }}</p>
                    <p v-if="q.why_now.text"><b>Why now</b> · {{ q.why_now.text }}</p>
                    <p>
                        <b>{{ back && back.state !== 'open' ? 'Check that came back' : CHECKS[q.check.kind] }}</b> ·
                        {{ q.check.text ?? 'Not specified' }}
                    </p>
                    <div class="outcomes">
                        <p v-for="outcome in q.outcomes" :key="outcome.leads_to">
                            <b>{{ OUTCOMES[outcome.leads_to] }}{{ outcome.text && outcome.text === q.stop ? ' and stop if' : '' }}</b>
                            <span v-if="outcome.text"> · {{ outcome.text }}</span>
                        </p>
                    </div>
                    <template v-if="!q.stop">
                        <p v-if="!back || back.state === 'open'">No stop specified. Check once, then stop.</p>
                    </template>
                    <p v-else-if="!q.outcomes.some((item) => item.text === q.stop)"><b>Stop if</b> · {{ q.stop }}</p>
                    <button class="check" :data-shown="q.check.ref" @click="$emit('open', q.check.ref, $event)">
                        Inspect check · {{ label(q.check.ref) }} →
                    </button>
                    <details v-if="evidence.length">
                        <summary>More evidence · {{ evidence.length }}</summary>
                        <button v-for="id in evidence" :key="id" :data-shown="id" @click="$emit('open', id, $event)">
                            {{ label(id) }}
                        </button>
                    </details>
                </template>
                <IdeaActions
                    v-if="!reading && record?.kind === 'idea'"
                    :idea="record"
                    :project="record.project"
                    @refresh="$emit('refresh')"
                    @failed="$emit('failed', $event)"
                />
                <IdeaActions
                    v-else-if="!reading && origin && record"
                    :project="record.project"
                    :origin="origin"
                    :result="record.kind === 'result' ? record.id : undefined"
                    :about="key"
                    :suggestion="suggestion(q)"
                    @failed="$emit('failed', $event)"
                />
                <button v-if="!notice_of(q)" @click="dismiss(key)">Dismiss for this visit</button>
                <p v-if="q.order.ahead_by && !dismissed.size">
                    <small>Ranked ahead of the next question · {{ ahead[q.order.ahead_by] }}</small>
                </p>
            </div>
        </article>
        <button v-if="dismissed.size" class="restore" @click="dismiss()">Restore dismissed questions · {{ dismissed.size }}</button>
        <RevisitList
            v-if="!reading && held_back"
            :project="reply.project.id"
            :count="held_back"
            :shown="invited"
            @open="(id, event) => $emit('open', id, event)"
            @failed="$emit('failed', $event)"
        />
        <p v-if="reply.left_out.length">Left out · {{ reply.left_out.map((row) => row.count + ' ' + omitted[row.why]).join(' · ') }}</p>
        <p v-for="answer in reply.answered" :key="answer.question" :data-shown="answer.question">
            Answered since the last read ·
            {{ items.get(answer.question)?.title }}
            <button :data-shown="answer.by" @click="$emit('open', answer.by, $event)">Read answer · {{ label(answer.by) }}</button>
        </p>
    </div>
</template>

<style scoped>
.directions {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 18rem), 1fr));
    gap: 10px;
}
.directions article {
    min-width: 0;
    padding: 12px;
    background: var(--rack-base);
    border-top: 3px solid var(--rack-muted);
    overflow-wrap: anywhere;
}
.directions article:first-child {
    border-color: var(--fui-accent);
}
.directions h4 {
    margin: 6px 0;
}
.directions button {
    width: 100%;
    white-space: normal;
}
.questions {
    min-width: 0;
    padding: 16px;
    background: var(--lit);
}
h3 {
    margin: 0;
    font: 700 15px var(--fui-mono);
    color: var(--fui-accent);
}
article {
    margin-top: 12px;
}
article + article {
    border-top: 1px solid var(--rack-muted);
    padding-top: 16px;
}
.newer {
    border: 1px solid var(--rack-muted);
    padding: 8px;
    margin-block: 8px;
}
.newer p {
    margin: 4px 0;
}
.questions .newer button {
    display: flex;
    align-items: center;
    gap: 8px;
    margin: 4px 0;
    width: 100%;
    font-family: inherit;
}
.newer button > * {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.newer button b {
    flex: none;
    max-width: 45%;
}
.newer button span {
    font-weight: 400;
}
.outcomes {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
}
.outcomes p {
    background: var(--rack-surface);
    border-inline-start: 3px solid var(--fui-accent);
    padding: 8px;
}
.questions button {
    display: block;
    margin-block: 4px;
    text-align: left;
    min-height: 44px;
}
.questions .alternatives {
    display: none;
}
@container (max-width: 779px) {
    .questions .alternatives {
        display: block;
    }
}
.questions .compare {
    margin: 0;
    width: 100%;
}
.questions .check {
    color: var(--fui-accent);
    border-color: currentColor;
}
summary {
    cursor: pointer;
    padding: 12px 0;
}
@container (max-width: 669px) {
    /* Two lines in the height that one line has, so that the check stays in sight below them. */
    .questions .newer button {
        padding-block: 2px;
        line-height: 1.25;
    }
    .newer button span {
        display: -webkit-box;
        -webkit-box-orient: vertical;
        -webkit-line-clamp: 2;
        white-space: normal;
    }
    .outcomes {
        grid-template-columns: 1fr;
    }
}
</style>
