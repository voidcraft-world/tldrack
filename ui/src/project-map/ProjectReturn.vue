<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue';
import {
    map_changes_request_schema,
    map_changes_reply_schema,
    type MapChange,
    type MapChangesReply,
} from '@tldrack/schemas/map-catch-up.ts';
import type { MapTrailName } from '@tldrack/schemas/map-followup.ts';
import { map_questions_request_schema, map_questions_reply_schema, type MapQuestionsReply } from '@tldrack/schemas/map-questions.ts';
import {
    map_return_any_request_schema,
    map_return_reply_schema,
    map_moved_reply_schema,
    type MapReturnReply,
    type MapReturnRequest,
} from '@tldrack/schemas/map-return.ts';
import { MAP_PAGE_MAX, MAP_SOURCE_ID_RE, type MapRecord, type SourceRef } from '@tldrack/schemas/project-map.ts';
import { is_local_access_blocked } from '../engine/terminal/local-network-gate.ts';
import { MapFailure, send_map, map_call } from './client.ts';
import DirectionPreview from './DirectionPreview.vue';
import NextQuestions from './NextQuestions.vue';
import { record_words } from './record-words.ts';
import type { MapCell } from './address.ts';
import { same_selection } from './selection.ts';

const DirectionGrid = defineAsyncComponent(() => import('./DirectionGrid.vue'));
const FollowupResult = defineAsyncComponent(() => import('./FollowupResult.vue'));
const {
    project,
    reading,
    deferred,
    cell = undefined,
    compact,
    reveal = undefined,
} = defineProps<{ project: string; reading?: boolean; deferred?: boolean; cell?: MapCell; reveal?: string | null; compact?: boolean }>();
const emit = defineEmits<{
    select: [id: string, event: MouseEvent, rev?: number, known_at?: number];
    inspect: [id: string, event: MouseEvent, cited?: SourceRef];
    failed: [error: unknown];
    digest: [];
    cell: [cell?: MapCell];
    feature: [id: string | null];
}>();
const controller = new AbortController();
const { signal } = controller;
const section = ref<HTMLElement>();
const batch = shallowRef<MapChangesReply>();
const points = shallowRef<MapReturnReply>();
const questions = shallowRef<MapQuestionsReply>();
const selected = shallowRef<MapChange>();
const focus = computed(() => points.value?.focus.point);
const latest = computed(() => batch.value?.latest_investigation);
const reviewing = ref(false);
// Focus further down could scroll the newer results out of sight.
function focus_question() {
    section.value?.querySelector<HTMLButtonElement>('.newer button, .check')?.focus();
}
async function toggle_review() {
    reviewing.value = !reviewing.value;
    if (reviewing.value) {
        await nextTick();
        focus_question();
    }
}
const queued = ref(0);
const busy = computed(() => queued.value > 0);
let pending = Promise.resolve();
const message = ref('');
const when = (at: number | null) => (at === null ? 'Time unknown' : new Date(at * 1000).toLocaleString());
const groups = computed(() => {
    const grouped = new Map<string | null, MapChange[]>();
    for (const change of batch.value?.changes ?? []) {
        const rows = grouped.get(change.group) ?? [];
        rows.push(change);
        grouped.set(change.group, rows);
    }
    return grouped;
});
function summary(item: MapRecord | SourceRef) {
    if ('locator' in item) return item.coverage.state;
    const detail = item.kind === 'result' ? item.outcome : item.kind === 'decision' ? item.answer : item.reason;
    return [record_words(item), detail].filter(Boolean).join(' · ');
}
function title({ item, question, activity, kind }: MapChange) {
    if ('relation' in item) return [item.relation, item.standing, item.reason].filter(Boolean).join(' · ');
    return [kind === 'missing' ? 'Missing proof' : kind, activity, question ?? item.title].filter(Boolean).join(' · ');
}
function group_label(id: string | null, rows: MapChange[]) {
    if (!id) return 'Unassigned';
    const item = rows.find((row) => row.item.id === id)?.item;
    return item && 'title' in item ? item.title : id;
}

async function request<T extends { project: { id: string } }>(body: object, schema: { parse(data: unknown): T }) {
    const value = schema.parse(await send_map(body, true, signal));
    if (value.project.id !== project) throw new MapFailure('fault');
    return value;
}
function read_points() {
    return request(map_return_any_request_schema.parse({ op: 'return_point', project }), map_return_reply_schema);
}
async function read_questions(since: number) {
    // A closed choice comes up only for the operator at work. A measured reading has the same questions as before.
    const asked = { op: 'next_questions', project, since, ...(!reading && { revisits: true }) };
    const reply = await request(map_questions_request_schema.parse(asked), map_questions_reply_schema);
    if (reply.rev < since) throw new MapFailure('fault');
    questions.value = reply;
}

// An operator can open a citation before the inspection of its card has been saved.
function perform(action: () => Promise<unknown>, failure: string) {
    queued.value++;
    pending = pending
        .then(async () => {
            if (signal.aborted || document.hidden) return;
            message.value = '';
            try {
                await action();
            } catch (error) {
                if (signal.aborted) return;
                if (
                    is_local_access_blocked(error) ||
                    (error instanceof MapFailure && !['fault', 'full', 'ahead', 'bad_transition', 'stale_rev'].includes(error.code))
                ) {
                    emit('failed', error);
                    return;
                }
                message.value = failure + ' Refresh the recap to check the latest state.';
            }
        })
        .finally(() => {
            queued.value--;
        });
    return pending;
}

async function load_more() {
    const first = batch.value;
    if (first && !first.next_after) return first.rev;
    const bounds = first ? { since: first.since, rev: first.rev, after: first.next_after } : {};
    const page = await request(
        map_changes_request_schema.parse({ op: 'changes_since', project, limit: MAP_PAGE_MAX, ...bounds }),
        map_changes_reply_schema
    );
    const changes = [...(first?.changes ?? []), ...page.changes];
    if (
        (first && (page.since !== first.since || page.rev !== first.rev || page.total !== first.total)) ||
        changes.length !== new Set(changes.map((row) => row.id)).size ||
        (page.next_after ? changes.length >= page.total : changes.length !== page.total)
    )
        throw new MapFailure('fault');
    // A later page can see another tab's review. Only the revision read on the first page authorizes this batch.
    batch.value = { ...(first ?? page), changes, gap: page.gap || !!first?.gap, next_after: page.next_after };
    return page.rev;
}

function refresh() {
    const since = questions.value?.rev;
    const opener = document.activeElement;
    return perform(async () => {
        batch.value = undefined;
        points.value = undefined;
        questions.value = undefined;
        selected.value = undefined;
        const revision = await load_more();
        points.value = await read_points();
        await read_questions(since ?? revision);
        await nextTick();
        if (
            (document.activeElement === opener || document.activeElement === document.body) &&
            !document.hidden &&
            (reading || reviewing.value) &&
            section.value?.offsetWidth
        )
            focus_question();
    }, 'Could not finish reading the recap.');
}

function update_questions() {
    const since = questions.value?.rev;
    if (since === undefined) return;
    void perform(async () => {
        questions.value = undefined;
        await read_questions(since);
    }, 'Could not update questions.');
}

async function move(body: MapReturnRequest) {
    const reply = map_moved_reply_schema.parse(await send_map(map_return_any_request_schema.parse(body), true, signal));
    const point = 'point' in body ? body.point : body.op === 'remember_focus' ? 'focus' : 'reviewed';
    if (reply.point !== point) throw new MapFailure('fault');
    const current = await read_points();
    if (current[point].rev !== reply.rev) throw new MapFailure('stale_rev');
    points.value = current;
}
function review() {
    const current = batch.value;
    if (!current || !questions.value || busy.value || points.value?.reviewed.rev !== current.reviewed_rev || current.since === current.rev)
        return;
    void perform(async () => {
        await move({ op: 'acknowledge_through', project, through: current.rev, if_rev: current.reviewed_rev });
        message.value = 'Reviewed through r' + current.rev + '. Later changes stay pending.';
    }, 'Review unconfirmed. Another tab may have moved the cutoff.');
}
function undo(point: 'focus' | 'reviewed') {
    if (!points.value) return;
    const if_rev = points.value[point].rev;
    void perform(async () => {
        await move({ op: 'undo_return', project, point, if_rev });
        message.value = 'Restored the previous ' + (point === 'focus' ? 'inspection.' : 'review. Refresh to see the new batch.');
    }, 'Undo unconfirmed.');
}

// Only a deliberate open arrives here. The source drawer has a fresh source but no project revision.
function remember(id: string, rev?: number, known_at: number | null = null) {
    void perform(async () => {
        if (!points.value && deferred) points.value = await read_points();
        if (!points.value) throw new MapFailure('fault');
        const if_rev = points.value.focus.rev;
        if (rev === undefined) {
            const selection = { project, ref: id, known_at };
            const page = await map_call({ op: 'select', ...selection }, signal);
            if (!same_selection(page.selection, selection) || !page.sources.some((source) => source.id === id))
                throw new MapFailure('fault');
            rev = page.rev;
        }
        if (!document.hidden && !signal.aborted) await move({ op: 'remember_focus', project, ref: id, rev, known_at, if_rev });
    }, 'Inspection unconfirmed.');
}
defineExpose({ remember });

function open(id: string, event: MouseEvent, rev?: number, at?: number) {
    if (MAP_SOURCE_ID_RE.test(id)) {
        const item = selected.value?.item;
        const cited =
            rev === undefined
                ? questions.value?.sources.find((source) => source.id === id)
                : rev === focus.value?.rev && id === focus.value.ref
                  ? focus.value.seen
                  : item;
        const source = cited && 'locator' in cited && cited.id === id ? cited : undefined;
        emit('inspect', id, event, source);
    } else emit('select', id, event, rev, at);
}
const detail = ref<HTMLElement>();
function choose(change: MapChange) {
    selected.value = change;
    void nextTick(() => detail.value?.focus());
}
const followed = ref<MapTrailName>();
// A hidden recap stays mounted behind the selected result. Only load direction and what was followed for a visible recap.
const visible = ref(false);
// Opening the recap can spend a revisit slot. Restoring the tree alone must not.
watch(
    () => deferred,
    (wait) => {
        if (!wait) void refresh();
    },
    { immediate: true }
);
onMounted(() => {
    if (reading || !section.value) return;
    const observer = new ResizeObserver(([size]) => {
        if (!size?.contentRect.width) return;
        visible.value = true;
        observer.disconnect();
    });
    observer.observe(section.value);
    signal.addEventListener('abort', () => observer.disconnect());
});
onUnmounted(() => controller.abort());
</script>

<template>
    <section ref="section" class="recap" aria-label="Project recap">
        <DirectionGrid
            v-if="!reading && visible"
            :project="project"
            :cell="cell"
            :reveal="reveal"
            :compact="compact"
            @cell="emit('cell', $event)"
            @feature="emit('feature', $event)"
            @inspect="open"
            @failed="emit('failed', $event)"
        />
        <button v-if="!reading && !deferred" class="review" :aria-expanded="reviewing" @click="toggle_review">
            {{ reviewing ? '▾' : '▸' }} Review
            <template v-if="questions && batch">
                · {{ batch.total }} changes <span v-if="questions.questions.length"> · {{ questions.questions[0].question }}</span
                ><span v-if="questions.gap || questions.unread || batch.gap"> · Partial</span></template
            >
            <template v-else> · {{ busy ? 'Checking…' : 'Unavailable' }}</template>
        </button>
        <div v-show="reading || reviewing">
            <div class="columns">
                <NextQuestions
                    v-if="questions"
                    :reading="reading"
                    :reply="questions"
                    @open="open"
                    @refresh="update_questions"
                    @failed="emit('failed', $event)"
                />
                <p v-else role="status">{{ busy ? 'Checking the project…' : 'Questions unavailable.' }}</p>
                <div v-if="batch" class="facts">
                    <h3>Last inspected by you</h3>
                    <template v-if="focus">
                        <p>
                            {{ when(focus.at) }} ·
                            {{ { same: 'Unchanged', changed: 'Updated since then', unknown: 'Current revision unknown' }[focus.changed] }}
                        </p>
                        <button
                            :data-shown="focus.ref"
                            @click="open(focus.ref, $event, focus.rev, focus.known_at ?? focus.seen.observed_at)"
                        >
                            As inspected · r{{ focus.rev }} · {{ focus.seen.title }}
                        </button>
                        <p v-if="'card' in focus.seen && focus.seen.card?.next">{{ focus.seen.card.next.decision }}</p>
                        <p>{{ summary(focus.seen) }}</p>
                        <template v-if="focus.changed !== 'same'">
                            <button @click="open(focus.ref, $event)">Inspect latest · {{ focus.now.title }}</button>
                            <p>{{ summary(focus.now) }}</p>
                        </template>
                    </template>
                    <p v-else-if="points">
                        {{
                            points.focus.lost
                                ? 'Your previous selection is no longer available.'
                                : 'No inspection saved. Open a check or a result to keep your place.'
                        }}
                    </p>
                    <button v-if="!reading && points?.focus.can_undo" :disabled="busy" @click="undo('focus')">Undo inspection</button>

                    <h3>Latest worker investigation</h3>
                    <template v-if="latest">
                        <p>{{ when(latest.effective_at) }}</p>
                        <button :data-shown="latest.item.id" :aria-current="selected?.id === latest.id" @click="choose(latest)">
                            {{ title(latest) }} · r{{ latest.rev }}
                        </button>
                        <p v-if="!('relation' in latest.item)">{{ summary(latest.item) }}</p>
                        <p v-if="'limits' in latest.item && latest.item.limits">Limits · {{ latest.item.limits }}</p>
                    </template>
                    <p v-else>No dated investigation recorded.</p>
                    <p v-if="batch.latest_recorded && batch.latest_recorded.id !== latest?.id" :data-shown="batch.latest_recorded.item.id">
                        Latest recorded · {{ title(batch.latest_recorded) }}
                    </p>

                    <h3>Changes since review · r{{ batch.since }} → r{{ batch.rev }}</h3>
                    <p>{{ batch.total }} changes through {{ when(batch.read_at) }}</p>
                    <p v-if="Math.max(questions?.rev ?? 0, points?.rev ?? 0) > batch.rev">Newer work is outside this batch.</p>
                    <button
                        v-for="change in batch.digest.filter((row) => row.id !== latest?.id)"
                        :key="change.id"
                        :data-shown="change.item.id"
                        :aria-current="selected?.id === change.id"
                        @click="choose(change)"
                    >
                        {{ title(change) }} · r{{ change.rev }}
                    </button>
                    <details v-if="batch.total">
                        <summary>All changes · {{ batch.changes.length }} of {{ batch.total }}</summary>
                        <details v-for="[group, rows] in groups" :key="group ?? ''">
                            <summary :data-shown="group">{{ group_label(group, rows) }} · {{ rows.length }}</summary>
                            <button
                                v-for="change in rows"
                                :key="change.id"
                                :data-shown="change.item.id"
                                :aria-current="selected?.id === change.id"
                                @click="choose(change)"
                            >
                                {{ title(change) }}<span v-if="change.state"> · {{ change.state }}</span> · r{{ change.rev }}
                            </button>
                        </details>
                    </details>
                    <button v-if="batch.next_after" :disabled="busy" @click="perform(load_more, 'Could not load more changes.')">
                        Load more changes
                    </button>
                </div>
            </div>
            <div class="bar">
                <button :disabled="busy" @click="refresh">Refresh recap</button>
                <button v-if="!reading" @click="emit('digest')">Go to reading digest · reveals results ↓</button>
                <template v-if="!reading && batch && points">
                    <template v-if="questions && batch.since < batch.rev && points.reviewed.point?.through !== batch.rev">
                        <button
                            :disabled="busy || points.reviewed.rev !== batch.reviewed_rev"
                            aria-describedby="review-coverage"
                            @click="review"
                        >
                            {{ batch.since === 0 ? 'Start from here · r' : 'Mark reviewed through r' }}{{ batch.rev }}
                        </button>
                        <span id="review-coverage">
                            {{ batch.changes.length.toLocaleString() }} of {{ batch.total.toLocaleString() }} changes loaded.
                            <span v-if="batch.gap">Some history is missing.</span>
                        </span>
                    </template>
                    <span v-if="points.reviewed.point">Reviewed through r{{ points.reviewed.point.through }}</span>
                    <button v-if="points.reviewed.can_undo" :disabled="busy" @click="undo('reviewed')">Undo review</button>
                    <span v-if="points.reviewed.rev !== batch.reviewed_rev && points.reviewed.point?.through !== batch.rev"
                        >Review changed. Refresh the recap.</span
                    >
                </template>
            </div>
            <p v-if="message" role="status">{{ message }}</p>
            <div v-if="selected" ref="detail" :data-shown="selected.item.id" tabindex="-1" class="detail">
                <h3>{{ title(selected) }}</h3>
                <p>r{{ selected.rev }} · Occurred {{ when(selected.effective_at) }} · Observed {{ when(selected.observed_at) }}</p>
                <p v-if="selected.line">
                    Step · {{ selected.line }}<span v-if="selected.state"> · {{ selected.state }}</span>
                </p>
                <p v-if="selected.previous">Revises r{{ selected.previous }}</p>
                <template v-if="'relation' in selected.item">
                    <button @click="open(selected.item.from_id, $event)">From · {{ selected.item.from_id }}</button>
                    <button @click="open(selected.item.to_id, $event)">To · {{ selected.item.to_id }}</button>
                </template>
                <template v-else>
                    <p>{{ summary(selected.item) }}</p>
                    <button @click="open(selected.item.id, $event, selected.rev, selected.observed_at)">
                        Inspect · {{ selected.item.title }} · r{{ selected.rev }}
                    </button>
                </template>
            </div>
            <!-- It is drawn anew with the questions, so it never says less than they do. A measured reading has none of it. -->
            <FollowupResult
                v-if="!reading && visible && questions"
                v-model:follow="followed"
                :project="project"
                @open="open"
                @failed="emit('failed', $event)"
            />
        </div>
        <DirectionPreview v-if="reading && batch?.total" :batch="batch" :selected="selected?.id ?? null" @select="choose" />
    </section>
</template>

<style scoped>
.recap:has(.feature-tree) {
    max-width: 68rem;
    margin-inline: auto;
}
.recap {
    border-bottom: 1px solid var(--line);
    font-size: 15px;
}
.recap .review {
    margin: 0 14px 14px;
    min-height: 44px;
    text-align: left;
    max-width: calc(100% - 28px);
}
.columns {
    display: grid;
    grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
}
.facts,
.columns > p,
.detail,
.recap > p {
    padding: 16px;
}
h3 {
    font: 700 15px var(--fui-mono);
    color: var(--fui-accent);
    margin: 14px 0 6px;
}
h3:first-child {
    margin-top: 0;
}
.facts button,
.bar button,
.detail button {
    min-height: 44px;
    text-align: left;
    margin-block: 2px;
}
.facts button {
    display: block;
}
.facts button[aria-current='true'],
.detail {
    background: var(--lit);
    border-inline-start: 3px solid var(--fui-accent);
}
.detail {
    scroll-margin-top: 120px;
}
summary {
    cursor: pointer;
    padding: 12px 0;
}
details details {
    padding-inline-start: 12px;
    border-inline-start: 2px solid var(--line);
}
.bar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    padding: 10px 14px;
    border-block: 1px solid var(--line);
}
@container (max-width:779px) {
    .columns {
        grid-template-columns: minmax(0, 1fr);
    }
}
</style>
