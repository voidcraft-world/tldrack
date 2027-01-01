<script setup lang="ts">
/**
 * LESSONS on the findings page: a searchable list and one open detail. `CardQueue.vue` lists the choices. The open row has
 * its actions under it (`LessonCard.vue`, `RunCard.vue`), and a press brings the next. What is a card, their order, the presses, the
 * keys and which one comes next: owned by `lesson-cards.ts` — see the notes there. When the bridge is asked, and what an outcome is
 * worth: owned by `agent-rack/lessons-client.ts`.
 *
 * WHAT WAITS IS TWO LISTS, To fix and To read (`lesson-cards.ts`). With nothing left in one, the next card comes from the other. A list
 * that the operator chose stays, also when it is empty, until their next decision or SKIP.
 *
 * A CARD CHANGES ONLY BY A PRESS. A reread may move the rows and what the open card says, and never which card is open. The first
 * one is opened once the lessons, the runs and the fix jobs were read, because before that the order is not known.
 *
 * AFTER A PRESS THAT WAS STORED the next card comes with the focus on its title, and one line says what was done, with a way back. After one
 * that was refused, or that nobody answered, the card stays and says why.
 *
 * THE PARTS OF A FIX ARE THOSE OF THE PROBLEMS (`ProblemsTab.vue`): the jobs, FIX ALL and the box with START (`FixDesk.vue`), and MARK ALL
 * FIXED (`ResolveFixed.vue`). FIX ALL follows the visible filters. MARK ALL FIXED reviews all claims.
 *
 * FIX JOBS HAVE A SWITCH OF THEIR OWN, Shared memory. While it is off nothing asks for a job, or for what has landed. A lesson with a
 * claim can still be marked, because that is a decision about the lesson.
 */
import '../agent-rack/rack-panel-action.css';
import './boxes.css';
import './lessons.css';
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';

import type { FixJob } from '@tldrack/schemas/fixes.ts';
import { LESSON_ID_RE, type LessonRecord, type LessonRun } from '@tldrack/schemas/lessons.ts';

import type { LessonsCommand, LessonsOutcome, LessonsView } from '../agent-rack/lessons-client.ts';
import LessonsComparison from '../agent-rack/LessonsComparison.vue';
import {
    done_text,
    in_order,
    make_reflect,
    make_reflect_all,
    outcome_for,
    outcome_text,
    press_text,
    reflect_all_text,
    unassigned_text,
} from '../agent-rack/lessons-view.ts';
import { useArmedAction } from '../composables/useArmedAction.ts';
import FinishedRuns from './FinishedRuns.vue';
import AtWork from './AtWork.vue';
import CardQueue from './CardQueue.vue';
import { ARM_MS, type FixSubject, type FixesView } from './fix-rows.ts';
import { LESSON_WORDS } from './fix-words.ts';
import CodeText from './CodeText.vue';
import FixDesk from './FixDesk.vue';
import {
    at_work,
    job_of,
    lesson_card,
    lesson_cards,
    next_key,
    path_steps,
    press_for_key,
    presses_of,
    queues_of,
    run_card,
    search_cards,
    stage_counts,
    stage_word,
    waits,
    type CardStage,
    type Card,
    type CardAct,
} from './lesson-cards.ts';
import { lesson_subject, make_applied, mark_ticked } from './lesson-fixes.ts';
import { use_lesson_form, type WrittenAct } from './lesson-form.ts';
import LessonCard from './LessonCard.vue';
import { at_least, counted, one_line } from './problems-view.ts';
import type { FixedRow } from './resolve-fixed.ts';
import ResolveFixed from './ResolveFixed.vue';
import RunCard from './RunCard.vue';
import { settled_send, type LiveRow, type Section } from './use-section.ts';

const props = defineProps<{
    /** The section itself, not only its view: a press is out from the moment it is made, before anything is drawn. */
    section: Section<LessonsView>;
    /** A lesson that was asked to be seen. */
    target: string | null;
    live: readonly LiveRow[] | null;
    /** Shared memory is on, and with it the fix jobs and FINDINGS. */
    has_fixes: boolean;
}>();
const emit = defineEmits<{ select: [session: string, label?: string]; show_finding: [id: string] }>();

const view = computed(() => props.section.view.value);
const list = computed(() => view.value?.list ?? null);
const detail = computed(() => list.value?.detail ?? null);
const busy = computed(() => view.value?.busy === true);
const act = (command: LessonsCommand): void => props.section.act(JSON.stringify(command));
const now_s = (): number => Math.floor(Date.now() / 1000);

// ── the lessons, and where the fix of each stands ────────────────────────────

const lessons = computed(() => in_order(list.value?.lessons ?? []));
const whole = computed(() => list.value?.whole === true);
const subjects = computed(() => lessons.value.map((lesson) => lesson_subject(lesson, now_s())));
const subject_by_id = computed(() => new Map(subjects.value.map((subject) => [subject.id, subject])));
/** The open lesson is reread by itself, and can be newer than the list. */
function subject_of(lesson: LessonRecord): FixSubject {
    const held = subject_by_id.value.get(lesson.id);
    return held?.rev === lesson.rev ? held : lesson_subject(lesson, now_s());
}

/** Null with a bridge that has no fix jobs, and until they were read. */
const fixes = shallowRef<FixesView | null>(null);
/** The bridge has said which jobs there are, or that it has none. */
const jobs_read = ref(false);
/** The pull requests of fix jobs that are worth asking about too. */
const pulls = shallowRef<readonly string[]>([]);
const landed = shallowRef<ReadonlyMap<string, string>>(new Map());
watch(
    () => props.has_fixes,
    (on) => {
        if (on) return;
        fixes.value = null;
        jobs_read.value = false;
        pulls.value = [];
        landed.value = new Map();
        to_fix.value = null;
    }
);
/** Some lesson had a change that waits. It stays, so that the box can say what came of the last one. */
const has_claims = ref(false);
watch(
    () => subjects.value.some(({ waits }) => waits),
    (some) => (has_claims.value ||= some),
    { immediate: true }
);

// ── the cards ────────────────────────────────────────────────────────────────

const cards = computed(() => lesson_cards(lessons.value, subject_of, fixes.value?.rows ?? null, landed.value, now_s()));
const run_cards = computed(() => (list.value?.waiting ?? []).map(run_card));
const queues = computed(() => queues_of(cards.value, run_cards.value));

const working = computed(() => at_work(cards.value, run_cards.value));
const no_lesson = computed(() => whole.value && !lessons.value.length);

const query = ref('');
const stage = ref<CardStage | ''>('');
type ListTab = 'to_fix' | 'to_read' | 'working' | 'history' | 'all';
const tab = ref<ListTab>('to_fix');
/** The other list of what waits may be opened when this one has nothing: false once the operator chose a list. */
const roams = ref(true);
const history = computed(() =>
    cards.value
        .filter(({ lesson }) => lesson.state === 'retired' || lesson.state === 'dropped')
        .sort((a, b) => (b.lesson.applied?.at ?? b.lesson.updated_at) - (a.lesson.applied?.at ?? a.lesson.updated_at))
);
const views = computed(() =>
    (
        [
            { id: 'to_fix', label: 'To fix', rows: queues.value.to_fix },
            { id: 'to_read', label: 'To read', rows: queues.value.to_read },
            { id: 'working', label: 'In progress', rows: working.value },
            { id: 'history', label: 'History', rows: history.value },
            { id: 'all', label: 'All', rows: [...cards.value, ...run_cards.value] },
        ] satisfies { id: ListTab; label: string; rows: Card[] }[]
    ).map(({ id, label, rows }) => ({ id, label, rows: search_cards(rows, query.value) }))
);
const found = computed(() => views.value.find((one) => one.id === tab.value)?.rows ?? []);
const states = computed(() => stage_counts(found.value));
const listed = computed(() => found.value.filter((one) => !stage.value || one.stage === stage.value));
// A decision or SKIP must never bring up a waiting item hidden by the search.
const queue_keys = computed(() => listed.value.filter(waits).map(({ key }) => key));
const current = ref<string | null>(null);
/** The open run as it was last read: one that was read meanwhile is among those that wait no more. */
const last_run = shallowRef<LessonRun | null>(null);
const card = computed<Card | null>(() => {
    const key = current.value;
    if (key === null) return null;
    const held = cards.value.find((one) => one.key === key);
    const read = detail.value?.id === key ? detail.value.lesson : null;
    if (read && (!held || read.rev > held.lesson.rev)) {
        return lesson_card(read, subject_of(read), fixes.value?.rows.get(key) ?? null, landed.value, now_s());
    }
    const among = [...(list.value?.waiting ?? []), ...(list.value?.runs?.runs ?? []), ...(last_run.value ? [last_run.value] : [])];
    const run = among.find((one) => one.run === key);
    return held ?? (run ? run_card(run) : null);
});
watch(card, (now) => {
    if (now?.kind !== 'run') return;
    last_run.value = now.run;
    // What came of it is said by the list of all of them.
    if (!list.value?.waiting.some(({ run }) => run === now.key)) act({ do: 'runs' });
});
const is_waiting = computed(() => queue_keys.value.includes(current.value ?? ''));

const can_pick = computed(() => list.value !== null && list.value.status !== 'loading' && (!props.has_fixes || jobs_read.value));

const root = ref<HTMLElement | null>(null);
async function focus_on(selector: string): Promise<void> {
    await nextTick();
    root.value?.querySelector<HTMLElement>(selector)?.focus();
}
const focus_card = (): Promise<void> => focus_on('#lesson-card-title, .lessons__empty');

/** Where the operator is among those that wait: the open card, or the one they left for another. */
interface Place {
    keys: readonly string[];
    key: string | null;
    /** The list they are in. */
    tab: ListTab;
    /** The open card is not one of those that wait. */
    away: boolean;
}
let left: Omit<Place, 'away'> = { keys: [], key: null, tab: 'to_fix' };
function leave(): void {
    if (is_waiting.value) left = { keys: queue_keys.value, key: current.value, tab: tab.value };
}
const place_now = (): Place =>
    is_waiting.value ? { keys: queue_keys.value, key: current.value, tab: tab.value, away: false } : { ...left, away: true };

function show(key: string | null): void {
    armed.disarm();
    if (key !== current.value) refused.value = null;
    current.value = key;
    if (key !== null && LESSON_ID_RE.test(key)) act({ do: 'read', id: key });
    else act({ do: 'unread' });
}
function filter_list(id: ListTab, reset_stage = true): void {
    leave();
    roams.value = false;
    tab.value = id;
    if (reset_stage) stage.value = '';
    if (!listed.value.some((one) => one.key === current.value)) show(listed.value[0]?.key ?? null);
}
function search(event: Event): void {
    query.value = (event.target as HTMLInputElement).value;
    filter_list(tab.value, false);
}
/** Open a row, including a link from another view or the receipt of a decision. */
function open(key: string): void {
    leave();
    if (!listed.value.some((one) => one.key === key)) {
        query.value = '';
        stage.value = '';
        tab.value = history.value.some((one) => one.key === key)
            ? 'history'
            : working.value.some((one) => one.key === key)
              ? 'working'
              : LESSON_ID_RE.test(key)
                ? 'to_fix'
                : 'to_read';
    }
    show(key);
    void focus_card();
}
/** The card after the one at `from`. `gone`: what does not wait any more, though no reread has said so yet. */
function go_on(from: Place, gone: readonly string[] = []): void {
    roams.value = true;
    if (from.away) {
        tab.value = from.tab;
        query.value = '';
        stage.value = '';
    }
    const now = queue_keys.value.filter((key) => !gone.includes(key));
    show(from.away && from.key !== null && now.includes(from.key) ? from.key : next_key(from.keys, now, from.key));
    void focus_card();
}

// ── what was done ────────────────────────────────────────────────────────────

/** What the last press did. `key`: the card it was about. */
const told = shallowRef<{ text: string; key: string | null; ok: boolean; lines: readonly string[] } | null>(null);
function tell(text: string, key: string | null, ok = true, lines: readonly string[] = []): void {
    told.value = { text, key, ok, lines };
}
/** Why the press on the job of a card was not carried out. */
const refused = shallowRef<{ key: string; text: string } | null>(null);

const settled_outcome = (): LessonsOutcome | null => {
    const last = view.value?.press?.outcomes.at(-1);
    return last === undefined || last.status === 'sending' ? null : last;
};
const send_settled = settled_send(act, () => busy.value, settled_outcome);

/** Send one press about the open card, and go on when it was stored. */
async function send_card(command: LessonsCommand): Promise<void> {
    const pressed = card.value;
    if (pressed === null) return;
    const from = place_now();
    const outcome = await send_settled(command);
    if (outcome?.status !== 'done') {
        // The button was disabled meanwhile.
        if (document.activeElement === document.body) void focus_card();
        return;
    }
    if (outcome.current.kind === 'lesson') form.settled(outcome.current.lesson.id, outcome.current.lesson.rev);
    tell(`${done_text(outcome)}: ${one_line(pressed.line, 140)}`, pressed.key);
    if (current.value === pressed.key) go_on(from);
}

// ── the open lesson ──────────────────────────────────────────────────────────

const lesson = computed(() => (card.value?.kind === 'lesson' ? card.value.lesson : null));
const outcome = computed(() => (current.value === null ? null : outcome_for(view.value?.press ?? null, current.value)));
const form = use_lesson_form(
    lesson,
    computed(() => (detail.value?.id === current.value ? detail.value : null)),
    { busy, outcome, preview: act }
);
const { writing, can_decide, applies } = form;
function begin(what: WrittenAct): void {
    form.begin(what);
    act({ do: 'clear' });
    void focus_on('.lesson-card__input');
}
function cancel_form(): void {
    const what = writing.value?.act;
    form.cancel();
    void focus_on(`[data-act="${what === 'keep' ? 'edit' : what}"]`);
}
function accept(): void {
    form.accept();
    act({ do: 'clear' });
    void focus_on(writing.value ? '.lesson-card__input' : '#lesson-card-title');
}
function decide(what: WrittenAct | 'renew'): void {
    const action = form.make(what);
    if (action) void send_card({ do: 'send', action });
    else if (writing.value?.error) void focus_on('.lesson-card__input');
}
function submit_form(): void {
    if (writing.value && applies.value) decide(writing.value.act);
}

const session_row = computed(() => {
    const lineage = card.value?.kind === 'lesson' ? job_of(card.value)?.session?.lineage : undefined;
    return lineage === undefined ? null : (props.live?.find((row) => row.lineage === lineage) ?? null);
});

// ── FIX, and the jobs ────────────────────────────────────────────────────────

/** The lessons that FIX was pressed for, those that got a job, and where the operator was. */
const to_fix = shallowRef<readonly string[] | null>(null);
let queued: readonly string[] = [];
let asked_at: Place | null = null;
function ask_fix(ids: readonly string[] | null): void {
    // The box that is sending has to hear what came of it.
    if (fixes.value?.acting === 'start') return;
    if (ids !== null) {
        asked_at = place_now();
        queued = [];
    }
    to_fix.value = ids;
}
function after_start(text: string): void {
    const open_card = card.value;
    const from = asked_at?.key === open_card?.key && asked_at ? asked_at : place_now();
    if (open_card && queued.includes(open_card.key)) {
        tell(`${text || `${counted(queued.length, LESSON_WORDS.job)} queued.`} ${one_line(open_card.line, 140)}`, open_card.key);
        go_on(from, [open_card.key]);
    } else {
        if (text) tell(text, null);
        void focus_card();
    }
}
async function stop_job(key: string, job: FixJob): Promise<void> {
    const line = cards.value.find((one) => one.key === key)?.line ?? key;
    const from = place_now();
    const answer = await fixes.value?.stop(job);
    if (!answer) return;
    // Its state is read from what the press brought back.
    await nextTick();
    if (!answer.ok && current.value === key) refused.value = { key, text: answer.text };
    else tell(answer.ok ? `${answer.text} ${one_line(line, 140)}` : answer.text, key, answer.ok);
    if (answer.ok && current.value === key) go_on(from);
}

let marked_at: Place | null = null;
function mark_all(rows: readonly FixedRow[], on_row: () => boolean): ReturnType<typeof mark_ticked> {
    marked_at = place_now();
    return mark_ticked(rows, lessons.value, send_settled, on_row);
}
function after_marks(settled: readonly string[]): void {
    if (settled.length) tell(`Marked ${counted(settled.length, 'lesson')} fixed.`, null);
    if (marked_at && current.value !== null && settled.includes(current.value)) go_on(marked_at);
    else if (document.activeElement === document.body) void focus_card();
}

// ── runs ─────────────────────────────────────────────────────────────────────

const every_run = computed(() => make_reflect_all(list.value?.waiting ?? []));
async function reflect_all(): Promise<void> {
    const from = place_now();
    const { runs } = every_run.value;
    await send_settled({ do: 'reflect_all', runs });
    const press = view.value?.press;
    if (!press || busy.value) return;
    const titles = new Map(run_cards.value.map(({ key, line }) => [key, line]));
    const lines = press.outcomes.flatMap((one) =>
        one.sent.action === 'reflect' && one.status !== 'done' ? [`${titles.get(one.sent.run) ?? one.sent.run}: ${outcome_text(one)}`] : []
    );
    tell(`Runs to be read: ${press_text(press, false) ?? '1 sent'}.`, null, lines.length === 0, lines);
    if (from.key === current.value && !is_waiting.value) go_on(from);
}

// ── the presses, by button and by key ────────────────────────────────────────

const armed = useArmedAction(ARM_MS);
const presses = computed(() =>
    card.value === null || writing.value !== null
        ? []
        : presses_of(card.value, {
              has_session: card.value.kind === 'run' ? card.value.run.session !== undefined : session_row.value !== null,
              runs: every_run.value.runs.length,
              is_waiting: is_waiting.value,
              others: queue_keys.value.length - (is_waiting.value ? 1 : 0),
          })
);
/** The rev is in it, so a card that moved between the two presses is asked about again. So are the runs of REFLECT ALL. */
const arm_key = (what: CardAct): string =>
    JSON.stringify([what, current.value, lesson.value?.rev, what === 'reflect_all' ? every_run.value.runs : null]);
const armed_act = computed(() => presses.value.find((one) => one.twice && armed.armed.value === arm_key(one.act))?.act ?? null);
const cost = computed(() => {
    const waiting = list.value?.waiting.length ?? 0;
    return armed_act.value === 'reflect_all'
        ? reflect_all_text(every_run.value, !whole.value || waiting > every_run.value.runs.length)
        : '';
});

function is_off(what: CardAct): boolean {
    if (what === 'skip' || what === 'session' || what === 'lesson') return false;
    if (what === 'fix') return fixes.value === null || fixes.value.acting === 'start';
    if (what === 'stop' || what === 'aside') return fixes.value === null || fixes.value.acting !== null;
    return what === 'reflect' || what === 'reflect_all' ? busy.value : !can_decide.value;
}
function carry_out(what: CardAct): void {
    const now = card.value;
    if (now === null) return;
    if (what === 'skip') return go_on(place_now());
    if (now.kind === 'run') {
        if (what === 'reflect') void send_card({ do: 'send', action: make_reflect(now.run) });
        else if (what === 'reflect_all') void reflect_all();
        else if (what === 'session' && now.run.session) emit('select', now.run.session);
        else if (now.run.reflection?.lesson) open(now.run.reflection.lesson);
        return;
    }
    const job = job_of(now);
    const mark = make_applied(now.lesson);
    if (what === 'fix') ask_fix([now.key]);
    else if (what === 'mark' && mark) void send_card(mark);
    else if ((what === 'stop' || what === 'aside') && job) void stop_job(now.key, job);
    else if (what === 'session' && session_row.value) emit('select', session_row.value.session, session_row.value.label);
    else if (what === 'edit') begin('keep');
    else if (what === 'drop' || what === 'retire' || what === 'applied') begin(what);
    else if (what === 'keep' || what === 'renew') decide(what);
}
function press(what: CardAct): void {
    const one = presses.value.find((made) => made.act === what);
    if (!one || is_off(what)) return;
    if (one.twice) armed.press(arm_key(what), () => carry_out(what));
    else carry_out(what);
}

/** Where a key is a letter, or answers something else. */
const TAKES_KEYS = 'input, textarea, select, [contenteditable], .problems__box, [role="dialog"], [data-item]:not([aria-current])';
function on_key(event: KeyboardEvent): void {
    const { target } = event;
    if (event.defaultPrevented || to_fix.value !== null || (target instanceof Element && target.closest(TAKES_KEYS))) return;
    const one = press_for_key(event, presses.value);
    if (!one) return;
    event.preventDefault();
    press(one.act);
}
onMounted(() => document.addEventListener('keydown', on_key));
onBeforeUnmount(() => document.removeEventListener('keydown', on_key));

// ── opening it: last, because it may show a card at once ─────────────────────

watch(
    [can_pick, listed, current, queues, roams],
    ([may, rows, open_key, { to_fix: lessons_wait, to_read: runs_wait }, may_roam]) => {
        if (!may || open_key !== null) return;
        if (rows[0]) show(rows[0].key);
        // What a search or a state hides is not brought up.
        else if (may_roam && !query.value.trim() && !stage.value) {
            if (tab.value === 'to_fix' && runs_wait.length) tab.value = 'to_read';
            else if (tab.value === 'to_read' && lessons_wait.length) tab.value = 'to_fix';
        }
    },
    { immediate: true }
);

// The section is folded when it starts, and when its switch went off and on.
watch(
    () => view.value !== undefined && list.value === null,
    (closed) => {
        if (!closed) return;
        act({ do: 'open' });
        const wanted = current.value ?? props.target;
        if (wanted !== null) show(wanted);
    },
    { immediate: true }
);
watch(
    () => props.target,
    (id) => {
        if (id !== null) open(id);
    }
);
</script>

<template>
    <div ref="root" class="lessons">
        <p v-if="list?.status === 'missing'" class="lessons__note" role="status">
            This bridge has no lessons route. Update it to read lessons here.
        </p>
        <template v-else-if="list">
            <p v-if="list.status === 'failed'" class="lessons__note lessons__note--bad" role="status">
                <template v-if="whole">Could not read the lessons again: {{ list.error }}. This is what was read before.</template>
                <template v-else>Some lessons or runs could not be read: {{ list.error }}. This list is not whole.</template>
                Trying again.
            </p>

            <div class="lessons__acts lessons__bar" role="group" aria-label="Lesson views">
                <button
                    v-for="one in views"
                    :key="one.id"
                    class="rack-panel-action"
                    type="button"
                    :data-view="one.id"
                    :aria-pressed="tab === one.id"
                    @click="filter_list(one.id)"
                >
                    {{ one.label }} · {{ at_least(one.rows.length, whole) }}
                </button>
                <select
                    v-if="states.length > 1 || stage"
                    v-model="stage"
                    class="rack-panel-input"
                    aria-label="Filter by state"
                    @change="filter_list(tab, false)"
                >
                    <option value="">All states</option>
                    <option v-for="one in states" :key="one.stage" :value="one.stage">{{ stage_word(one.stage) }} · {{ one.count }}</option>
                    <option v-if="stage && !states.some((one) => one.stage === stage)" :value="stage">{{ stage_word(stage) }} · 0</option>
                </select>
                <input
                    class="rack-panel-input lessons__search"
                    type="search"
                    aria-label="Search lessons and runs"
                    placeholder="Search lessons and runs"
                    :value="query"
                    @input="search"
                />
            </div>
            <div class="lessons__desk">
                <FixDesk
                    v-if="has_fixes && (list.status !== 'loading' || fixes)"
                    tells
                    :words="LESSON_WORDS"
                    :subjects="subjects"
                    :listed="listed.filter((one) => one.kind === 'lesson').map(({ key }) => key)"
                    :whole="whole"
                    :landed="landed"
                    :asked="to_fix"
                    @answered="jobs_read = true"
                    @fixes="fixes = $event"
                    @pulls="pulls = $event"
                    @ask="ask_fix"
                    @queued="queued = $event"
                    @closed="after_start"
                />
                <ResolveFixed
                    v-if="has_fixes && has_claims"
                    :words="LESSON_WORDS"
                    :subjects="subjects"
                    :also="pulls"
                    :whole="whole"
                    :sending="busy"
                    :settle="mark_all"
                    @landed="landed = $event"
                    @closed="after_marks"
                />
            </div>
            <p v-if="!has_fixes && subjects.some(({ rest }) => rest === 'todo')" class="lessons__note">
                {{ LESSON_WORDS.go }} is off with Shared memory. Switch that on in Settings → FEATURES.
            </p>

            <!-- It is there from the start, so that what is put in it is read out. -->
            <div class="lessons__told" :class="{ 'lessons__note--warn': told && !told.ok }">
                <div role="status">
                    <p v-if="told" class="lessons__text"><CodeText :text="told.text" /></p>
                    <p v-for="line in told?.lines" :key="line" class="lessons__text">{{ line }}</p>
                </div>
                <button
                    v-if="told?.key && told.key !== current"
                    type="button"
                    class="rack-panel-action"
                    data-act="back"
                    @click="open(told.key)"
                >
                    BACK TO IT
                </button>
            </div>

            <ol v-if="no_lesson" class="lessons__path" aria-label="How a lesson comes to be">
                <li
                    v-for="(step, i) in path_steps([...cards, ...run_cards])"
                    :key="step.press"
                    :aria-current="i === 0 ? 'step' : undefined"
                >
                    <b>{{ i + 1 }} {{ step.press }}</b>
                    <span>
                        {{ step.about }} <span class="lessons__meta">· {{ i === 0 ? counted(step.count, 'run') : step.count }}</span>
                    </span>
                </li>
            </ol>

            <div class="lessons__columns" :class="{ 'lessons__columns--split': listed.length && current !== null && can_pick }">
                <CardQueue v-if="listed.length && can_pick" :cards="listed" :current="current" :whole="whole" @open="open" />
                <div class="lessons__detail">
                    <LessonCard
                        v-if="card?.kind === 'lesson'"
                        :key="card.key"
                        :card="card"
                        :detail="detail?.id === card.key ? detail : null"
                        :form="form"
                        :outcome="outcome"
                        :refused="refused?.key === card.key ? refused.text : ''"
                        :presses="presses"
                        :armed="armed_act"
                        :off="is_off"
                        :landed="landed"
                        :session="session_row?.label ?? null"
                        :has_findings="has_fixes"
                        @press="press"
                        @submit="submit_form"
                        @cancel="cancel_form"
                        @accept="accept"
                        @more_history="act({ do: 'more_history' })"
                        @show_finding="emit('show_finding', $event)"
                    />
                    <RunCard
                        v-else-if="card"
                        :key="card.key"
                        :card="card"
                        :presses="presses"
                        :armed="armed_act"
                        :off="is_off"
                        :outcome="outcome"
                        :cost="cost"
                        @press="press"
                    />
                    <section v-else-if="current !== null" class="lessons__absent">
                        <p id="lesson-card-title" tabindex="-1" role="status">
                            {{
                                detail?.status === 'gone'
                                    ? 'This lesson is not in the store.'
                                    : detail?.status === 'failed'
                                      ? `Could not read it: ${detail.error}. Trying again.`
                                      : 'reading…'
                            }}
                        </p>
                        <button type="button" class="rack-panel-action" data-act="close" @click="go_on(place_now())">CLOSE</button>
                    </section>
                    <p v-else-if="!can_pick" class="lessons__note" role="status">reading every lesson…</p>
                    <p v-else-if="query.trim() || stage" class="lessons__empty" tabindex="-1">No matches in this view.</p>
                    <p v-else-if="tab === 'history'" class="lessons__empty" tabindex="-1">No fixed, retired or dropped lessons yet.</p>
                    <p v-else-if="tab === 'working'" class="lessons__empty" tabindex="-1">No jobs or runs in progress.</p>
                    <p v-else class="lessons__empty" tabindex="-1">
                        {{
                            no_lesson && !working.length
                                ? 'No finished run to reflect on. A LEAD run comes here when it ends.'
                                : !queues.to_fix.length && !queues.to_read.length
                                  ? 'Nothing waits for you.'
                                  : tab === 'to_read'
                                    ? 'No finished run to read. Lessons wait in To fix.'
                                    : 'No lesson to decide or fix. Finished runs wait in To read.'
                        }}
                    </p>
                </div>
            </div>

            <AtWork
                v-if="working.length"
                :cards="working"
                :live="live"
                :landed="landed"
                :acting="fixes?.acting ?? null"
                @open="open"
                @stop="stop_job"
                @show_session="(session, label) => emit('select', session, label)"
            />
            <div class="lessons__rest">
                <FinishedRuns
                    v-if="list.status !== 'loading'"
                    :current="current"
                    :runs="list.runs"
                    @open="open"
                    @read_runs="act({ do: 'runs' })"
                    @more_runs="act({ do: 'more' })"
                />
                <LessonsComparison :comparison="list.comparison" @act="act" />
                <p v-if="unassigned_text(list.unassigned)" class="lessons__note lessons__note--warn">
                    {{ unassigned_text(list.unassigned) }}
                </p>
            </div>
        </template>
    </div>
</template>

<style scoped>
.lessons {
    max-width: 1360px;
    margin: 0 auto;
}
.lessons__bar {
    margin-bottom: 12px;
}
.lessons__bar .rack-panel-action {
    min-height: 36px;
    border-radius: 4px;
    text-transform: uppercase;
}
.lessons__bar [aria-pressed='true'] {
    border-color: var(--fui-accent);
    background: var(--rack-raised);
    color: var(--fui-accent);
}
.lessons__bar .rack-panel-input {
    min-width: 0;
    width: auto;
    max-width: 100%;
    min-height: 36px;
    padding: 6px 10px;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 60%, transparent);
    border-radius: 4px;
    background: var(--rack-surface);
    color: var(--rack-text);
}
.lessons__bar .lessons__search {
    flex: 1 1 220px;
    max-width: 380px;
    margin-left: auto;
}
.lessons__search::placeholder {
    color: var(--rack-muted);
    opacity: 1;
}
.lessons__columns {
    display: grid;
    align-items: start;
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
}
.lessons__detail {
    min-width: 0;
}
@media (min-width: 900px) {
    .lessons__columns--split {
        grid-template-columns: minmax(310px, 2fr) minmax(0, 3fr);
    }
    .lessons__columns :deep(.queue) {
        position: sticky;
        top: 8px;
    }
}
@media (max-width: 599.98px) {
    .lessons__bar {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 6px;
    }
    .lessons__bar .lessons__search {
        width: 100%;
        max-width: none;
        grid-column: 1/-1;
    }
    .lessons__bar select {
        grid-column: 1/-1;
    }
    .lessons__bar .rack-panel-input,
    .lessons__bar .rack-panel-action {
        box-sizing: border-box;
        min-height: 44px;
    }
}
/* FIX ALL and MARK ALL FIXED stand side by side, and a box that opens has the whole width. */
.lessons__desk {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0 12px;
    margin-bottom: 8px;
}
.lessons__desk :deep(.fixed__meta) {
    font-size: 13px;
}
.lessons__desk > :deep(:has(.problems__box)) {
    flex: 1 0 100%;
}
.lessons__desk :deep(.desk__go),
.lessons__desk :deep(.fixed__go),
.lessons__desk :deep(.start__go) {
    min-height: 36px;
    background: color-mix(in srgb, var(--fui-accent) 16%, transparent);
}
.lessons__told {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 12px;
}
.lessons__told:has(.lessons__text) {
    margin: 4px 0 12px;
}
/* One line: the lesson it names is a press away. */
.lessons__told > div {
    flex: 0 1 auto;
    min-width: 0;
}
.lessons__told:not(.lessons__note--warn) {
    flex-wrap: nowrap;
}
.lessons__told:not(.lessons__note--warn) .lessons__text:first-child {
    display: -webkit-box;
    overflow: hidden;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 1;
    line-clamp: 1;
}
.lessons__told > button {
    flex: none;
}
.lessons__path {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    margin: 0 0 16px;
    padding: 0;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 45%, transparent);
    border-radius: 4px;
    background: var(--rack-surface);
    list-style: none;
}
.lessons__path > li {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 12px 14px;
    border-top: 3px solid transparent;
}
.lessons__path > li + li {
    border-left: 1px solid color-mix(in srgb, var(--rack-muted) 35%, transparent);
}
.lessons__path > li[aria-current] {
    border-top-color: var(--fui-accent);
    background: color-mix(in srgb, var(--fui-accent) 12%, transparent);
}
.lessons__path b {
    font-size: 15px;
}
.lessons__empty,
.lessons__absent {
    margin: 0;
    padding: 22px 26px;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 45%, transparent);
    border-radius: 6px;
    background: var(--rack-surface);
    font-size: 17px;
}
.lessons__empty:focus,
.lessons__absent p:focus {
    outline: none;
}
.lessons__absent p {
    margin: 0 0 12px;
}
.lessons__rest {
    margin-top: 26px;
}
@media (max-width: 599.98px) {
    .lessons__desk :deep(.desk__go),
    .lessons__desk :deep(.fixed__go),
    .lessons__desk :deep(.start__go) {
        min-height: 44px;
    }
    .lessons__path {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .lessons__path > li {
        padding: 8px 10px;
    }
    .lessons__path > li:nth-child(3) {
        border-left: 0;
    }
}
</style>
