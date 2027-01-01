<script setup lang="ts">
/**
 * FINDINGS on the findings page: one row per problem, however many reports it has (`ProblemRow.vue`), and the open problem beside
 * the list (`ProblemPane.vue`). When the bridge is asked, and what an outcome is worth: owned by `agent-rack/findings-client.ts` — see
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
 * A PRESS IN A ROW TAKES THE ROW AWAY, so what came of it is said in a line of its own at the foot of the window, which moves
 * nothing and has UNDO where that is honest. Which presses a row has, and what one press sends: owned by `row-decisions.ts`.
 *
 * WHAT IS WANTED NOW AND THEN IS IN THE MENU: the other lists, the order, Select mode, the session names, a file of groups and the
 * presses on the whole queue. A list that is picked there is drawn beside the others while it is open.
 *
 * A LIST THAT WAS NOT READ TO ITS END SAYS SO, above the rows and in every count. So does a list too long to draw at once.
 *
 * Every text here is whatever some session wrote: interpolated, never bound as HTML.
 */
import '../agent-rack/rack-panel-action.css';
import './boxes.css';
import { computed, defineAsyncComponent, nextTick, reactive, ref, shallowRef, watch } from 'vue';

import type { FindingDecision } from '@tldrack/schemas/findings.ts';

import { create_findings_owner, type FindingsCommand } from '../agent-rack/findings-client.ts';
import { readable_name, type SessionLabel } from '../agent-rack/findings-view.ts';
import { focus_text, show_on_rack } from '../agent-rack/rack-focus-ask.ts';
import { use_section_focus } from '../agent-rack/section-focus.ts';
import { mdiCancel, mdiCheck, mdiClockOutline, mdiClose, mdiInboxOutline, mdiText, mdiUndo, mdiWrench } from '../config/icons.ts';
import type { FixesView, SubjectFix } from './fix-rows.ts';
import { PROBLEM_WORDS } from './fix-words.ts';
import MoreMenu from './MoreMenu.vue';
import PathIcon from './PathIcon.vue';
import { problem_subjects, resolve_ticked } from './problem-fixes.ts';
import ProblemPane from './ProblemPane.vue';
import ProblemRow from './ProblemRow.vue';
import {
    PROBLEM_VIEWS,
    at_least,
    change_since,
    counted,
    default_head,
    group_problems,
    in_view,
    one_line,
    outcome_line,
    problem_with,
    problems_in,
    revs_of,
    search_problems,
    seen_in_pulls,
    title_of,
    type Problem,
    type ProblemDraft,
    type ProblemOrder,
    type ProblemViewId,
    type ReadRevs,
    type ReviewOf,
} from './problems-view.ts';
import type { FixedRow } from './resolve-fixed.ts';
import { DECISION_WORDS, can_undo, decide, undo } from './row-decisions.ts';
import { base_url, settled_send, use_late, use_live_rows, use_section } from './use-section.ts';

// Read once a file is picked, which most visits never do.
const GroupingFile = defineAsyncComponent(() => import('./GroupingFile.vue'));
// Read once a problem has a fix.
const ResolveFixed = defineAsyncComponent(() => import('./ResolveFixed.vue'));
// Beside the list, which does not wait for them.
const FixDesk = defineAsyncComponent(() => import('./FixDesk.vue'));
// Read once a problem is opened with lessons on.
const MakeLesson = defineAsyncComponent(() => import('./MakeLesson.vue'));

/** Rows drawn at once: a store holds up to ten thousand findings. */
const ROWS_STEP = 100;

const props = defineProps<{
    /** The finding that another section asked to see. */
    target: string | null;
    /** LESSONS has a tab, so a problem can teach one, and it opens there. */
    has_lessons?: boolean;
    /** The page can draw a review's report, so a problem that a review found can show it. */
    reviews_on?: boolean;
    /** The finding that the page was asked to show. `at` is another one for each ask, so the same finding can be asked for twice. */
    ask?: { finding: string; at: number } | null;
}>();
const emit = defineEmits<{ gone: []; show_lesson: [id: string]; show_review: [review: ReviewOf] }>();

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
        take_ask();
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
/** Where the fix of each problem stands. Null with a bridge that has no fix jobs, and until they were read. */
const fixes = shallowRef<FixesView | null>(null);
/** The bridge was asked for its fix jobs. */
const answered = ref(false);
/** It has none to read, so no decision ends one. */
const without_jobs = ref(false);
function jobs_answered(without: boolean): void {
    answered.value = true;
    without_jobs.value = without;
}
const has_fixing = computed(() => fixes.value !== null || !answered.value);
const stages = computed(() => fixes.value?.rows ?? null);
const progress_of = (id: string): SubjectFix | null => stages.value?.get(id) ?? null;

const VIEW_ICONS: Readonly<Record<ProblemViewId, string>> = {
    waiting: mdiInboxOutline,
    fixing: mdiWrench,
    solved: mdiCheck,
    deferred: mdiClockOutline,
    dismissed: mdiCancel,
    all: mdiText,
};
const view_id = ref<ProblemViewId>('waiting');
const view = computed(
    () => PROBLEM_VIEWS.find(({ id }) => id === view_id.value && (id !== 'fixing' || has_fixing.value)) ?? PROBLEM_VIEWS[0]
);
const query = ref('');
const order = ref<ProblemOrder>('default');
const found = computed(() => search_problems(problems.value, query.value, rack_label));
const views = computed(() =>
    PROBLEM_VIEWS.filter(({ id }) => id !== 'fixing' || has_fixing.value).map((one) => ({
        ...one,
        // Until the jobs were read nobody knows how many are at work.
        count:
            list.value?.status === 'loading' || (one.id === 'fixing' && !fixes.value)
                ? ''
                : at_least(in_view(found.value, one, 'default', stages.value).length, whole.value),
    }))
);
/** The lists in the bar: those that are always there, and the one from the menu that is open. */
const shown_views = computed(() => views.value.filter(({ id, more }) => !more || id === view.value.id));
const more_views = computed(() => views.value.filter(({ more }) => more));
/** LATER → Later: a line of the menu is no button of the bar. */
const in_words = (label: string): string => label.slice(0, 1) + label.slice(1).toLowerCase();
/** An agent that fixes one of them has asked the operator something. */
const asks = computed(() => [...(stages.value?.values() ?? [])].some(({ jobs }) => jobs.some(({ session }) => session?.now === 'asks')));
const listed = computed(() => in_view(found.value, view.value, order.value, stages.value));
const most = ref(ROWS_STEP);
watch([view_id, query, order], () => {
    most.value = ROWS_STEP;
    notice.value = null;
});
/** What a search finds in the lists that are not open. */
const elsewhere = computed(() => (query.value.trim() && view.value.id !== 'all' ? found.value.length - listed.value.length : 0));

const menu = ref<InstanceType<typeof MoreMenu> | null>(null);
const menu_open = ref(false);
/** Where the desk and RESOLVE ALL FIXED draw their presses: owned by `FixDesk.vue` — see the note there. */
const bar_spot = ref<HTMLElement | null>(null);
const more_spot = ref<HTMLElement | null>(null);
function show_view(id: ProblemViewId): void {
    view_id.value = id;
    menu.value?.close();
}
function toggle_order(): void {
    order.value = order.value === 'recent' ? 'default' : 'recent';
    menu.value?.close();
}
function toggle_raw(): void {
    raw.value = !raw.value;
    menu.value?.close();
}

/** The problems as what a fix job is about, and those in the view. */
const subjects = computed(() => problem_subjects(problems.value));
const listed_ids = computed(() => listed.value.map(({ id }) => id));
/** What is said beside a fix, by its `ref`. Empty while it is not known, and with a bridge that cannot tell. */
const landed_words = shallowRef<ReadonlyMap<string, string>>(new Map());
/** The pull requests that the unsettled ones were found in: whether one was closed says what its bug is worth. */
const seen_pulls = computed(() => [
    ...new Set(problems.value.flatMap((one) => (one.state === 'open' || one.state === 'deferred' ? seen_in_pulls(one) : []))),
]);
/** Some problem had a pull request. It stays, so that the box can say what came of the last one. */
const has_fixes = ref(false);
watch(
    () => seen_pulls.value.length > 0 || problems.value.some(({ fix }) => fix !== null),
    (some) => (has_fixes.value ||= some),
    { immediate: true }
);
/** The pull requests of fix jobs that are worth asking about too. */
const pulls = shallowRef<readonly string[]>([]);
const worth_asking = computed(() => [...pulls.value, ...seen_pulls.value]);
/** The problems that FIX was pressed for. */
const to_fix = shallowRef<readonly string[] | null>(null);
function ask_fix(ids: readonly string[] | null): void {
    // The box that is sending has to hear what came of it.
    if (fixes.value?.acting !== 'start') to_fix.value = ids;
}
const rows = computed(() => listed.value.slice(0, most.value));

// ── the open problem ─────────────────────────────────────────────────────────

/** The report being read says which problem is open, so it stays open when it is grouped elsewhere. */
const reading = computed(() => list.value?.detail ?? null);
const open = computed(() => problem_with(problems.value, reading.value?.id));

const root = ref<HTMLElement | null>(null);
const { entering, leaving, focus_on } = use_section_focus(root, {
    reading: () => reading.value?.id,
    head: '.problems__search',
    title: '.pane__title',
    row: (id) => `[data-problem="${id}"]`,
});
function open_problem(id: string): void {
    if (open.value?.id === id) return;
    notice.value = null;
    entering();
    // What came of a press on another problem would read as this one's.
    act({ do: 'clear' });
    act({ do: 'read', id });
}
/** The last ask that was shown. */
let asked_at: number | null = null;
/** It is on its way: until the list was read there is only a line that says so, and that line goes away with the focus in it. */
let awaited: string | null = null;
function take_ask(): void {
    if (!props.ask || props.ask.at === asked_at) return;
    asked_at = props.ask.at;
    const { finding } = props.ask;
    if (reading.value?.id === finding) {
        void focus_on('.pane__title');
        return;
    }
    entering();
    awaited = finding;
    act({ do: 'clear' });
    act({ do: 'read', id: finding });
}
watch(
    () => (open.value ? reading.value?.id : undefined),
    async (id) => {
        if (id === undefined) return;
        const is_awaited = id === awaited;
        awaited = null;
        await nextTick();
        if (is_awaited && document.activeElement === document.body) void focus_on('.pane__title');
    }
);
watch(
    () => props.ask?.at,
    () => {
        // Before the list is there, its start takes it.
        if (list.value !== null) take_ask();
    }
);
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
const draft_of = ({ id, findings }: Problem): string => findings.find((one) => drafts.has(one.id))?.id ?? id;
const draft_id = computed(() => (open.value ? draft_of(open.value) : ''));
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
        } else if (!by_many.value) {
            // What was written went with the press. A box above the list sends reasons of its own, and a row sees to its own (`settle_drafts`).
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
/** Every row shows its box, which otherwise needs the pointer over it. */
const picking = ref(false);
function pick_rows(): void {
    picking.value = !picking.value;
    if (!picking.value) selected.value = [];
    menu.value?.close();
}
function end_picking(): void {
    picking.value = false;
    selected.value = [];
    menu.value?.focus();
}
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
function ask_file(): void {
    file_input.value?.click();
    menu.value?.close();
}
function pick_file(): void {
    const input = file_input.value;
    const file = input?.files?.[0];
    if (!input || !file) return;
    picked_file.value = { file, pick: (picked_file.value?.pick ?? 0) + 1 };
    input.value = '';
}
function close_file(): void {
    picked_file.value = null;
    menu.value?.focus();
}
/** RESOLVE ALL FIXED may have been pressed in the menu. That is closed by now, and the button in it is gone. */
function fixed_closed(): void {
    if (document.activeElement === document.body) menu.value?.focus();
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

// ── one press ────────────────────────────────────────────────────────────────

/** What came of a press in a row, and what UNDO takes back: the problem as the press left it. */
interface Notice {
    text: string;
    ok: boolean;
    undo: { id: string; revs: ReadRevs } | null;
}
const notice = shallowRef<Notice | null>(null);
const notice_line = ref<HTMLElement | null>(null);
async function say(next: Notice): Promise<void> {
    notice.value = next;
    // The button that was pressed went away with its row.
    await nextTick();
    if (document.activeElement === document.body) notice_line.value?.focus({ preventScroll: true });
}
const failed = (text: string): Notice => ({ text, ok: false, undo: null });
async function send_one(problem: Problem, decision: FindingDecision, made: ReturnType<typeof decide>, undoes: boolean): Promise<Notice> {
    if (!made.ok) return failed(made.error);
    const result = await send_settled({ do: 'send', action: made.action });
    if (result === null) return failed('Nothing was sent, because another press is out. Try again.');
    if (result.status !== 'done') return failed(outcome_line(result));
    untick([problem.id]);
    const { moved } = DECISION_WORDS[decision];
    const now = problem_with(problems.value, problem.id);
    if (undoes && now) return { text: moved, ok: true, undo: { id: now.id, revs: revs_of(now) } };
    return { text: decision === 'reopen' ? moved : `${moved} REOPEN is there.`, ok: true, undo: null };
}
type Written = ReadonlyMap<string, string>;
/** `written`: the drafts that it settles. */
async function press_one(
    problem: Problem,
    decision: FindingDecision,
    made: ReturnType<typeof decide>,
    written: Written = new Map()
): Promise<void> {
    if (sending.value) return;
    notice.value = null;
    const said = await send_one(problem, decision, made, can_undo(problem, decision, progress_of(problem.id), without_jobs.value));
    if (said.ok) settle_drafts(problem, written);
    await say(said);
}
/**
 * What was written when a row was pressed went with the press. What was written since, also before UNDO, stays, and stands on what the
 * press made of the problem: it is the operator's own move. Where the problem had moved already, that still has to be read.
 */
function settle_drafts(before: Problem, written: Written): void {
    const now = problem_with(problems.value, before.id);
    for (const { id } of before.findings) {
        const held = drafts.get(id);
        if (!held) continue;
        if (held.text === written.get(id)) drafts.delete(id);
        else if (now && change_since(held.revs, before) === null) held.revs = revs_of(now);
    }
}
/** What was written where it is open goes with a press in its row. When the problem moved since, nothing is sent: it says so there. */
function decide_row(problem: Problem, decision: FindingDecision): void {
    const written = drafts.get(draft_of(problem));
    const all: Written = new Map(problem.findings.map(({ id }) => [id, drafts.get(id)?.text ?? '']));
    if (!written?.text.trim() || change_since(written.revs, problem) === null)
        void press_one(problem, decision, decide(problem, decision, written?.text), all);
    else if (open.value?.id === problem.id) void focus_on('.pane__title');
    else open_problem(problem.id);
}
function take_back(): void {
    const held = notice.value?.undo;
    if (!held) return;
    const problem = problem_with(problems.value, held.id);
    const changed = problem ? change_since(held.revs, problem) : 'it is not in the list any more';
    if (problem && changed === null) void press_one(problem, 'reopen', undo(problem));
    else void say(failed(`It moved since, so it was not taken back: ${changed}.`));
}
function put_away(): void {
    notice.value = null;
    void focus_on('.problems__search');
}
/** A press where the problem is open, which says itself what came of it. */
function act_open(command: FindingsCommand): void {
    if (command.do === 'send') notice.value = null;
    act(command);
}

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
                        v-for="one in shown_views"
                        :key="one.id"
                        type="button"
                        class="problems__view"
                        :data-view="one.more ? undefined : one.id"
                        :data-view-now="one.more ? one.id : undefined"
                        :aria-pressed="one.id === view.id"
                        :title="one.more ? 'Back to WAITING' : undefined"
                        @click="view_id = one.more ? 'waiting' : one.id"
                    >
                        <PathIcon :path="VIEW_ICONS[one.id]" />
                        <span>{{ one.label }}</span>
                        <span v-if="one.count" class="problems__many">{{ one.count }}</span>
                        <span
                            v-if="one.id === 'fixing' && asks"
                            class="problems__asks"
                            role="img"
                            aria-label="An agent asks you something"
                            title="An agent asks you something"
                        ></span>
                        <PathIcon v-if="one.more" :path="mdiClose" />
                    </button>
                </div>
                <input
                    v-model="query"
                    class="problems__search rack-panel-input"
                    type="search"
                    aria-label="Search the reports"
                    placeholder="Search"
                    autocomplete="off"
                    spellcheck="false"
                />
                <div ref="bar_spot" class="problems__go"></div>
                <MoreMenu ref="menu" v-model:open="menu_open" class="problems__menu" :marked="order === 'recent' || raw || picking">
                    <button
                        v-for="one in more_views"
                        :key="one.id"
                        type="button"
                        class="problems__item"
                        :data-view="one.id"
                        :aria-pressed="one.id === view.id"
                        @click="show_view(one.id)"
                    >
                        <PathIcon :path="VIEW_ICONS[one.id]" />{{ in_words(one.label) }}<span class="problems__many">{{ one.count }}</span>
                    </button>
                    <hr class="problems__split" />
                    <button type="button" class="problems__item" data-act="newest" :aria-pressed="order === 'recent'" @click="toggle_order">
                        <PathIcon class="problems__ticked" :path="mdiCheck" />Newest first
                    </button>
                    <button type="button" class="problems__item" data-act="select" :aria-pressed="picking" @click="pick_rows">
                        <PathIcon class="problems__ticked" :path="mdiCheck" />Select
                    </button>
                    <button
                        type="button"
                        class="problems__item"
                        :aria-pressed="raw"
                        data-act="session-ids"
                        title="Show the original session names for debugging"
                        @click="toggle_raw"
                    >
                        <PathIcon class="problems__ticked" :path="mdiCheck" />Session IDs
                    </button>
                    <button
                        type="button"
                        class="problems__item"
                        data-act="group-file"
                        title="A JSON file that says which findings are one bug. It is read in this page, and joins nothing until APPLY."
                        :disabled="sending"
                        @click="ask_file"
                    >
                        <span class="problems__blank"></span>Group from a file
                    </button>
                    <div ref="more_spot" class="problems__queue"></div>
                </MoreMenu>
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
                :bar="bar_spot"
                :more="more_spot"
                :brief="view.id !== 'fixing'"
                @answered="jobs_answered"
                @fixes="fixes = $event"
                @pulls="pulls = $event"
                @ask="ask_fix"
                @queued="untick"
            />
            <ResolveFixed
                v-if="has_fixes"
                :words="PROBLEM_WORDS"
                :subjects="subjects"
                :also="worth_asking"
                :whole="whole"
                :sending="sending"
                :settle="settle_fixed"
                :bar="bar_spot"
                :more="more_spot"
                @landed="landed_words = $event"
                @opened="menu_open = false"
                @closed="fixed_closed"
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
            <div v-if="selected.length || picking" class="problems__group" role="group" aria-label="Selected problems">
                <b>{{ counted(chosen.length, 'problem') }} selected</b>
                <label v-if="chosen.length > 1" class="problems__under">
                    Join them under
                    <select v-model="under" class="rack-panel-input">
                        <option v-for="problem in chosen" :key="problem.id" :value="problem.id">
                            {{ one_line(title_of(problem)[0], 120) }}
                        </option>
                    </select>
                </label>
                <span v-else class="problems__note">{{
                    chosen.length ? 'Select the others that report the same bug.' : 'Select the problems that are one bug.'
                }}</span>
                <button type="button" class="rack-panel-action" data-act="group" :disabled="sending || chosen.length < 2" @click="group">
                    GROUP
                </button>
                <button v-if="fixable.length" type="button" class="rack-panel-action" data-act="fix-ticked" @click="ask_fix(fixable)">
                    FIX {{ fixable.length }}
                </button>
                <button type="button" class="rack-panel-action act--quiet" data-act="end-picking" :disabled="sending" @click="end_picking">
                    {{ selected.length ? 'CLEAR' : 'DONE' }}
                </button>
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
                        <ProblemRow
                            v-for="problem in rows"
                            :key="problem.id"
                            v-model:selected="selected"
                            :problem="problem"
                            :fix="progress_of(problem.id)"
                            :open="problem.id === open?.id"
                            :picking="picking"
                            :mixed="view.id === 'all'"
                            :acting="fixes?.acting ?? null"
                            :sending="sending"
                            :live="live"
                            :session_label="session_label"
                            :landed="landed_words"
                            @open="open_problem(problem.id)"
                            @decide="decide_row(problem, $event)"
                            @fix="ask_fix([problem.id])"
                            @stop="(job) => fixes?.stop(job)"
                            @start_now="(job) => fixes?.start_now(job)"
                            @finish="(job, on) => fixes?.finish(job, on)"
                            @show_session="show_session"
                        />
                    </ul>
                    <p v-if="list.status !== 'loading' && elsewhere" class="problems__note problems__elsewhere">
                        {{ counted(elsewhere, 'problem') }} in the other lists {{ elsewhere === 1 ? 'has' : 'have' }} these words.
                        <button type="button" class="rack-panel-action" data-act="show-all" @click="view_id = 'all'">SHOW ALL</button>
                    </p>
                    <button v-if="listed.length > most" type="button" class="rack-panel-action problems__more" @click="most += ROWS_STEP">
                        {{ listed.length - most }} MORE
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
                    :fixes="fixes"
                    :landed="landed_words"
                    :reviews_on="reviews_on"
                    @act="act_open"
                    @close="close_problem"
                    @select_both="select_both"
                    @show_session="show_session"
                    @show_review="emit('show_review', $event)"
                    @fix="ask_fix([open.id])"
                    @stop="(job) => fixes?.stop(job)"
                    @start_now="(job) => fixes?.start_now(job)"
                    @finish="(job, on) => fixes?.finish(job, on)"
                >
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
            <div
                v-if="notice"
                ref="notice_line"
                class="problems__moved"
                :class="{ 'problems__moved--warn': !notice.ok }"
                tabindex="-1"
                role="status"
            >
                <span>{{ notice.text }}</span>
                <button v-if="notice.undo" type="button" class="rack-panel-action" data-act="undo" :disabled="sending" @click="take_back">
                    <PathIcon :path="mdiUndo" />UNDO
                </button>
                <button
                    type="button"
                    class="rack-panel-action act--quiet"
                    data-act="put-away"
                    aria-label="Close this line"
                    @click="put_away"
                >
                    <PathIcon :path="mdiClose" />
                </button>
            </div>
        </template>
    </div>
</template>

<style scoped>
.problems {
    font-size: 14px;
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
.problems__group,
.problems__go {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
}
.problems__bar {
    margin-bottom: 10px;
}
.problems__go:empty {
    display: none;
}
.problems .problems__go :deep(.rack-panel-action) {
    min-height: 36px;
}
.problems__views {
    display: flex;
    overflow: hidden;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 45%, transparent);
    border-radius: 5px;
    background: var(--rack-surface);
}
.problems__view {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    min-height: 36px;
    padding: 0 14px;
    border: 0;
    background: none;
    color: var(--rack-muted);
    font: inherit;
    font-size: 12.5px;
    font-weight: 600;
    letter-spacing: 0.05em;
    white-space: nowrap;
    cursor: pointer;
}
.problems__view + .problems__view {
    border-left: 1px solid color-mix(in srgb, var(--rack-muted) 28%, transparent);
}
.problems__view:hover {
    color: var(--rack-text);
}
.problems__view[aria-pressed='true'] {
    background: var(--rack-raised);
    color: var(--rack-text);
    box-shadow: inset 0 -3px 0 var(--fui-accent);
}
/* The box around them hides what is outside it. */
.problems__view:focus-visible {
    outline: 2px solid var(--fui-accent);
    outline-offset: -3px;
}
.problems__many {
    font-size: 13.5px;
    font-variant-numeric: tabular-nums;
    letter-spacing: 0;
}
.problems__asks {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--fui-accent);
}
.problems__search {
    box-sizing: border-box;
    flex: 0 1 240px;
    min-width: 120px;
    min-height: 36px;
    margin-left: auto;
    padding: 0 10px;
    border-radius: 5px;
}
/* What does not fit goes to a line of its own, and never the menu: it opens to the left. */
@media (max-width: 1239.98px) {
    .problems__search {
        flex: 1 1 160px;
    }
    .problems__menu {
        margin-left: auto;
    }
    .problems__go {
        order: 1;
    }
}
@media (max-width: 899.98px) {
    .problems__go:not(:empty) {
        flex: 1 1 100%;
    }
}
.problems__item,
.problems__queue :deep(.rack-panel-action),
.problems__queue :deep(.limit) {
    display: flex;
    box-sizing: border-box;
    align-items: center;
    justify-content: flex-start;
    gap: 10px;
    width: 100%;
    min-height: 36px;
    padding: 0 10px;
    border: 0;
    border-radius: 4px;
    background: none;
    color: var(--rack-text);
    font: inherit;
    font-size: 14px;
    letter-spacing: 0;
    text-align: left;
    cursor: pointer;
}
.problems__item:hover:not(:disabled),
.problems__item[aria-pressed='true'] {
    background: var(--rack-raised);
}
.problems__item:disabled {
    cursor: not-allowed;
    opacity: 0.45;
}
.problems__item .problems__many {
    margin-left: auto;
    color: var(--rack-muted);
}
.problems__item[aria-pressed='false'] .problems__ticked {
    visibility: hidden;
}
.problems__blank {
    flex: none;
    width: 17px;
}
.problems__split,
.problems__queue {
    margin: 5px 0;
    border: 0;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 28%, transparent);
}
.problems__queue {
    margin-bottom: 0;
    padding-top: 5px;
}
.problems__queue:empty {
    display: none;
}
.problems__queue :deep(.rack-panel-action) {
    font-size: 12.5px;
    letter-spacing: 0.05em;
}
.problems__under {
    display: flex;
    flex: 1 1 320px;
    align-items: center;
    gap: 6px;
    white-space: nowrap;
}
.problems__under select {
    min-width: 0;
    max-width: 560px;
    min-height: 34px;
}
/* The list of a select is the system's own, on its own paper. */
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
.problems__list {
    min-width: 0;
    container: problems-list / inline-size;
}
@media (min-width: 1000px) {
    .problems__columns--open {
        grid-template-columns: minmax(340px, 2fr) minmax(0, 3fr);
    }
    /* Beside an open problem the list is for going to another one, and what can be done is there. */
    .problems__columns--open .problems__list :deep(:is(.fix__acts, .problems__presses)) {
        display: none;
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
    overflow: hidden;
    list-style: none;
    background: var(--rack-surface);
    border: 1px solid color-mix(in srgb, var(--rack-muted) 28%, transparent);
    border-radius: 6px;
}
.problems__elsewhere {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 10px;
}
.problems .problems__more {
    display: flex;
    margin: 10px auto;
}
/* It is over the page, so that the next row is under the pointer where it was. */
.problems__moved {
    display: flex;
    position: fixed;
    z-index: 4;
    bottom: 18px;
    left: 50%;
    align-items: center;
    gap: 12px;
    box-sizing: border-box;
    width: max-content;
    max-width: calc(100vw - 28px);
    padding: 6px 6px 6px 16px;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 45%, transparent);
    border-radius: 6px;
    background: var(--rack-raised);
    box-shadow: 0 10px 28px rgb(0 0 0 / 18%);
    overflow-wrap: anywhere;
    transform: translateX(-50%);
}
.problems__moved--warn {
    color: var(--fui-warn);
}
.problems__absent {
    padding: 12px 16px;
    border-radius: 6px;
    background: var(--rack-surface);
}
/* A phone: every press is as large as a finger. */
@media (max-width: 599.98px) {
    .problems :deep(.rack-panel-action),
    .problems .problems__go :deep(.rack-panel-action),
    .problems :deep(select),
    .problems :deep(.pane__link),
    .problems__queue :deep(.limit),
    .problems__item,
    .problems__view,
    .problems__search {
        min-width: 44px;
        min-height: 44px;
    }
    .problems__views {
        flex: 1 1 100%;
    }
    .problems__view {
        flex: 1 1 auto;
        justify-content: center;
        gap: 5px;
        padding: 0 6px;
    }
    .problems__search {
        flex: 1 1 0;
        margin-left: 0;
    }
}
</style>
