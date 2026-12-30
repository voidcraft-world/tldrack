<script setup lang="ts">
/**
 * FINDINGS on the findings page: one row per problem, however many reports it has, and the open problem beside the list
 * (`ProblemPane.vue`). When the bridge is asked, and what an outcome is worth: owned by `agent-rack/findings-client.ts` — see
 * the note there. What is a problem, the order and the search: owned by `problems-view.ts` — see the notes there.
 *
 * NOTHING IS GROUPED BY ITSELF. The operator selects rows and presses GROUP, or picks a file of groups and presses APPLY
 * (`GroupingFile.vue`). What looks alike is only offered.
 *
 * NOTHING IS RESOLVED BY ITSELF EITHER, also when its fix has landed: RESOLVE ALL FIXED takes two presses (`ResolveFixed.vue`). But a
 * START can say that its jobs merge and resolve by themselves, and a session can resolve what it shows has landed. SOLVED says so of
 * each.
 *
 * NOTHING IS FIXED BY ITSELF. FIX shows what it would start, and START starts it (`FixDesk.vue`). Where the fix of each problem
 * stands is the desk's to say. With a bridge that has no fix jobs the rows say where the problem stands, and have no FIX.
 *
 * A LIST THAT WAS NOT READ TO ITS END SAYS SO, above the rows and in every count. So does a list too long to draw at once.
 *
 * Every text here is whatever some session wrote: interpolated, never bound as HTML.
 */
import '../agent-rack/rack-panel-action.css';
import './boxes.css';
import { computed, defineAsyncComponent, reactive, ref, shallowRef, watch } from 'vue';

import { create_findings_owner, type FindingsCommand } from '../agent-rack/findings-client.ts';
import { readable_name, type SessionLabel } from '../agent-rack/findings-view.ts';
import { focus_text, show_on_rack } from '../agent-rack/rack-focus-ask.ts';
import { use_section_focus } from '../agent-rack/section-focus.ts';
import type { FixesView } from './fix-rows.ts';
import { PROBLEM_WORDS } from './fix-words.ts';
import { problem_subjects, resolve_ticked } from './problem-fixes.ts';
import ProblemPane from './ProblemPane.vue';
import {
    PROBLEM_VIEWS,
    STANDING_WORDS,
    at_least,
    counted,
    default_head,
    fix_text,
    group_problems,
    in_view,
    one_line,
    outcome_line,
    problem_with,
    problems_in,
    revs_of,
    search_problems,
    type Problem,
    type ProblemDraft,
    type ProblemOrder,
    type ProblemViewId,
} from './problems-view.ts';
import type { FixedRow } from './resolve-fixed.ts';
import { base_url, settled_send, use_late, use_live_rows, use_section } from './use-section.ts';

// Read once a file is picked, which most visits never do.
const GroupingFile = defineAsyncComponent(() => import('./GroupingFile.vue'));
// Read once a problem has a fix.
const ResolveFixed = defineAsyncComponent(() => import('./ResolveFixed.vue'));
// Beside the list, which does not wait for them.
const FixDesk = defineAsyncComponent(() => import('./FixDesk.vue'));
const FixState = defineAsyncComponent(() => import('./FixState.vue'));
// Read once a problem is opened with lessons on.
const MakeLesson = defineAsyncComponent(() => import('./MakeLesson.vue'));

/** Rows drawn at once: a store holds up to ten thousand findings. */
const ROWS_STEP = 100;

const props = defineProps<{
    /** The finding that another section asked to see. */
    target: string | null;
    /** LESSONS has a tab, so a problem can teach one, and it opens there. */
    has_lessons?: boolean;
}>();
const emit = defineEmits<{ gone: []; show_lesson: [id: string] }>();

const section = use_section(create_findings_owner, () => emit('gone'));
/** The last press was one of many from one box above the list, which says itself what came of it. */
const by_many = ref(false);
function act(command: FindingsCommand): void {
    if (command.do === 'send' || command.do === 'group') by_many.value = false;
    section.act(JSON.stringify(command));
}

const list = computed(() => section.view.value?.list ?? null);
const outcome = computed(() => section.view.value?.outcome ?? null);
const sending = computed(() => outcome.value?.status === 'sending');
const whole = computed(() => list.value?.whole === true);

// The section is folded when it starts, and when its switch went off and on.
watch(
    () => section.view.value !== undefined && list.value === null,
    (closed) => {
        if (!closed) return;
        act({ do: 'every' });
        if (props.target !== null) act({ do: 'read', id: props.target });
    },
    { immediate: true }
);
watch(
    () => props.target,
    (id) => {
        if (id !== null) act({ do: 'read', id });
    }
);

const late = use_late();

// ── the list ─────────────────────────────────────────────────────────────────

const live = use_live_rows();
const raw = ref(false);
const by_lineage = computed(() => new Map(live.value?.map((row) => [row.lineage, row])));
const rack_label: SessionLabel = (lineage, saved) => {
    const row = by_lineage.value.get(lineage);
    if (row && row.label !== row.session) return row.label;
    return readable_name(row?.session ?? saved);
};

const session_label: SessionLabel = (lineage, saved) => (raw.value ? saved : rack_label(lineage, saved));

const problems = computed(() => problems_in(list.value?.findings ?? []));
const view_id = ref<ProblemViewId>('waiting');
const view = computed(() => PROBLEM_VIEWS.find(({ id }) => id === view_id.value) ?? PROBLEM_VIEWS[0]);
const query = ref('');
const order = ref<ProblemOrder>('default');
const found = computed(() => search_problems(problems.value, query.value, rack_label));
const views = computed(() => PROBLEM_VIEWS.map((one) => ({ ...one, count: at_least(in_view(found.value, one).length, whole.value) })));
const listed = computed(() => in_view(found.value, view.value, order.value));
const most = ref(ROWS_STEP);
watch([view_id, query, order], () => (most.value = ROWS_STEP));

const day = (at: number): string => new Date(at * 1000).toLocaleDateString(undefined, { dateStyle: 'medium' });
function days(problem: Problem): string {
    if (order.value === 'recent')
        return new Date(problem.last * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
    const [first, last] = [day(problem.first), day(problem.last)];
    return first === last ? first : `${first} to ${last}`;
}
/** The problems as what a fix job is about, and those in the view. */
const subjects = computed(() => problem_subjects(problems.value));
const listed_ids = computed(() => listed.value.map(({ id }) => id));
/** What is said beside a fix, by its `ref`. Empty while it is not known, and with a bridge that cannot tell. */
const landed_words = shallowRef<ReadonlyMap<string, string>>(new Map());
/** Some problem had a fix. It stays, so that the box can say what came of the last one. */
const has_fixes = ref(false);
watch(
    () => problems.value.some(({ fix }) => fix !== null),
    (some) => (has_fixes.value ||= some),
    { immediate: true }
);
/** Where the fix of each problem stands. Null with a bridge that has no fix jobs, and until they were read. */
const fixes = shallowRef<FixesView | null>(null);
/** The pull requests of fix jobs that are worth asking about too. */
const pulls = shallowRef<readonly string[]>([]);
/** The problems that FIX was pressed for. */
const to_fix = shallowRef<readonly string[] | null>(null);
function ask_fix(ids: readonly string[] | null): void {
    // The box that is sending has to hear what came of it.
    if (fixes.value?.acting !== 'start') to_fix.value = ids;
}
const rows = computed(() =>
    listed.value.slice(0, most.value).map((problem) => ({
        id: problem.id,
        reports: problem.reports,
        line: one_line(problem.findings[0].description),
        standing: problem.standing,
        progress: fixes.value?.rows.get(problem.id) ?? null,
        fix: problem.fix && fix_text(problem.fix.ref),
        landed: (problem.fix && landed_words.value.get(problem.fix.ref)) ?? null,
        places: problem.places.slice(0, 2).map(({ lineage, label }) => session_label(lineage, label)),
        more_places: Math.max(0, problem.places.length - 2),
        days: days(problem),
        settled: problem.settled === null ? null : day(problem.settled),
        by_agent: problem.by_agent,
        groupable: problem.knows_groups && !problem.headless,
    }))
);

// ── the open problem ─────────────────────────────────────────────────────────

/** The report being read says which problem is open, so it stays open when it is grouped elsewhere. */
const reading = computed(() => list.value?.detail ?? null);
const open = computed(() => problem_with(problems.value, reading.value?.id));

const root = ref<HTMLElement | null>(null);
const { entering, leaving } = use_section_focus(root, {
    reading: () => reading.value?.id,
    head: '.problems__search',
    title: '.pane__title',
    row: (id) => `[data-problem="${id}"]`,
});
function open_problem(id: string): void {
    if (open.value?.id === id) return;
    entering();
    // What came of a press on another problem would read as this one's.
    act({ do: 'clear' });
    act({ do: 'read', id });
}
function close_problem(): void {
    leaving(open.value?.id ?? '');
    act({ do: 'unread' });
}
// What it looks like is asked once for each problem that is opened, never on a poll.
watch(
    () => (open.value?.knows_groups && !open.value.headless ? open.value.id : null),
    (id) => {
        if (id !== null) act({ do: 'match', id });
    }
);
/** The known problems that the open one looks like, as they are held here, without itself. */
const alike = computed(() => {
    const said = list.value?.alike;
    const id = open.value?.id;
    if (id === undefined || said?.id !== id) return [];
    const matches = said.matches.flatMap(({ id: like, strength }) => {
        const problem = problem_with(problems.value, like);
        return problem && problem.id !== id ? [{ problem, strength }] : [];
    });
    return [...new Map(matches.map((match) => [match.problem.id, match])).values()];
});

/** Text being written, by the finding it was begun on. It outlives a closed pane, and a head that is grouped elsewhere. */
const drafts = reactive(new Map<string, ProblemDraft>());
const draft_id = computed(() => open.value?.findings.find(({ id }) => drafts.has(id))?.id ?? open.value?.id ?? '');
const draft = computed({
    get: () => drafts.get(draft_id.value),
    set: (next) => void (next ? drafts.set(draft_id.value, next) : drafts.delete(draft_id.value)),
});

// By what it says, not by reference: every payload is a new object, and a settled outcome stays in it.
watch(
    () => outcome.value && `${outcome.value.action} ${outcome.value.target} ${outcome.value.rev} ${outcome.value.status}`,
    () => {
        const now = outcome.value;
        if (now?.status !== 'done') return;
        const problem = problem_with(problems.value, now.target);
        if (now.action === 'link' || now.action === 'ungroup') {
            // The operator's own press moved it, so what they are writing still stands on what they read.
            for (const [id, held] of drafts) if (problem?.findings.some((one) => one.id === id)) held.revs = revs_of(problem);
        } else {
            for (const { id } of problem?.findings ?? []) drafts.delete(id);
        }
        if (now.batch) selected.value = [];
    }
);

// ── grouping ─────────────────────────────────────────────────────────────────

/** Selected rows by id. A search or another view does not drop one: the bar names every one that would be joined. */
const selected = ref<string[]>([]);
const chosen = computed(() => problems.value.filter(({ id }) => selected.value.includes(id)));
const fixable = computed(() => chosen.value.filter(({ id }) => fixes.value?.rows.get(id)?.can_fix).map(({ id }) => id));
const untick = (ids: readonly string[]): void => void (selected.value = selected.value.filter((id) => !ids.includes(id)));
const picked = ref<string | null>(null);
const under = computed({
    get: () => (chosen.value.some(({ id }) => id === picked.value) ? picked.value : default_head(chosen.value)),
    set: (id) => (picked.value = id),
});
const group_error = ref('');
watch(selected, () => (group_error.value = ''));
function select_both(id: string): void {
    selected.value = [...new Set([...chosen.value.map((problem) => problem.id), ...(open.value ? [open.value.id] : []), id])];
}
function group(): void {
    const made = group_problems(chosen.value, under.value);
    group_error.value = made.ok ? '' : made.error;
    if (made.ok) act(made.command);
}

/** The file of groups that was picked, and which pick it was: the same file picked again is read again. */
const picked_file = shallowRef<{ file: File; pick: number } | null>(null);
const file_input = ref<HTMLInputElement | null>(null);
const file_button = ref<HTMLButtonElement | null>(null);
function pick_file(): void {
    const input = file_input.value;
    const file = input?.files?.[0];
    if (!input || !file) return;
    picked_file.value = { file, pick: (picked_file.value?.pick ?? 0) + 1 };
    input.value = '';
}
function close_file(): void {
    picked_file.value = null;
    file_button.value?.focus();
}
const send_settled = settled_send(
    (command: FindingsCommand) => {
        act(command);
        if (sending.value) by_many.value = true;
    },
    () => sending.value,
    () => outcome.value
);
const settle_fixed = (rows: readonly FixedRow[], on_row: () => boolean) => resolve_ticked(rows, problems.value, send_settled, on_row);

// ── what is said, and the rack ───────────────────────────────────────────────

/** An outcome is said in the pane when it is about the open problem, else here. */
const in_pane = computed(() => {
    const target = outcome.value?.target;
    return open.value?.findings.some(({ id }) => id === target) === true;
});
const said = computed(() =>
    outcome.value && !by_many.value && (outcome.value.batch || !in_pane.value) ? outcome_line(outcome.value) : ''
);

const focused = ref('');
async function show_session(session: string, label: string): Promise<void> {
    focused.value = '';
    focused.value = focus_text(await show_on_rack(session, { base_url }), label);
}
</script>

<template>
    <div ref="root" class="problems">
        <p v-if="!list" class="problems__note" role="status">
            {{ late ? 'The bridge has not answered for this section. An older bridge does not have it.' : 'reading…' }}
        </p>
        <p v-else-if="list.status === 'missing'" class="problems__note" role="status">
            This bridge has no findings route. Update it to read findings here.
        </p>
        <template v-else>
            <div class="problems__bar">
                <div class="problems__views" role="group" aria-label="Which problems">
                    <button
                        v-for="one in views"
                        :key="one.id"
                        type="button"
                        class="problems__view rack-panel-action"
                        :data-view="one.id"
                        :aria-pressed="one.id === view_id"
                        @click="view_id = one.id"
                    >
                        {{ one.label }}<template v-if="list.status !== 'loading'"> · {{ one.count }}</template>
                    </button>
                </div>
                <input
                    v-model="query"
                    class="problems__search rack-panel-input"
                    type="search"
                    aria-label="Search the reports"
                    placeholder="Search the reports"
                    autocomplete="off"
                    spellcheck="false"
                />
                <label class="problems__sort">
                    Sort
                    <select v-model="order" class="rack-panel-input">
                        <option value="default">
                            {{ view.id === 'solved' || view.id === 'dismissed' ? 'Latest decision' : 'Review order' }}
                        </option>
                        <option value="recent">Most recent</option>
                    </select>
                </label>
                <button
                    type="button"
                    class="rack-panel-action problems__view"
                    :aria-pressed="raw"
                    data-act="session-ids"
                    title="Show the original session names for debugging"
                    @click="raw = !raw"
                >
                    SESSION IDS
                </button>
                <button
                    ref="file_button"
                    type="button"
                    class="rack-panel-action"
                    title="A JSON file that says which findings are one bug. It is read in this page, and joins nothing until APPLY."
                    :disabled="sending"
                    @click="file_input?.click()"
                >
                    GROUP FROM A FILE
                </button>
                <input ref="file_input" type="file" accept=".json,application/json" aria-label="Grouping file" hidden @change="pick_file" />
            </div>
            <p v-if="focused" class="problems__note" role="status">{{ focused }}</p>
            <p v-if="list.status === 'failed'" class="problems__note problems__note--bad" role="alert">
                <template v-if="whole">Could not read the findings again: {{ list.error }}. This is what was read before.</template>
                <template v-else>Some findings could not be read: {{ list.error }}. This list is not whole.</template>
                Trying again.
            </p>

            <FixDesk
                v-if="list.status !== 'loading'"
                :words="PROBLEM_WORDS"
                :subjects="subjects"
                :listed="listed_ids"
                :whole="whole"
                :landed="landed_words"
                :asked="to_fix"
                @fixes="fixes = $event"
                @pulls="pulls = $event"
                @ask="ask_fix"
                @queued="untick"
            />
            <ResolveFixed
                v-if="has_fixes"
                :words="PROBLEM_WORDS"
                :subjects="subjects"
                :also="pulls"
                :whole="whole"
                :sending="sending"
                :settle="settle_fixed"
                @landed="landed_words = $event"
            />
            <GroupingFile
                v-if="picked_file"
                :key="picked_file.pick"
                :file="picked_file.file"
                :problems="problems"
                :whole="whole"
                :sending="sending"
                :send="send_settled"
                @close="close_file"
            />
            <div v-if="selected.length" class="problems__group" role="group" aria-label="Selected problems">
                <b>{{ counted(chosen.length, 'problem') }} selected</b>
                <label v-if="chosen.length > 1" class="problems__under">
                    Join them under
                    <select v-model="under" class="rack-panel-input">
                        <option v-for="problem in chosen" :key="problem.id" :value="problem.id">
                            {{ one_line(problem.findings[0].description, 120) }}
                        </option>
                    </select>
                </label>
                <span v-else class="problems__note">Select the others that report the same bug.</span>
                <button type="button" class="rack-panel-action" data-act="group" :disabled="sending || chosen.length < 2" @click="group">
                    GROUP
                </button>
                <button v-if="fixable.length" type="button" class="rack-panel-action" data-act="fix-ticked" @click="ask_fix(fixable)">
                    FIX {{ fixable.length }}
                </button>
                <button type="button" class="rack-panel-action" :disabled="sending" @click="selected = []">CLEAR</button>
                <span v-if="group_error" class="problems__note problems__note--bad" role="alert">{{ group_error }}</span>
            </div>
            <p
                v-if="said"
                class="problems__note problems__said"
                :class="{ 'problems__note--warn': !sending && outcome?.status !== 'done' }"
                role="status"
            >
                {{ said }}
            </p>

            <div class="problems__columns" :class="{ 'problems__columns--open': reading }">
                <div class="problems__list">
                    <p v-if="list.status === 'loading'" class="problems__note">reading every finding…</p>
                    <p v-else-if="!rows.length" class="problems__note" role="status">
                        {{
                            query.trim() ? 'Nothing here has all of these words.' : whole ? view.empty : 'None among those that were read.'
                        }}
                    </p>
                    <ul v-else class="problems__rows">
                        <li v-for="row in rows" :key="row.id" class="problems__row" :class="{ 'problems__row--open': row.id === open?.id }">
                            <label class="problems__tick">
                                <input
                                    v-model="selected"
                                    type="checkbox"
                                    class="problems__check"
                                    :value="row.id"
                                    :disabled="!row.groupable"
                                    :aria-label="`Select: ${row.line}`"
                                />
                            </label>
                            <button
                                type="button"
                                class="problems__open"
                                :data-problem="row.id"
                                :aria-current="row.id === open?.id"
                                @click="open_problem(row.id)"
                            >
                                <span class="problems__line">{{ row.line }}</span>
                                <span class="problems__details">
                                    <span class="problems__standing" :data-standing="row.standing" :data-stage="row.progress?.stage">{{
                                        row.progress?.word ?? STANDING_WORDS[row.standing]
                                    }}</span>
                                    <span class="problems__reports"
                                        ><span class="problems__count">{{ row.reports }}</span>
                                        {{ row.reports === 1 ? 'report' : 'reports' }}</span
                                    >
                                    <span class="problems__meta">
                                        {{ row.places.join(', ') }}{{ row.more_places ? ` and ${row.more_places} more` : '' }} ·
                                        {{ row.days }}
                                        <template v-if="view.id === 'solved'">
                                            · resolved {{ row.settled ?? 'on an unknown day' }} ·
                                            {{ row.fix ? `by ${row.fix}` : 'no fix recorded'
                                            }}{{ row.by_agent ? ' · resolved by an agent' : row.progress?.by_itself ? ' · by itself' : '' }}
                                        </template>
                                        <template v-else-if="row.fix">
                                            · fix {{ row.fix }}{{ row.landed ? ` · ${row.landed}` : ''
                                            }}{{ row.progress?.is_aside ? ' · set aside' : '' }}</template
                                        >
                                    </span>
                                </span>
                            </button>
                            <FixState
                                v-if="fixes && row.progress"
                                :words="PROBLEM_WORDS"
                                class="problems__fix"
                                :class="{ 'problems__fix--line': row.progress.jobs.length || row.progress.short }"
                                :fix="row.progress"
                                :line="row.line"
                                :acting="fixes.acting"
                                :live="live"
                                :session_label="session_label"
                                :landed="landed_words"
                                @fix="ask_fix([row.id])"
                                @stop="fixes.stop"
                                @finish="fixes.finish"
                                @show_session="show_session"
                            />
                        </li>
                    </ul>
                    <button v-if="listed.length > most" type="button" class="rack-panel-action problems__more" @click="most += ROWS_STEP">
                        SHOW MORE · {{ listed.length - most }} NOT SHOWN
                    </button>
                </div>

                <ProblemPane
                    v-if="open && reading"
                    v-model:draft="draft"
                    :problem="open"
                    :reading="reading"
                    :outcome="in_pane ? outcome : null"
                    :sending="sending"
                    :alike="alike"
                    :live="live"
                    :session_label="session_label"
                    :word="fixes?.rows.get(open.id)?.word"
                    @act="act"
                    @close="close_problem"
                    @select_both="select_both"
                    @show_session="show_session"
                >
                    <FixState
                        v-if="fixes?.rows.get(open.id)"
                        full
                        :words="PROBLEM_WORDS"
                        :fix="fixes.rows.get(open.id)!"
                        :line="one_line(open.findings[0].description)"
                        :acting="fixes.acting"
                        :live="live"
                        :session_label="session_label"
                        :landed="landed_words"
                        @fix="ask_fix([open.id])"
                        @stop="fixes.stop"
                        @finish="fixes.finish"
                        @show_session="show_session"
                    />
                    <MakeLesson
                        v-if="has_lessons"
                        :id="open.id"
                        :key="open.id"
                        :reports="open.reports"
                        :live="live"
                        @show_lesson="emit('show_lesson', $event)"
                        @show_session="show_session"
                    />
                </ProblemPane>
                <section v-else-if="reading" class="problems__absent">
                    <p class="pane__title problems__note" tabindex="-1" role="status">
                        {{
                            reading.status === 'gone'
                                ? 'That finding is not in the store.'
                                : list.status === 'loading'
                                  ? 'reading…'
                                  : 'That finding is not among those that were read.'
                        }}
                    </p>
                    <button type="button" class="rack-panel-action" @click="close_problem">CLOSE</button>
                </section>
            </div>
        </template>
    </div>
</template>

<style scoped>
.problems {
    margin-top: 12px;
    font-size: 14px;
}
.problems :deep(.rack-panel-action) {
    min-height: 28px;
    padding: 3px 10px;
    font-size: 11.5px;
}
.problems :deep(.rack-panel-action:disabled) {
    cursor: not-allowed;
    opacity: 0.45;
}
@media (prefers-color-scheme: light) {
    .problems :deep(.rack-panel-input) {
        border-color: color-mix(in srgb, var(--rack-muted) 60%, transparent);
        background: var(--rack-surface);
    }
}
.problems :deep(.rack-panel-input::placeholder) {
    color: var(--rack-muted);
    opacity: 1;
}
.problems__bar,
.problems__views,
.problems__group {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
}
.problems__bar {
    justify-content: space-between;
    margin-bottom: 8px;
}
.problems__sort {
    display: flex;
    align-items: center;
    gap: 6px;
    color: var(--rack-muted);
}
.problems__sort select {
    width: auto;
    min-height: 30px;
    color: var(--rack-text);
}
.problems__search {
    flex: 1 1 200px;
    max-width: 360px;
    margin-left: auto;
    min-height: 30px;
}
@media (max-width: 599.98px) {
    .problems__search {
        margin-left: 0;
    }
}
.problems__view[aria-pressed='true'] {
    background: var(--rack-raised);
    color: var(--rack-text);
}
.problems__under {
    display: flex;
    flex: 1 1 320px;
    align-items: center;
    gap: 6px;
    white-space: nowrap;
}
.problems__under select {
    max-width: 560px;
    min-height: 28px;
}
/* The list of a select is the system's own, on its own paper. */
.problems__sort option,
.problems__under option {
    background: var(--rack-surface);
    color: var(--rack-text);
}
.problems__note {
    margin: 6px 2px;
    color: var(--rack-muted);
}
.problems__note--warn {
    color: var(--fui-warn);
}
.problems__note--bad {
    color: var(--fui-bad, #ff7b72);
}
.problems__columns {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    align-items: start;
    gap: 16px;
}
@media (min-width: 1000px) {
    .problems__columns--open {
        grid-template-columns: minmax(340px, 2fr) minmax(0, 3fr);
    }
}
/* Too narrow for both: the open problem comes first. */
@media (max-width: 999.98px) {
    .problems__columns--open .problems__list {
        order: 1;
    }
}
.problems__rows {
    margin: 0;
    padding: 0;
    list-style: none;
    background: var(--rack-surface);
    border: 1px solid color-mix(in srgb, var(--rack-muted) 30%, transparent);
    border-radius: 6px;
}
.problems__row {
    display: flex;
    flex-wrap: wrap;
    gap: 0 8px;
    padding: 0 12px;
}
.problems__row + .problems__row {
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 25%, transparent);
}
.problems__row--open {
    background: var(--rack-raised);
    box-shadow: inset 3px 0 0 var(--fui-accent);
}
.problems__tick {
    flex: none;
    padding-top: 16px;
}
.problems__check {
    display: block;
    width: 16px;
    margin: 0;
    accent-color: var(--fui-accent);
}
.problems__open {
    display: grid;
    flex: 1 1 0;
    grid-template-columns: minmax(0, 1fr);
    gap: 5px;
    min-width: 0;
    padding: 12px 0;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.problems__open:hover .problems__line {
    text-decoration: underline;
}
.problems__details {
    display: flex;
    flex-wrap: wrap;
    gap: 3px 14px;
    color: var(--rack-muted);
    font-size: 13px;
    overflow-wrap: anywhere;
}
.problems__reports {
    font-variant-numeric: tabular-nums;
}
.problems__line {
    display: -webkit-box;
    overflow: hidden;
    font-size: 17px;
    font-weight: 600;
    line-height: 1.4;
    overflow-wrap: anywhere;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
}
.problems__standing {
    font-weight: 600;
    white-space: nowrap;
}
.problems__standing[data-standing='came_back'] {
    color: var(--fui-bad, #ff7b72);
}
.problems__standing[data-stage='working'] {
    color: var(--fui-accent);
}
.problems__standing[data-standing='fix_waits']:not([data-stage='todo'], [data-stage='working']),
.problems__standing[data-stage='ready'] {
    color: var(--color-accent-green, #93ffd4);
}
.problems__fix {
    align-self: center;
    padding: 6px 0;
}
/* What a job says is longer than a button, and goes under the text. */
.problems__fix--line {
    box-sizing: border-box;
    flex: 1 0 100%;
    padding: 0 0 8px 24px;
}
.problems__more {
    margin: 10px 8px;
}
/* A phone: a row is one column, and every press is as large as a finger. */
@media (max-width: 599.98px) {
    .problems :deep(.rack-panel-action),
    .problems :deep(select),
    .problems :deep(.pane__link),
    .problems__search {
        min-width: 44px;
        min-height: 44px;
    }
    .problems__row {
        align-items: center;
        padding-bottom: 6px;
    }
    .problems__open {
        flex: 1 0 100%;
        order: -1;
    }
    .problems__tick {
        display: grid;
        width: 44px;
        height: 44px;
        padding: 0;
        place-items: center;
    }
    .problems__check {
        width: 20px;
        height: 20px;
    }
    .problems__fix {
        flex: 1 1 0;
        min-width: 0;
        padding: 0;
    }
}
.problems__absent {
    padding: 12px 16px;
    background: var(--rack-surface);
}
</style>
