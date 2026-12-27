<script setup lang="ts">
/**
 * LESSONS, beside FINDINGS: the finished LEAD runs that wait to be read, the lesson each reading drafted, and the
 * operator's decision about it. Folded it draws counts and nothing else, and it changes colour while the nudge is on.
 * When it reads, and what an outcome is worth: owned by `lessons-client.ts` — see the note there. What it says and
 * sends: owned by `lessons-view.ts`.
 *
 * EVERY VALUE IS TEXT. A lesson is a model's words about whatever agents and people wrote: interpolated, never bound as
 * HTML, and never made an address. A change that took a lesson's place is drawn as text too, unless who hosts this draws it
 * (the slot `link`).
 *
 * WHAT BECOMES CODE IS THE HOST'S. Applying a lesson is a fix job, which this section knows nothing of: the host puts it above
 * the list (`desk`), under a row (`row`) and in the open lesson (`lesson`). Owned by `findings-page/LessonsTab.vue`.
 *
 * A DRAFT THAT NEEDS NO EDIT IS ONE PRESS, so that press must mean what is on screen. A decision goes out at the rev the
 * operator read, its evidence included, and a lesson that moved since waits until they say they have read what stands
 * now. EDIT holds only what was typed: a field nobody touched follows the lesson.
 *
 * WHAT A PRESS STARTS IS SAID BEFORE IT. REFLECT ALL takes two presses. The first shows how many sessions it starts, and lapses
 * when the runs it counted change.
 */
import './rack-panel-action.css';
import { computed, ref, watch } from 'vue';

import {
    LESSON_DRAFT_MAX,
    lesson_run_waits,
    type LessonDecision,
    type LessonRecord,
    type LessonRun,
    type LessonScope,
} from '@tldrack/schemas/lessons.ts';

import { closed_ago } from './ago.ts';
import ExpandableText from './ExpandableText.vue';
import LessonOrigin from './LessonOrigin.vue';
import LessonsComparison from './LessonsComparison.vue';
import SectionHead from './SectionHead.vue';
// Types only: owned by `shared-memory-client.ts` — see OFF THE FIRST PAINT there.
import type { LessonsCommand, LessonsTab, LessonsView } from './lessons-client.ts';
import {
    CONFIDENCE_WORDS,
    SHOWN_TABS,
    TAB_WORDS,
    VERDICT_WORDS,
    attempt_usage,
    came_back_text,
    count_text,
    decisions_for,
    empty_text,
    entry_text,
    form_reason,
    form_words,
    in_order,
    lesson_line,
    lesson_uses,
    make_decision,
    make_keep,
    make_preview,
    make_reflect,
    make_reflect_all,
    match_text,
    nudge,
    older_reports_text,
    opening_tab,
    outcome_for,
    outcome_text,
    press_text,
    preview_text,
    recurring_text,
    reflect_all_text,
    reflect_cost,
    run_reading,
    same_scope,
    scope_of,
    scope_text,
    standing_text,
    tab_count,
    unassigned_text,
} from './lessons-view.ts';
import { use_section_focus } from './section-focus.ts';

const props = defineProps<{
    lessons: LessonsView;
    disabled?: boolean;
    /** Drawn on a page of its own, always open: owned by `SectionHead.vue` — see the note there. */
    always_open?: boolean;
    /** FINDINGS is on this page, so the problem that taught a lesson can be opened there. */
    has_findings?: boolean;
}>();
const emit = defineEmits<{ act: [command: LessonsCommand]; select: [session: string]; show_finding: [id: string] }>();
defineSlots<{
    desk?: () => unknown;
    row?: (slot: { lesson: LessonRecord }) => unknown;
    /** `ready`: what stands was read, so it can be decided about. */
    lesson?: (slot: { lesson: LessonRecord; ready: boolean }) => unknown;
    link?: (slot: { link: string }) => unknown;
}>();

const list = computed(() => props.lessons.list);
const detail = computed(() => list.value?.detail ?? null);
const lesson = computed(() => detail.value?.lesson ?? null);
const press = computed(() => props.lessons.press);
const locked = computed(() => props.disabled || props.lessons.busy);

// Ages are read when the payload arrives, which is at least every poll while open.
const now_s = (): number => Math.floor(Date.now() / 1000);
const ago = (at: number): string => closed_ago(at, Date.now());
const when = (at: number): string => new Date(at * 1000).toLocaleString();

// ── where the keyboard goes: owned by `section-focus.ts` ─────────────────────

const root = ref<HTMLElement | null>(null);
const { focus_on, entering, leaving } = use_section_focus(root, {
    reading: () => detail.value?.id,
    head: '.lessons__head',
    title: '.lessons__title',
    row: (id) => `[data-lesson="${id}"]`,
});
/** A press made here is out, so its outcome takes the focus. One made in another window moves nothing. */
let pressed = false;

function toggle(): void {
    emit('act', list.value ? { do: 'fold' } : { do: 'open', tab: opening_tab(props.lessons.count) });
}
function open_tab(tab: LessonsTab): void {
    emit('act', { do: 'open', tab });
}
function read_lesson(id: string): void {
    entering();
    emit('act', { do: 'read', id });
}
function leave_lesson(id: string): void {
    leaving(id);
    emit('act', { do: 'unread' });
}
function send(command: LessonsCommand): void {
    pressed = true;
    emit('act', command);
}

// ── runs ─────────────────────────────────────────────────────────────────────

const runs = computed(() =>
    (list.value?.runs ?? []).map((run) => {
        const { reflection } = run;
        const reading = run_reading(run);
        return {
            run,
            reading,
            waits: lesson_run_waits(run),
            // A stopped one says what it used in its own line, and a session's use is on its own row.
            used: reflection?.ended_at && reflection.usage !== null && reading.tone !== 'stopped' ? attempt_usage(reflection) : null,
        };
    })
);

const all = computed(() => make_reflect_all(list.value?.tab === 'waiting' ? list.value.runs : []));
/** What the first press of REFLECT ALL counted. */
const armed = ref<string | null>(null);
const is_armed = computed(() => armed.value !== null && armed.value === JSON.stringify(all.value));

function reflect(run: LessonRun): void {
    if (!locked.value) send({ do: 'send', action: make_reflect(run) });
}
function reflect_all(): void {
    if (locked.value) return;
    if (!is_armed.value) {
        armed.value = JSON.stringify(all.value);
        return;
    }
    armed.value = null;
    send({ do: 'reflect_all', runs: all.value.runs });
}

/** What came of the last REFLECT. Of many, only those that did not start are named. */
const run_press = computed(() => {
    const last = press.value;
    if (last === null || last.outcomes[0]?.sent.action !== 'reflect') return null;
    const lines = last.outcomes.flatMap((outcome) => {
        if (outcome.sent.action !== 'reflect') return [];
        const { run: id } = outcome.sent;
        if (last.total > 1 && (outcome.status === 'done' || outcome.status === 'sending')) return [];
        const held =
            'current' in outcome && outcome.current.kind === 'run' ? outcome.current.run : list.value?.runs.find(({ run }) => run === id);
        return [
            { id, title: held?.title ?? id, text: outcome_text(outcome), warn: outcome.status !== 'done' && outcome.status !== 'sending' },
        ];
    });
    return { text: press_text(last, props.lessons.busy), lines, started: last.outcomes.some(({ status }) => status === 'done') };
});

// ── lessons ──────────────────────────────────────────────────────────────────

const rows = computed(() =>
    in_order(list.value?.tab ?? 'lessons', list.value?.lessons ?? []).map((row) => ({
        id: row.id,
        lesson: row,
        line: lesson_line(row),
        came_back: came_back_text(row, ago),
        recurs: recurring_text(row),
        meta: [standing_text(row, now_s()), CONFIDENCE_WORDS[row.confidence], row.repository, ago(row.updated_at)].join(' · '),
    }))
);

/** Where it went. Only a lesson that was kept can reach a step, and only that has a date. Null until its own read lands. */
const uses = computed(() => {
    const steps = detail.value?.steps;
    return steps && lesson.value && lesson.value.expires_at !== null
        ? lesson_uses(lesson.value.id, steps, detail.value?.history ?? [])
        : null;
});
const older_reports = computed(() =>
    lesson.value && uses.value?.length ? older_reports_text(lesson.value, detail.value?.history ?? []) : null
);
const unassigned = computed(() => unassigned_text(list.value?.unassigned));

const outcome = computed(() => (lesson.value ? outcome_for(press.value, lesson.value.id) : null));
const decisions = computed(() => (lesson.value ? decisions_for(lesson.value.state) : []));

/** The rev the operator has in front of them, with its evidence. Null until that was read. */
const seen = ref<{ id: string; rev: number } | null>(null);
watch(
    () => (detail.value?.source ? lesson.value : null),
    (now) => {
        if (detail.value === null) seen.value = null;
        else if (now && seen.value?.id !== now.id) seen.value = { id: now.id, rev: now.rev };
    },
    { immediate: true }
);
const is_read = computed(() => seen.value !== null && seen.value.id === lesson.value?.id);
/** It changed since: here by a refused press, or by a poll. While a press is out, that is most likely the press itself. */
const moved = computed(() => is_read.value && !props.lessons.busy && seen.value?.rev !== lesson.value?.rev);
const can_decide = computed(() => is_read.value && !moved.value && !locked.value);

type Field = 'cue' | 'lesson' | 'paths' | 'terms' | 'reason';
/** What the operator typed, and nothing else (file header). */
const writing = ref<{ id: string; act: 'keep' | 'drop' | 'retire'; typed: Partial<Record<Field, string>>; error: string } | null>(null);
/** Another lesson's form waits until that one is read again. */
const form = computed(() => (writing.value !== null && writing.value.id === lesson.value?.id ? writing.value : null));
const editing = computed(() => form.value?.act === 'keep');
const applies = computed(() => decisions.value.some((decision) => decision === form.value?.act));
const fields = computed<Record<Field, string>>(() => ({
    cue: lesson.value?.cue ?? '',
    lesson: lesson.value?.lesson ?? '',
    paths: lesson.value?.scope.paths.join('\n') ?? '',
    terms: lesson.value?.scope.terms.join('\n') ?? '',
    reason: '',
    ...form.value?.typed,
}));
const length = computed(() => [...fields.value.cue.trim()].length + [...fields.value.lesson.trim()].length);

function type(field: Field, event: Event): void {
    if (form.value) form.value.typed[field] = (event.target as HTMLTextAreaElement).value;
}
function begin(act: 'keep' | 'drop' | 'retire'): void {
    const now = lesson.value;
    if (!now || !can_decide.value) return;
    // What was sent and not recorded is typed already.
    const { cue, lesson: text, scope } = form_words(now, outcome.value);
    const reason = form_reason(now, outcome.value);
    const typed = {
        ...(cue !== now.cue ? { cue } : {}),
        ...(text !== now.lesson ? { lesson: text } : {}),
        ...(same_scope(scope, now.scope) ? {} : { paths: scope.paths.join('\n'), terms: scope.terms.join('\n') }),
        ...(reason !== '' ? { reason } : {}),
    };
    writing.value = { id: now.id, act, typed, error: '' };
    emit('act', { do: 'clear' });
    void focus_on('.lessons__input');
}
function cancel(): void {
    const act = form.value?.act;
    writing.value = null;
    void focus_on(act === 'keep' ? '[data-act="edit"]' : `[data-act="${act}"]`, '.lessons__title');
}
/** Esc puts the form away and nothing above it. With no form it is the rack's. */
function escape_form(event: KeyboardEvent): void {
    if (!form.value) return;
    event.stopPropagation();
    event.preventDefault();
    cancel();
}
/** The operator read what stands now. */
function accept_rev(): void {
    if (!lesson.value) return;
    seen.value = { id: lesson.value.id, rev: lesson.value.rev };
    emit('act', { do: 'clear' });
    void focus_on('.lessons__input', '.lessons__title');
}
/** Send one decision as the screen has it. KEEP and RENEW are one press; the final ones go through their form. */
function decide(act: LessonDecision): void {
    const now = lesson.value;
    if (!now || !can_decide.value) return;
    const { cue, lesson: text, paths, terms, reason } = fields.value;
    const made = act === 'keep' ? make_keep(now, { cue, lesson: text, scope: scope_of(paths, terms) }) : make_decision(now, act, reason);
    if (form.value) form.value.error = made.ok ? '' : made.error;
    if (made.ok) send({ do: 'send', action: made.action });
    else void focus_on('.lessons__input');
}
function submit_form(): void {
    if (form.value && applies.value) decide(form.value.act);
}

// By what it says, not by reference: every payload is a new object, and a settled outcome stays in it.
watch(
    () => JSON.stringify([props.lessons.busy, press.value?.total, press.value?.outcomes.map(({ sent, status }) => [sent, status])]),
    () => {
        if (props.lessons.busy) return;
        const settled = outcome.value;
        if (settled?.status === 'done' && settled.current.kind === 'lesson') {
            const { id, rev } = settled.current.lesson;
            if (seen.value?.id === id) seen.value = { id, rev };
            if (writing.value?.id === id) writing.value = null;
        }
        if (pressed && press.value) void focus_on('.lessons__said');
        pressed = false;
    }
);

// ── which past steps it fits ─────────────────────────────────────────────────

const scope_now = computed<LessonScope>(() => scope_of(fields.value.paths, fields.value.terms));
/** The preview of the scope on screen. One of another scope says nothing about it. */
const tried = computed(() => {
    const preview = detail.value?.preview;
    return preview?.scope && same_scope(preview.scope, scope_now.value) ? preview : null;
});
const fits = computed(() => (tried.value?.status === 'ready' ? tried.value.reply : null));
const fits_text = computed(() => (fits.value ? preview_text(fits.value) : null));

function try_scope(): void {
    const made = make_preview(scope_now.value);
    if (form.value) form.value.error = made.ok ? '' : made.error;
    if (made.ok) emit('act', made.command);
}
// One that waits for KEEP is tried without a press, once, so its reach is on screen before the decision.
watch(
    () => {
        const ask =
            is_read.value && !moved.value && !props.disabled && !form.value && decisions.value.includes('keep') && tried.value === null;
        return ask ? JSON.stringify([lesson.value?.id, scope_now.value]) : null;
    },
    (wanted) => {
        if (wanted !== null) try_scope();
    },
    { immediate: true }
);
</script>

<template>
    <section ref="root" class="lessons" @click.stop @contextmenu.stop>
        <!-- What it opens on is up to the counts (`opening_tab`). -->
        <SectionHead
            :class="['lessons__head', { 'lessons__head--nudge': nudge(lessons.count, now_s()) !== null }]"
            name="LESSONS"
            :facts="count_text(lessons.count, now_s())"
            :open="list !== null"
            :disabled="disabled"
            :title="list ? 'Hide lessons' : 'Show finished runs to learn from, and the lessons that wait for you'"
            :always_open="always_open"
            :waits="lessons.count.status === 'loading'"
            @toggle="toggle"
        />
        <template v-if="list">
            <div class="lessons__acts" role="group" aria-label="Which runs or lessons">
                <button
                    v-for="tab in SHOWN_TABS"
                    :key="tab"
                    type="button"
                    class="lessons__press lessons__tab rack-panel-action"
                    :aria-pressed="list.tab === tab"
                    :disabled="disabled"
                    @click="open_tab(tab)"
                >
                    {{ TAB_WORDS[tab] }}{{ tab_count(lessons.count, tab) }}
                </button>
            </div>
            <p v-if="list.status === 'loading'" class="lessons__note">reading…</p>
            <p v-else-if="list.status === 'missing'" class="lessons__note">
                {{
                    list.tab === 'applied'
                        ? 'This bridge cannot say which lessons became code. Update it to see them here.'
                        : 'This bridge has no lessons route. Update it to read lessons here.'
                }}
            </p>
            <p v-else-if="list.status === 'failed'" class="lessons__note lessons__note--bad" role="status">
                Could not read them: {{ list.error }}. Trying again.
            </p>
            <p v-if="unassigned" class="lessons__note lessons__note--warn lessons__unassigned">{{ unassigned }}</p>
            <slot name="desk" />

            <article v-if="detail" class="lessons__detail">
                <button
                    type="button"
                    class="lessons__press lessons__back rack-panel-action"
                    :disabled="disabled"
                    @click="leave_lesson(detail.id)"
                >
                    ← LIST
                </button>
                <p v-if="detail.status === 'gone'" class="lessons__title lessons__note" tabindex="-1">This lesson is not in the store.</p>
                <p v-else-if="!lesson" class="lessons__title lessons__note" tabindex="-1">
                    {{ detail.status === 'failed' ? `Could not read it: ${detail.error}. Trying again.` : 'reading…' }}
                </p>
                <template v-else>
                    <h3 class="lessons__title" tabindex="-1">
                        {{ standing_text(lesson, now_s()) }} · {{ lesson.id }} · rev {{ lesson.rev }}
                    </h3>
                    <p v-if="detail.status === 'failed'" class="lessons__note lessons__note--bad" role="status">
                        Could not reread it: {{ detail.error }}. Trying again.
                    </p>
                    <p v-if="came_back_text(lesson, ago)" class="lessons__note lessons__note--bad">{{ came_back_text(lesson, ago) }}</p>
                    <p v-if="recurring_text(lesson)" class="lessons__note lessons__recurs">{{ recurring_text(lesson) }}</p>
                    <div v-if="lesson.wrong" class="lessons__wrong">
                        <span class="lessons__meta" :title="when(lesson.wrong.at)"
                            >REPORTED WRONG by {{ lesson.wrong.run }} {{ lesson.wrong.step }} · {{ ago(lesson.wrong.at)
                            }}{{ lesson.reports > 1 ? ` · the newest of ${lesson.reports}` : '' }}</span
                        >
                        <p class="lessons__text">{{ lesson.wrong.reason }}</p>
                    </div>
                    <p v-if="moved" class="lessons__note lessons__note--warn" role="status">
                        This lesson changed while you were reading it. This is how it stands now{{ form ? ', under what you typed' : '' }}.
                        <button
                            type="button"
                            class="lessons__press rack-panel-action"
                            data-act="accept"
                            :disabled="locked"
                            @click="accept_rev"
                        >
                            I READ REV {{ lesson.rev }}
                        </button>
                    </p>

                    <form class="lessons__form" @submit.prevent="submit_form" @keydown.esc="escape_form">
                        <template v-if="editing">
                            <label class="lessons__field">
                                When…
                                <textarea
                                    class="lessons__input rack-panel-input"
                                    rows="2"
                                    :value="fields.cue"
                                    @input="type('cue', $event)"
                                    @keydown.enter.prevent
                                ></textarea>
                            </label>
                            <label class="lessons__field">
                                Do this
                                <textarea
                                    class="lessons__input rack-panel-input"
                                    rows="3"
                                    :value="fields.lesson"
                                    @input="type('lesson', $event)"
                                    @keydown.enter.prevent
                                ></textarea>
                            </label>
                            <p :class="['lessons__note', { 'lessons__note--warn': length > LESSON_DRAFT_MAX }]">
                                {{ length }} of {{ LESSON_DRAFT_MAX }} characters
                            </p>
                            <label class="lessons__field">
                                Paths it fits, one to a line
                                <textarea
                                    class="lessons__input rack-panel-input"
                                    rows="2"
                                    spellcheck="false"
                                    autocapitalize="off"
                                    placeholder="src/**"
                                    :value="fields.paths"
                                    @input="type('paths', $event)"
                                ></textarea>
                            </label>
                            <label class="lessons__field">
                                Words a step would use, one to a line
                                <textarea
                                    class="lessons__input rack-panel-input"
                                    rows="2"
                                    :value="fields.terms"
                                    @input="type('terms', $event)"
                                ></textarea>
                            </label>
                        </template>
                        <template v-else>
                            <p class="lessons__text">When {{ lesson.cue }}:</p>
                            <p class="lessons__text lessons__words">{{ lesson.lesson }}</p>
                            <p class="lessons__meta">Fits {{ scope_text(lesson.scope) }}</p>
                        </template>

                        <p
                            v-if="is_read"
                            :class="['lessons__note', 'lessons__fits', { 'lessons__note--warn': fits_text?.broad }]"
                            role="status"
                        >
                            <template v-if="fits_text">{{ fits_text.text }}</template>
                            <template v-else-if="tried?.status === 'loading'">Trying it on past steps…</template>
                            <template v-else>
                                {{
                                    tried?.status === 'failed'
                                        ? `Could not try it on past steps: ${tried.error}`
                                        : 'Not tried on past steps yet'
                                }}
                                <button type="button" class="lessons__press rack-panel-action" :disabled="disabled" @click="try_scope">
                                    TRY SCOPE
                                </button>
                            </template>
                        </p>

                        <template v-if="form">
                            <label v-if="!editing" class="lessons__field">
                                Why {{ form.act }} it? Optional. It cannot be undone.
                                <textarea
                                    class="lessons__input rack-panel-input"
                                    rows="2"
                                    :value="fields.reason"
                                    @input="type('reason', $event)"
                                ></textarea>
                            </label>
                            <p v-if="!applies" class="lessons__note lessons__note--warn" role="status">
                                {{ form.act }} does not apply to it as it stands now.
                            </p>
                            <p v-if="form.error" class="lessons__note lessons__note--bad" role="alert">{{ form.error }}</p>
                            <div class="lessons__acts">
                                <button type="submit" class="lessons__press rack-panel-action" :disabled="!can_decide || !applies">
                                    {{ form.act }} LESSON
                                </button>
                                <button type="button" class="lessons__press rack-panel-action" :disabled="lessons.busy" @click="cancel">
                                    CANCEL
                                </button>
                            </div>
                        </template>
                        <div v-else-if="decisions.length" class="lessons__acts" role="group" aria-label="Decide">
                            <template v-for="decision in decisions" :key="decision">
                                <button
                                    v-if="decision === 'keep' || decision === 'renew'"
                                    type="button"
                                    class="lessons__press lessons__press--main rack-panel-action"
                                    :data-act="decision"
                                    :disabled="!can_decide"
                                    :title="decision === 'keep' ? 'Keep it as it stands' : 'Keep it for 60 more days from now'"
                                    @click="decide(decision)"
                                >
                                    {{ decision }}
                                </button>
                                <button
                                    v-else
                                    type="button"
                                    class="lessons__press rack-panel-action"
                                    :data-act="decision"
                                    :disabled="!can_decide"
                                    @click="begin(decision)"
                                >
                                    {{ decision }}
                                </button>
                                <button
                                    v-if="decision === 'keep'"
                                    type="button"
                                    class="lessons__press rack-panel-action"
                                    data-act="edit"
                                    :disabled="!can_decide"
                                    title="Edit the cue, the lesson and where it fits, then keep it"
                                    @click="begin('keep')"
                                >
                                    EDIT
                                </button>
                            </template>
                        </div>
                    </form>
                    <p
                        v-if="outcome"
                        :class="[
                            'lessons__said',
                            'lessons__note',
                            { 'lessons__note--warn': outcome.status !== 'done' && outcome.status !== 'sending' },
                        ]"
                        role="status"
                        tabindex="-1"
                    >
                        {{ outcome_text(outcome) }}
                    </p>
                    <slot name="lesson" :lesson="lesson" :ready="can_decide" />

                    <template v-if="fits?.shown.length">
                        <h4 class="lessons__sub">
                            PAST STEPS IT FITS{{ fits.matched > fits.shown.length ? ` · THE NEWEST ${fits.shown.length}` : '' }}
                        </h4>
                        <ul class="lessons__list">
                            <li v-for="one in fits.shown" :key="`${one.run} ${one.step}`" class="lessons__item">
                                <span class="lessons__text">{{ one.title }}</span>
                                <span class="lessons__meta">{{ one.run }} {{ one.step }} · {{ match_text(one.match) }}</span>
                            </li>
                        </ul>
                    </template>

                    <template v-if="uses">
                        <p v-if="!uses.length" class="lessons__note lessons__unused">No step was given it, and none was held back.</p>
                        <template v-for="group in uses" :key="group.arm">
                            <h4 class="lessons__sub">{{ group.heading }}</h4>
                            <ul class="lessons__list" :data-arm="group.arm">
                                <li
                                    v-for="{ step, rev, why, reports } in group.uses"
                                    :key="`${step.run} ${step.step}`"
                                    class="lessons__item"
                                >
                                    <span class="lessons__text">{{ step.title }}</span>
                                    <span class="lessons__meta" :title="when(step.at)"
                                        >{{ step.run }} {{ step.step }} · started {{ ago(step.at) }} · r{{ rev }}</span
                                    >
                                    <span class="lessons__meta">Matched: {{ why }}</span>
                                    <span
                                        v-if="group.arm === 'given'"
                                        class="lessons__meta"
                                        :title="step.read_at === null ? '' : when(step.read_at)"
                                        >{{ step.read_at === null ? 'Brief not read' : `Brief read ${ago(step.read_at)}` }}</span
                                    >
                                    <span v-if="reports.length" class="lessons__note lessons__note--warn"
                                        >Reported it wrong: {{ reports.map((at) => `r${at}`).join(', ') }}</span
                                    >
                                </li>
                            </ul>
                        </template>
                        <p v-if="older_reports" class="lessons__note">{{ older_reports }}</p>
                    </template>

                    <h4 class="lessons__sub">HOW SURE</h4>
                    <p class="lessons__text">{{ CONFIDENCE_WORDS[lesson.confidence] }}. {{ lesson.why }}</p>
                    <LessonOrigin
                        :lesson="lesson"
                        :has_findings="has_findings"
                        :disabled="disabled"
                        @show_finding="emit('show_finding', $event)"
                    />

                    <p v-if="!detail.source" class="lessons__note">
                        {{ detail.status === 'failed' ? 'Its evidence was not read.' : 'reading its evidence…' }}
                    </p>
                    <template v-else>
                        <h4 class="lessons__sub">{{ lesson.run === null ? 'WHAT WAS TRIED' : 'WHAT THE RUN TRIED' }}</h4>
                        <ul class="lessons__list">
                            <li v-for="(row, i) in detail.source.tried" :key="i" class="lessons__item">
                                <p class="lessons__text">
                                    <strong :class="`lessons__verdict--${row.verdict}`">{{ VERDICT_WORDS[row.verdict] }}</strong> ·
                                    {{ row.what }}
                                </p>
                                <p class="lessons__text lessons__meta">{{ row.why }} ({{ row.evidence.join(', ') }})</p>
                            </li>
                        </ul>
                        <h4 class="lessons__sub">EVIDENCE</h4>
                        <ul class="lessons__list">
                            <li v-for="cited in detail.source.cited" :key="cited.id" class="lessons__item">
                                <span class="lessons__meta" :title="when(cited.at)"
                                    >{{ cited.id }} · {{ cited.kind }}{{ cited.step ? ` · ${cited.step}` : ''
                                    }}{{ lesson.evidence.includes(cited.id) ? ' · the lesson rests on it' : ''
                                    }}{{ cited.cut ? ' · its start' : '' }}</span
                                >
                                <ExpandableText class="lessons__cited" :text="cited.text" :lines="6" />
                            </li>
                        </ul>
                    </template>

                    <h4 class="lessons__sub">HISTORY</h4>
                    <p v-if="!detail.history.length" class="lessons__note">
                        {{ detail.status === 'loading' ? 'reading…' : 'not read yet' }}
                    </p>
                    <ol class="lessons__list">
                        <li v-for="entry in detail.history" :key="entry.rev" class="lessons__item">
                            <span class="lessons__meta" :title="when(entry.at)"
                                >r{{ entry.rev }} · {{ entry_text(entry) }} · {{ ago(entry.at) }}</span
                            >
                            <span v-if="'link' in entry && entry.link" class="lessons__text">
                                <slot name="link" :link="entry.link">{{ entry.link }}</slot>
                            </span>
                            <p v-if="'reason' in entry && entry.reason" class="lessons__text">{{ entry.reason }}</p>
                            <p v-if="'words' in entry && entry.words" class="lessons__text">
                                When {{ entry.words.cue }}: {{ entry.words.lesson }} (fits {{ scope_text(entry.words.scope) }})
                            </p>
                        </li>
                    </ol>
                    <button
                        v-if="detail.more"
                        type="button"
                        class="lessons__press lessons__back rack-panel-action"
                        :disabled="disabled || detail.more_loading"
                        @click="emit('act', { do: 'more_history' })"
                    >
                        {{ detail.more_loading ? 'READING…' : 'OLDER HISTORY' }}
                    </button>
                </template>
            </article>

            <template v-else>
                <LessonsComparison
                    v-if="list.status !== 'missing'"
                    :comparison="list.comparison"
                    :disabled="disabled"
                    @act="emit('act', $event)"
                />
                <div v-if="run_press" class="lessons__said lessons__note" role="status" tabindex="-1">
                    <p v-if="run_press.text" class="lessons__text">{{ run_press.text }}</p>
                    <p v-for="line in run_press.lines" :key="line.id" :class="['lessons__text', { 'lessons__note--warn': line.warn }]">
                        {{ line.title }}: {{ line.text }}
                    </p>
                    <button
                        v-if="run_press.started && list.tab !== 'runs'"
                        type="button"
                        class="lessons__press rack-panel-action"
                        :disabled="disabled"
                        @click="open_tab('runs')"
                    >
                        SEE HOW IT GOES
                    </button>
                </div>
                <div v-if="all.runs.length > 1" class="lessons__acts">
                    <button
                        type="button"
                        class="lessons__press rack-panel-action"
                        data-act="reflect_all"
                        :disabled="locked"
                        @click="reflect_all"
                        @blur="armed = null"
                        @keydown.esc="armed = null"
                    >
                        {{ is_armed ? 'REFLECT ALL?' : 'REFLECT ALL' }}
                    </button>
                    <span class="lessons__note lessons__note--warn lessons__cost" role="status">{{
                        is_armed ? reflect_all_text(all, list.more || list.runs.length > all.runs.length) : ''
                    }}</span>
                </div>
                <p v-if="list.status === 'ready' && !runs.length && !rows.length" class="lessons__note">{{ empty_text(list.tab) }}</p>
                <ul v-if="runs.length" class="lessons__list">
                    <li v-for="{ run, reading, waits, used } in runs" :key="run.run" class="lessons__item" :data-run="run.run">
                        <span class="lessons__text">{{ run.title }}</span>
                        <span class="lessons__meta" :title="when(run.ended_at)"
                            >{{ run.run }} · {{ run.repository }} · ended {{ ago(run.ended_at) }}</span
                        >
                        <p :class="['lessons__text', 'lessons__reading', `lessons__reading--${reading.tone}`]">{{ reading.text }}</p>
                        <p v-if="reading.fix" class="lessons__text">{{ reading.fix }}</p>
                        <p v-if="run.reflection?.said" class="lessons__text">{{ run.reflection.said }}</p>
                        <p v-if="used" class="lessons__meta">Used {{ used }}</p>
                        <div v-if="waits" class="lessons__acts">
                            <button
                                type="button"
                                class="lessons__press lessons__press--main rack-panel-action"
                                data-act="reflect"
                                :disabled="locked"
                                @click="reflect(run)"
                            >
                                REFLECT
                            </button>
                            <span class="lessons__meta">{{ reflect_cost(run) }}</span>
                        </div>
                        <button
                            v-else-if="run.session"
                            type="button"
                            class="lessons__press lessons__back rack-panel-action"
                            data-act="session"
                            @click="emit('select', run.session)"
                        >
                            SHOW SESSION
                        </button>
                        <button
                            v-else-if="run.reflection?.lesson"
                            type="button"
                            class="lessons__press lessons__back rack-panel-action"
                            :data-lesson="run.reflection.lesson"
                            :disabled="disabled"
                            @click="read_lesson(run.reflection.lesson)"
                        >
                            OPEN LESSON
                        </button>
                    </li>
                </ul>
                <ul v-if="rows.length" class="lessons__list">
                    <li v-for="row in rows" :key="row.id" :data-came-back="row.came_back !== null">
                        <button type="button" class="lessons__open" :data-lesson="row.id" :disabled="disabled" @click="read_lesson(row.id)">
                            <span class="lessons__line">{{ row.line }}</span>
                            <span v-if="row.came_back" class="lessons__meta lessons__back-again">{{ row.came_back }}</span>
                            <span v-if="row.recurs" class="lessons__meta lessons__recurs">{{ row.recurs }}</span>
                            <span class="lessons__meta">{{ row.meta }}</span>
                        </button>
                        <slot name="row" :lesson="row.lesson" />
                    </li>
                </ul>
                <button
                    v-if="list.more"
                    type="button"
                    class="lessons__press lessons__more rack-panel-action"
                    :disabled="disabled || list.more_loading"
                    title="Read the next, older page"
                    @click="emit('act', { do: 'more' })"
                >
                    {{ list.more_loading ? 'READING…' : 'MORE' }}
                </button>
            </template>
        </template>
    </section>
</template>

<style scoped>
/* `:deep` marks what LessonsComparison.vue draws with too: a scoped rule stops at a child's own elements. */
.lessons {
    display: flex;
    flex-direction: column;
    gap: 6px;
    font-size: 12.5px;
}
/* `.lessons__head`'s look: owned by AgentRackComponent.vue — see the DEVICES head there. */
.lessons > .lessons__head {
    position: sticky;
    top: 0;
    z-index: 1;
    flex: 0 0 auto;
    background: var(--rack-surface);
    text-align: left;
}
/* Its words say the same: the colour is never alone. */
.lessons > .lessons__head.lessons__head--nudge {
    color: var(--fui-warn, #f8c146);
}
:deep(.lessons__acts) {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px;
    padding: 0 6px;
}
:deep(.lessons__press) {
    min-height: 24px;
    text-transform: uppercase;
}
.lessons__press--main {
    color: var(--rack-text);
}
:deep(.lessons__press:disabled) {
    cursor: not-allowed;
    opacity: 0.45;
}
:deep(.lessons__tab[aria-pressed='true']) {
    color: var(--rack-text);
    background: var(--rack-raised);
}
:deep(.lessons__back),
.lessons__more {
    align-self: flex-start;
}
.lessons__more {
    margin: 0 6px 4px;
}
:deep(.lessons__note) {
    margin: 0;
    padding: 0 6px;
    font-size: 11.5px;
    color: var(--rack-muted);
}
.lessons__said {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
}
.lessons__cost {
    flex: 1 1 180px;
    padding: 0;
}
.lessons__note--warn {
    color: var(--fui-warn, #f8c146);
}
:deep(.lessons__note--bad),
.lessons__reading--failed,
.lessons__verdict--hurt,
.lessons__back-again {
    color: var(--fui-bad, #ff7b72);
}
.lessons__verdict--helped {
    color: var(--color-accent-green, #93ffd4);
}
.lessons__list {
    list-style: none;
    margin: 0;
    padding: 0 6px;
    display: flex;
    flex-direction: column;
    gap: 8px;
}
.lessons__item {
    display: flex;
    flex-direction: column;
    gap: 2px;
}
.lessons__item .lessons__acts {
    padding: 0;
}
.lessons__open {
    display: flex;
    flex-direction: column;
    width: 100%;
    padding: 2px 0;
    background: transparent;
    border: 0;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
/* Two lines: a cue alone fills one, and the lesson after it is what tells two apart. */
.lessons__line {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    overflow: hidden;
    overflow-wrap: anywhere;
}
.lessons__meta {
    margin: 0;
    font-size: 11.5px;
    color: var(--rack-muted);
    font-variant-numeric: tabular-nums;
    overflow-wrap: anywhere;
}
.lessons__recurs {
    color: var(--rack-text);
}
.lessons__detail {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 0 6px 6px;
}
.lessons__detail :deep(.lessons__acts),
.lessons__detail :deep(.lessons__note),
.lessons__detail .lessons__list {
    padding: 0;
}
.lessons__title,
.lessons__sub {
    margin: 0;
    font-size: 12.5px;
    font-weight: 600;
}
:deep(.lessons__sub) {
    margin-top: 4px;
    font-size: 10.5px;
    font-weight: normal;
    letter-spacing: 0.08em;
    color: var(--rack-muted);
}
:deep(.lessons__text) {
    margin: 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
.lessons__words {
    font-weight: 600;
}
.lessons__wrong {
    padding-left: 6px;
    border-left: 2px solid var(--fui-warn, #f8c146);
}
.lessons__cited {
    overflow-wrap: anywhere;
}
.lessons__form,
.lessons__field {
    display: flex;
    flex-direction: column;
    gap: 4px;
}
.lessons__form {
    gap: 6px;
}
.lessons :deep(:focus-visible) {
    outline: 1px solid var(--color-accent-green, #93ffd4);
    outline-offset: 1px;
}
/* The band scrolls, so an outline outside a full-width control is cut. */
.lessons__head:focus-visible,
.lessons__open:focus-visible,
.lessons__input:focus-visible {
    outline-offset: -1px;
}
@media (pointer: coarse) {
    :deep(.lessons__press),
    .lessons__open {
        min-height: 40px;
    }
}
</style>
