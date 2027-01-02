<script setup lang="ts">
import { OWN_WORK } from './feature-tree.ts';
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import {
    MAP_GOAL_CASES_MAX,
    map_goals_request_schema,
    map_goals_reply_schema,
    map_goal_request_schema,
    map_goal_receipt_schema,
    map_goals_error_schema,
    type MapGoal,
    type MapGoalsReply,
} from '@tldrack/schemas/map-goals.ts';
import { MAP_LINE_MAX, MAP_TEXT_MAX, MAP_SOURCE_ID_RE, type Idea } from '@tldrack/schemas/project-map.ts';
import type { MapDirectionReply } from '@tldrack/schemas/map-direction.ts';
import { map_questions_reply_schema, map_questions_request_schema, type MapQuestionsReply } from '@tldrack/schemas/map-questions.ts';
import type { MapRevisitsReply } from '@tldrack/schemas/map-revisit.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import { FINDINGS_PAGE } from '../config/pages.ts';
import { use_section_switches } from '../findings-page/section-switches.ts';
import { on_local_access_change } from '../engine/terminal/local-network-gate.ts';
import { new_press } from '../utils/new-press.ts';
import { idea_hash, map_hash, type MapCell } from './address.ts';
import { is_map_lost } from './case-client.ts';
import { MapFailure, send_map } from './client.ts';
import { DIRECTION_SWITCHES } from './direction.ts';
import GoalEditor from './GoalEditor.vue';
import GoalMatrix from './GoalMatrix.vue';
import NextQuestions from './NextQuestions.vue';
import { read_revisits } from './revisit-client.ts';
import RevisitNotice from './RevisitNotice.vue';
import { read_record } from './selection.ts';
import EraseButton from './EraseButton.vue';
import { vMarker } from './marker-field.ts';

const ApprovedTexts = defineAsyncComponent(() => import('./ApprovedTexts.vue'));

const props = defineProps<{
    project: string;
    feature?: string | null;
    feature_name?: string;
    cell?: MapCell;
    grid?: MapDirectionReply;
    known_at: number | null;
    selected: string | null;
    comparing?: boolean;
    idea?: Idea;
}>();
const emit = defineEmits<{
    choose: [id: string];
    compare: [on: boolean];
    close: [];
    select: [id: string];
    inspect: [source: string, event: MouseEvent];
    failed: [error: unknown];
}>();

const heading = ref<HTMLElement>();
const page = shallowRef<MapGoalsReply>();
const notices = shallowRef<MapRevisitsReply>();
const message = ref('');
const saving = ref(false);
const draft = ref<MapGoal>();
const edit_button = ref<HTMLButtonElement>();
const goal_controls = computed(() => ({
    disabled: saving.value || !!draft.value,
    title: draft.value ? 'Save or cancel the draft first.' : undefined,
}));
const related = shallowRef<Idea>();
const { on, asked } = use_section_switches((path) => bridge_origin() + path, DIRECTION_SWITCHES);
const stop = on_local_access_change((state) => {
    if (state !== 'open') emit('failed', new MapFailure('off'));
});
const row = computed(() => props.grid?.features.find((item) => item.id === props.feature));
const periods = computed(() => {
    const column = props.cell?.column;
    return column === 'prior' || column === 'current' ? ([column] as const) : (['prior', 'current'] as const);
});
const stamp = (at: number) => new Date(at * 1000).toLocaleString();
const choices = computed(() => page.value?.goals.filter((item) => !props.feature || item.features.includes(props.feature)) ?? []);
const goal = computed(
    () =>
        choices.value.find((item) => item.id === props.selected) ??
        choices.value.find((item) => item.state === 'active') ??
        choices.value[0]
);
const invitations = computed(() =>
    notices.value?.notices.filter((item) => item.goals.some((target) => target.id === goal.value?.id && target.rev === goal.value.rev))
);
const question = computed(() => related.value ?? props.idea);
const latest = computed(() => props.known_at === null);
const can_undo = computed(() => {
    const last = page.value?.last;
    return last && ['revise', 'undo'].includes(last.act) && last.goals.length === 1 && last.goals[0] === goal.value?.id;
});

let pending: AbortController | undefined;
let checking: AbortController | undefined;
let opening: AbortController | undefined;
const notice_error = ref(false);
function failed(error: unknown, signal: AbortSignal) {
    if (signal.aborted || document.hidden) return true;
    if (!is_map_lost(error)) return false;
    emit('failed', error);
    return true;
}

const matrix = ref<InstanceType<typeof GoalMatrix>>();
const matrix_rev = ref<number>();
const shortlist = shallowRef<MapQuestionsReply>();
const progress = ref('');
const texts_open = ref(false);
const goal_titles = computed(() => new Map(page.value?.goals.map(({ id, title }) => [id, title])));
watch(goal, () => {
    matrix_rev.value = undefined;
    opening?.abort();
    related.value = draft.value = undefined;
    void check_notices();
});
watch([goal, matrix_rev, () => props.comparing, draft], async ([current, rev, comparing, editing], _, cleanup) => {
    shortlist.value = undefined;
    progress.value = '';
    if (!comparing || editing || current?.state !== 'active' || rev === undefined) return;
    const controller = new AbortController();
    const { signal } = controller;
    cleanup(() => controller.abort());
    progress.value = 'Comparing next checks…';
    try {
        const when = latest.value ? { revisits: true } : { known_at: props.known_at };
        const request = map_questions_request_schema.parse({ op: 'next_questions', project: props.project, goal: current.id, ...when });
        const reply = map_questions_reply_schema.parse(await send_map(request, true, signal));
        if (signal.aborted || document.hidden) return;
        const data = reply.comparison;
        if (
            reply.project.id !== props.project ||
            data?.goal !== current.id ||
            data.goal_rev !== current.rev ||
            data.as_of !== props.known_at
        )
            throw new MapFailure('fault');
        const cases = new Set(current.cases.map((item) => item.id));
        if (data.checks.some((item) => !cases.has(item.case) || (item.basis && !cases.has(item.basis.case)))) throw new MapFailure('fault');
        if (reply.rev !== rev) {
            progress.value = 'Evidence changed. Reload goals to compare the same revision.';
            return;
        }
        shortlist.value = reply;
        progress.value = '';
    } catch (error) {
        if (!failed(error, signal)) progress.value = 'Could not compare checks. Reload goals to try again.';
    }
});

async function check_notices() {
    checking?.abort();
    notices.value = undefined;
    notice_error.value = false;
    if (!latest.value || goal.value?.state !== 'active') return;
    checking = new AbortController();
    const { signal } = checking;
    try {
        const found = await read_revisits(props.project, signal);
        if (!signal.aborted && !document.hidden) notices.value = found;
    } catch (error) {
        if (!failed(error, signal)) notice_error.value = true;
    }
}

async function show_idea(id: string) {
    opening?.abort();
    opening = new AbortController();
    const { signal } = opening;
    related.value = undefined;
    try {
        const { record } = await read_record({ project: props.project, ref: id, known_at: null }, signal);
        if (!signal.aborted && !document.hidden && record.kind === 'idea') related.value = record;
    } catch (error) {
        if (!failed(error, signal)) message.value = 'This idea is unavailable. Reload to check its links.';
    }
}

function open(id: string, event: MouseEvent) {
    if (MAP_SOURCE_ID_RE.test(id)) emit('inspect', id, event);
    else if (id.startsWith('idea-')) void show_idea(id);
    else emit('select', id);
}

function edit(current: MapGoal) {
    draft.value = structuredClone(current);
}

function cancel() {
    if (saving.value) return;
    draft.value = undefined;
    void nextTick(() => edit_button.value?.focus());
}

function clear() {
    pending?.abort();
    checking?.abort();
    opening?.abort();
    page.value = notices.value = related.value = draft.value = undefined;
    saving.value = false;
}

async function load(note = '') {
    clear();
    if (!on.value?.includes('project_map')) return emit('failed', new MapFailure('off'));
    pending = new AbortController();
    const { signal } = pending;
    message.value = 'Reading goals…';
    try {
        const request = map_goals_request_schema.parse({ op: 'goals', project: props.project, known_at: props.known_at ?? undefined });
        const reply = map_goals_reply_schema.parse(await send_map(request, true, signal));
        if (reply.project.id !== props.project || reply.as_of !== props.known_at) throw new MapFailure('fault');
        if (signal.aborted || document.hidden) return;
        page.value = reply;
        message.value = note;
        if (note) heading.value?.focus();
        if (goal.value && goal.value.id !== props.selected) emit('choose', goal.value.id);
    } catch (error) {
        if (!failed(error, signal)) message.value = 'Could not verify goals. Reload to try again.';
    }
}

watch([on, asked], () => {
    if (asked.value) void load();
});
onMounted(() => heading.value?.focus());
onBeforeUnmount(() => {
    stop();
    clear();
});

// A goal revision is sent whole. Preserve every link, exclusion and case identity outside the edited fields.
let retry: { body: string; press: string } | undefined;
async function save(undo = false) {
    const current = goal.value;
    if (!pending || !current || saving.value || !latest.value || document.hidden) return;
    const { signal } = pending;
    const { title, owner, intent, cases, exclusions, revisit, features, plans, decisions, state, reason } = draft.value ?? current;
    const change = undo
        ? { op: 'undo_goals', if_rev: page.value?.last?.rev }
        : {
              op: 'revise_goal',
              goal: current.id,
              if_rev: current.rev,
              state,
              reason: reason?.trim() || null,
              says: {
                  title,
                  owner,
                  intent: intent?.trim() || null,
                  cases: cases.map((item) => ({ ...item, conditions: item.conditions?.trim() || null })),
                  exclusions,
                  revisit,
                  features,
                  plans,
                  decisions,
              },
          };
    const body = JSON.stringify(change);
    if (retry?.body !== body) retry = { body, press: new_press() };
    const request = map_goal_request_schema.safeParse({ ...change, project: props.project, press: retry.press });
    if (!request.success) {
        message.value = 'Check the cases. An active goal needs intent and a case to prove. A parked goal needs a reason.';
        return;
    }
    saving.value = true;
    message.value = 'Saving…';
    try {
        const saved = map_goal_receipt_schema.parse(await send_map(request.data, true, signal, map_goals_error_schema));
        if (signal.aborted) return;
        if (saved.goals.length !== 1 || saved.goals[0].id !== current.id) throw new MapFailure('fault');
        retry = undefined;
        await load(undo ? 'Edit undone.' : 'Goal saved.');
    } catch (error) {
        if (failed(error, signal)) return;
        saving.value = false;
        message.value =
            error instanceof MapFailure && error.code !== 'fault'
                ? (error.erased ?? 'Edit refused. Reload and review the latest goal before editing.')
                : 'Save unconfirmed. Repeat the same edit to check it.';
    }
}
</script>

<template>
    <section class="roadmap" aria-label="Roadmap" @keydown.esc.stop.prevent="emit('close')">
        <div class="bar">
            <button ref="heading" @click="emit('close')">← Back to {{ cell ? 'feature' : feature_name ? 'timeline' : 'map' }}</button>
            <button v-if="asked" v-bind="goal_controls" @click="load()">Reload goals</button>
        </div>
        <p role="status">{{ message }}</p>
        <template v-if="page">
            <p class="trail">
                {{ page.project.label }} / {{ feature_name ?? row?.name ?? feature ?? 'All goals' }} /
                {{ known_at === null ? 'Latest' : 'Known by ' + stamp(known_at) }}
            </p>
            <p v-if="feature && grid?.features.some((f) => f.parent === feature)">{{ OWN_WORK }}</p>
            <label v-if="goal"
                >Compare goal
                <select :value="goal.id" v-bind="goal_controls" @change="emit('choose', ($event.target as HTMLSelectElement).value)">
                    <option v-for="item in choices" :key="item.id" :value="item.id">{{ item.title }} · {{ item.state }}</option>
                </select>
            </label>
            <p v-else>{{ feature ? 'No goal links this feature' : 'No goal was written down' }}{{ latest ? ' yet.' : ' at that time.' }}</p>
            <p v-if="!goal && latest">
                <template v-if="feature">Close the feature and edit a project goal to link it here.</template>
                <a :href="FINDINGS_PAGE + idea_hash(project)">Draft a goal from an idea →</a>
            </p>
            <div class="comparison">
                <div v-if="goal" class="intent">
                    <h3>Intent · {{ goal.state }}</h3>
                    <p>{{ goal.intent ?? 'No intent recorded.' }}</p>
                    <p v-if="goal.reason">Reason · {{ goal.reason }}</p>
                    <p v-if="goal.owner">Owner · {{ goal.owner }}</p>
                    <p v-if="goal.revisit">Revisit when · {{ goal.revisit }}</p>
                    <p v-for="item in goal.exclusions" :key="item.title">Outside scope · {{ item.title }}</p>
                    <template v-if="!feature && !draft && latest && grid">
                        <a
                            v-for="linked in grid.features.filter((item) => goal?.features.includes(item.id))"
                            :key="linked.id"
                            :href="map_hash({ project, feature: linked.id, ref: null, known_at: null })"
                        >
                            Feature · {{ linked.name }}
                        </a>
                    </template>
                    <EraseButton :project="project" :item="goal" />
                    <small>Goal revision {{ goal.rev }} · {{ stamp(goal.at) }}</small>
                    <div v-if="latest && goal.state !== 'split'" class="bar">
                        <button v-if="!draft" ref="edit_button" :disabled="saving" @click="edit(goal)">Edit goal</button>
                        <button v-if="can_undo && !draft" :disabled="saving" @click="save(true)">Undo last edit</button>
                    </div>
                </div>
                <div v-if="grid && row">
                    <h3>Observed work · {{ cell?.column }}</h3>
                    <p v-if="grid.partial">Partial evidence · visible work only</p>
                    <p v-if="!row.mapped">Outside scope</p>
                    <template v-else>
                        <p v-for="period in periods" :key="period">
                            <small>{{ stamp(grid.windows[period].after) }} → {{ stamp(grid.windows[period].through) }}</small
                            ><br />
                            {{ row[period].changes }} verified changes · {{ row[period].decisions }} decisions ·
                            {{ row[period].experiments + row[period].verifications }} checks
                        </p>
                    </template>
                </div>
            </div>
            <form v-if="draft" @submit.prevent="save()" @keydown.esc.stop.prevent="cancel">
                <fieldset :disabled="saving">
                    <legend>Edit intent and cases</legend>
                    <p>Leaving this tab discards the draft.</p>
                    <label>Title<input v-model.trim="draft.title" v-marker class="map-field" required :maxlength="MAP_LINE_MAX" /></label>
                    <label>Intent<textarea v-model="draft.intent" v-marker class="map-field" :maxlength="MAP_TEXT_MAX" /></label>
                    <label
                        >State<select v-model="draft.state">
                            <option>draft</option>
                            <option>active</option>
                            <option>parked</option>
                            <option v-if="draft.state === 'ended'">ended</option>
                        </select></label
                    >
                    <label
                        >Reason<textarea
                            v-model="draft.reason"
                            v-marker
                            class="map-field"
                            :maxlength="MAP_TEXT_MAX"
                            :required="draft.state === 'parked'"
                        />
                    </label>
                    <details v-if="!feature && grid?.features.length">
                        <summary>Linked features · {{ draft.features.length }}</summary>
                        <label v-for="item in grid.features" :key="item.id" class="feature">
                            <input
                                v-model="draft.features"
                                type="checkbox"
                                :value="item.id"
                                :disabled="draft.exclusions.some((out) => out.feature === item.id)"
                            />
                            {{ item.name }}
                        </label>
                    </details>
                    <div v-for="(item, i) in draft.cases" :key="item.id" class="comparison">
                        <label
                            >Case {{ i + 1 }}<input v-model.trim="item.title" v-marker class="map-field" required :maxlength="MAP_LINE_MAX"
                        /></label>
                        <label
                            >Conditions {{ i + 1 }}<input v-model="item.conditions" v-marker class="map-field" :maxlength="MAP_LINE_MAX"
                        /></label>
                    </div>
                    <div class="bar">
                        <button
                            type="button"
                            :disabled="draft.cases.length >= MAP_GOAL_CASES_MAX"
                            @click="draft.cases.push({ id: 'new-' + (draft.cases.length + 1), title: '', conditions: null })"
                        >
                            Add case
                        </button>
                        <button type="submit">Save goal</button>
                        <button type="button" @click="cancel">Cancel</button>
                    </div>
                </fieldset>
            </form>
            <template v-if="goal">
                <template v-if="goal.state === 'active' && !draft">
                    <button :aria-expanded="comparing" @click="emit('compare', !comparing)">
                        {{ comparing ? 'Hide next checks' : 'Compare next checks' }}
                    </button>
                    <p v-if="progress" role="status">{{ progress }}</p>
                    <NextQuestions
                        v-if="shortlist"
                        :reply="shortlist"
                        :goal="goal"
                        @evidence="(id, group, record) => matrix?.inspect_reading(id, group, record)"
                        @failed="emit('failed', $event)"
                    />
                </template>
                <template v-if="latest && !draft">
                    <button :aria-expanded="texts_open" @click="texts_open = !texts_open">
                        {{ texts_open ? 'Hide texts to hand on' : 'Texts to hand on' }}
                    </button>
                    <ApprovedTexts v-if="texts_open" :project="project" :goals="goal_titles" @failed="emit('failed', $event)" />
                </template>
                <h3>Case evidence · {{ latest ? 'all dates' : 'through this date' }}</h3>
                <GoalMatrix
                    ref="matrix"
                    @loaded="matrix_rev = $event"
                    :key="goal.id + goal.rev"
                    :fixed="goal"
                    :project="project"
                    :known_at="known_at"
                    @select="emit('select', $event)"
                    @inspect="(source, event) => emit('inspect', source, event)"
                    @failed="emit('failed', $event)"
                    @changed="check_notices"
                    @stale="message = 'Goal changed elsewhere. Reload goals before comparing cases.'"
                />
            </template>
            <aside v-if="latest && (notice_error || notices?.more || notices?.unavailable || invitations?.length || idea || related)">
                <h3>Possible next checks</h3>
                <p>These proposals leave past decisions in place.</p>
                <p v-if="notice_error">Notices unavailable. Reload goals to try again.</p>
                <p v-if="notices?.more || notices?.unavailable">Some project notices or their evidence are unavailable.</p>
                <article v-for="item in invitations" :key="item.key">
                    <h4>{{ item.branch.title }}</h4>
                    <button v-if="item.branch.kind === 'idea'" @click="show_idea(item.branch.id)">Show related idea</button>
                    <RevisitNotice :project="project" :notice="item" @open="open" @failed="emit('failed', $event)" />
                </article>
                <template v-if="question">
                    <h4>Idea · {{ question.state }} · {{ question.title }}</h4>
                    <p v-if="question.test">Proposed check · {{ question.test }}</p>
                    <a :href="FINDINGS_PAGE + idea_hash(project, question.id)">Open in IDEAS →</a>
                    <GoalEditor
                        :key="question.id + question.rev"
                        :idea="question"
                        :has_memory="!!on?.includes('shared_memory')"
                        :owner_page="FINDINGS_PAGE"
                        @refresh="show_idea(question.id)"
                        @failed="emit('failed', $event)"
                        @changed="check_notices"
                    />
                </template>
            </aside>
        </template>
    </section>
</template>

<style scoped>
.roadmap {
    padding: 14px;
    border-block: 1px solid var(--line);
    container-type: inline-size;
}
.roadmap :is(button, select, input, textarea, a) {
    min-height: 44px;
    scroll-margin-top: 150px;
}
.roadmap a {
    display: inline-flex;
    align-items: center;
    color: var(--fui-accent);
}
.bar {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-block: 8px;
}
.trail,
small {
    color: var(--rack-muted);
}
.comparison {
    display: grid;
    gap: 10px;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 19rem), 1fr));
    margin-block: 12px;
}
.comparison > div,
aside,
fieldset {
    min-width: 0;
    padding: 12px;
    background: var(--rack-base);
}
.intent {
    border-inline-start: 4px solid var(--fui-accent);
}
aside {
    border: 2px dashed var(--rack-muted);
}
h3,
h4 {
    margin: 6px 0;
    font-size: 17px;
}
label {
    display: grid;
    min-width: 0;
    gap: 4px;
}
fieldset {
    border: 1px solid var(--line);
}
summary,
.feature {
    min-height: 44px;
    align-content: center;
    cursor: pointer;
}
.feature {
    grid-template-columns: 24px 1fr;
    align-items: center;
}
</style>
