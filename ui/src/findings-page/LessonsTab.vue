<script setup lang="ts">
/**
 * LESSONS on the findings page: the rack's own section (`LessonsBar.vue`), with what turns a lesson into code. The parts are those of
 * the problems (`ProblemsTab.vue`): the jobs and APPLY ALL (`FixDesk.vue`), MARK ALL APPLIED (`ResolveFixed.vue`), and the state
 * of each lesson (`LessonFix.vue`).
 *
 * ALL MEANS THE TAB THAT IS SHOWN. APPLY ALL and MARK ALL APPLIED are about the lessons that are listed. The jobs are read whatever
 * is shown, and a box that is sending outlives another tab.
 *
 * FIX JOBS HAVE A SWITCH OF THEIR OWN, Shared memory. While it is off nothing asks for a job, or for what has landed. An open lesson
 * can still be marked, because that is a decision about the lesson.
 */
import '../agent-rack/rack-panel-action.css';
import './boxes.css';
import { computed, ref, shallowRef, watch } from 'vue';

import type { LessonRecord } from '@tldrack/schemas/lessons.ts';

import LessonsBar from '../agent-rack/LessonsBar.vue';
import type { LessonsCommand, LessonsOutcome, LessonsView } from '../agent-rack/lessons-client.ts';
import { in_order, outcome_text } from '../agent-rack/lessons-view.ts';
import type { FixSubject, FixesView } from './fix-rows.ts';
import { LESSON_WORDS } from './fix-words.ts';
import FixDesk from './FixDesk.vue';
import { lesson_subject, lesson_subjects, make_applied, mark_ticked } from './lesson-fixes.ts';
import LessonFix from './LessonFix.vue';
import { fix_text, one_line } from './problems-view.ts';
import type { FixedRow } from './resolve-fixed.ts';
import ResolveFixed from './ResolveFixed.vue';
import SafeLink from './SafeLink.vue';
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
const lessons = computed(() => props.section.view.value);
/** The section opens itself, once: then it opens on the lesson that was asked for. */
let asked_for = props.target;
function act(command: LessonsCommand): void {
    props.section.act(JSON.stringify(command));
    if (command.do !== 'open' || asked_for === null) return;
    const read: LessonsCommand = { do: 'read', id: asked_for };
    asked_for = null;
    act(read);
}
const busy = computed(() => lessons.value?.busy === true);

const list = computed(() => lessons.value?.list ?? null);
/** As they are drawn, so that a box above the list has the same order. */
const listed = computed(() => (list.value ? in_order(list.value.tab, list.value.lessons) : []));
const now_s = (): number => Math.floor(Date.now() / 1000);
const subjects = computed(() => lesson_subjects(listed.value, now_s()));
const by_id = computed(() => new Map(subjects.value.map((subject) => [subject.id, subject])));
const ids = computed(() => subjects.value.map(({ id }) => id));
/** An open lesson is reread by itself, and can be one that this tab does not list. */
const subject_of = (lesson: LessonRecord): FixSubject => {
    const held = by_id.value.get(lesson.id);
    return held?.rev === lesson.rev ? held : lesson_subject(lesson, now_s());
};

/** Where the code of each lesson stands. Null with a bridge that has no fix jobs, and until they were read. */
const fixes = shallowRef<FixesView | null>(null);
/** The pull requests of fix jobs that are worth asking about too. */
const pulls = shallowRef<readonly string[]>([]);
const landed_words = shallowRef<ReadonlyMap<string, string>>(new Map());
watch(
    () => props.has_fixes,
    (on) => {
        if (on) return;
        fixes.value = null;
        pulls.value = [];
        landed_words.value = new Map();
        to_apply.value = null;
    }
);
/** Some lesson had a change that waits. It stays, so that the box can say what came of the last one. */
const has_claims = ref(false);
watch(
    () => subjects.value.some(({ waits }) => waits),
    (some) => (has_claims.value ||= some),
    { immediate: true }
);

/** The lessons that APPLY was pressed for. */
const to_apply = shallowRef<readonly string[] | null>(null);
function ask(asked: readonly string[] | null): void {
    // The box that is sending has to hear what came of it.
    if (fixes.value?.acting !== 'start') to_apply.value = asked;
}

// ── marking ──────────────────────────────────────────────────────────────────

const last_outcome = (): LessonsOutcome | null => {
    const last = lessons.value?.press?.outcomes.at(-1);
    return last === undefined || last.status === 'sending' ? null : last;
};
const send_settled = settled_send(act, () => busy.value, last_outcome);
const mark_all = (rows: readonly FixedRow[], on_row: () => boolean) => mark_ticked(rows, listed.value, send_settled, on_row);

/** What came of MARK APPLIED in a row, which may be gone by then. In an open lesson the section says it. */
const said = shallowRef<{ ok: boolean; text: string } | null>(null);
async function mark(lesson: LessonRecord): Promise<void> {
    const command = make_applied(lesson);
    if (command === null) return;
    said.value = null;
    const in_row = list.value?.detail == null;
    const outcome = await send_settled(command);
    if (in_row && outcome)
        said.value = { ok: outcome.status === 'done', text: `${one_line(subject_of(lesson).line, 80)}: ${outcome_text(outcome)}` };
}
watch(
    () => [list.value?.tab, list.value?.detail?.id],
    ([tab], [before]) => {
        said.value = null;
        if (tab !== before) ask(null);
    }
);
</script>

<template>
    <div class="lessons-tab">
        <LessonsBar
            v-if="lessons"
            :lessons="lessons"
            :has_findings="has_fixes"
            always_open
            @act="act"
            @select="emit('select', $event)"
            @show_finding="emit('show_finding', $event)"
        >
            <template #desk>
                <div class="lessons-tab__desk">
                    <FixDesk
                        v-if="has_fixes && (list?.status !== 'loading' || fixes)"
                        :words="LESSON_WORDS"
                        :subjects="subjects"
                        :listed="ids"
                        :whole="list?.whole === true"
                        :landed="landed_words"
                        :asked="to_apply"
                        @fixes="fixes = $event"
                        @pulls="pulls = $event"
                        @ask="ask"
                    />
                    <ResolveFixed
                        v-if="has_fixes && has_claims"
                        :words="LESSON_WORDS"
                        :subjects="subjects"
                        :also="pulls"
                        :whole="list?.whole === true"
                        :sending="busy"
                        :settle="mark_all"
                        @landed="landed_words = $event"
                    />
                    <p v-if="!has_fixes && subjects.some(({ rest }) => rest === 'todo')" class="lessons-tab__said">
                        {{ LESSON_WORDS.go }} is off with Shared memory. Switch that on in Settings → FEATURES.
                    </p>
                    <p v-if="said" class="lessons-tab__said" :class="{ 'lessons-tab__said--warn': !said.ok }" role="status">
                        {{ said.text }}
                    </p>
                </div>
            </template>
            <template #row="{ lesson }">
                <LessonFix
                    class="lessons-tab__fix"
                    :lesson="lesson"
                    :subject="subject_of(lesson)"
                    :fixes="fixes"
                    :live="live"
                    :landed="landed_words"
                    :ready="!busy"
                    @fix="ask([lesson.id])"
                    @mark="mark"
                    @show_session="(session, label) => emit('select', session, label)"
                />
            </template>
            <template #lesson="{ lesson, ready }">
                <LessonFix
                    full
                    :lesson="lesson"
                    :subject="subject_of(lesson)"
                    :fixes="fixes"
                    :live="live"
                    :landed="landed_words"
                    :ready="ready"
                    @fix="ask([lesson.id])"
                    @mark="mark"
                    @show_session="(session, label) => emit('select', session, label)"
                />
            </template>
            <template #link="{ link }"><SafeLink :text="link" :label="fix_text(link)" /></template>
        </LessonsBar>
    </div>
</template>

<style scoped>
.lessons-tab__fix {
    padding: 2px 0 4px;
}
/* In line with the section's own rows, whose text starts that far in. */
.lessons-tab__desk {
    padding: 0 6px;
}
.lessons-tab__said {
    margin: 0;
    color: var(--rack-muted);
    overflow-wrap: anywhere;
}
.lessons-tab__said--warn {
    color: var(--fui-warn);
}
.lessons-tab :deep(.rack-panel-action) {
    min-height: 24px;
}
.lessons-tab :deep(.rack-panel-action:disabled) {
    cursor: not-allowed;
    opacity: 0.45;
}
/* A phone: every press is as large as a finger. */
@media (max-width: 599.98px) {
    .lessons-tab :deep(.rack-panel-action),
    .lessons-tab :deep(select) {
        min-width: 44px;
        min-height: 44px;
    }
}
</style>
