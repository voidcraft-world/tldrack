<script setup lang="ts">
/**
 * One lesson as a card: when it applies and what to do, large, then its few numbers, then what needs saying now, and under that all
 * it rests on (`LessonFolds.vue`). A form takes the place of the words and of the buttons while the operator writes. What they read
 * and typed: owned by `lesson-form.ts` — see the note there. What can be pressed: owned by `lesson-cards.ts`.
 *
 * WHAT NEEDS SAYING NOW is what the decision is about: the change that claims it or took its place, the job that has it, why an agent
 * could not, who reported it wrong, and what brought it back.
 *
 * EVERY VALUE IS TEXT: a model's words, or a session's. Interpolated, never bound as HTML. Only `SafeLink.vue` makes an address.
 */
import { computed } from 'vue';

import { LESSON_DRAFT_MAX } from '@tldrack/schemas/lessons.ts';

import type { LessonsDetail, LessonsOutcome } from '../agent-rack/lessons-client.ts';
import { came_back_text, outcome_text, preview_text, standing_text } from '../agent-rack/lessons-view.ts';
import CardFrame from './CardFrame.vue';
import CodeText from './CodeText.vue';
import { job_text, short_text } from './fix-rows.ts';
import { LESSON_WORDS } from './fix-words.ts';
import { change_of, job_of, ago, when, type CardAct, type CardPress, type LessonCard } from './lesson-cards.ts';
import type { LessonField, LessonForm, WrittenAct } from './lesson-form.ts';
import LessonFolds from './LessonFolds.vue';
import { counted, fix_text } from './problems-view.ts';
import SafeLink from './SafeLink.vue';

const props = defineProps<{
    card: LessonCard;
    /** Null until it is asked for. */
    detail: LessonsDetail | null;
    form: LessonForm;
    /** What came of the last press on it. */
    outcome: LessonsOutcome | null;
    /** Why the press on its job was not carried out. */
    refused: string;
    presses: readonly CardPress[];
    armed: CardAct | null;
    off: (act: CardAct) => boolean;
    /** What is said beside each change, by its link. */
    landed: ReadonlyMap<string, string>;
    /** The name of the job's session on the rack. */
    session: string | null;
    has_findings: boolean;
}>();
const emit = defineEmits<{ press: [act: CardAct]; submit: []; cancel: []; accept: []; more_history: []; show_finding: [id: string] }>();

const { writing, fields, length, applies, moved, can_decide, tried, try_scope, type } = props.form;
const lesson = computed(() => props.card.lesson);
const editing = computed(() => writing.value?.act === 'keep');

const now_s = (): number => Math.floor(Date.now() / 1000);

/** How long a kept one has left, after its state. */
const beside = computed(() => (lesson.value.state === 'kept' ? (standing_text(lesson.value, now_s()).split(' · ')[1] ?? '') : ''));

// ── the numbers ──────────────────────────────────────────────────────────────

const fits = computed(() => (tried.value?.status === 'ready' ? tried.value.reply : null));
/** A number that is not known is not there. */
const numbers = computed(() => {
    const { runs, confidence } = lesson.value;
    const hurt = props.detail?.source?.tried.filter(({ verdict }) => verdict === 'hurt').length ?? 0;
    return [
        ...(runs ? [{ big: String(runs), small: runs === 1 ? 'run' : 'runs', about: 'Runs with a step that it fits' }] : []),
        ...(fits.value?.steps
            ? [
                  {
                      big: String(fits.value.matched),
                      small: `of ${counted(fits.value.steps, 'past step')} fit`,
                      about: 'Past steps that would get it',
                  },
              ]
            : []),
        { big: confidence.charAt(0).toUpperCase() + confidence.slice(1), small: 'confidence', about: 'Its own, under HOW SURE' },
        ...(hurt ? [{ big: String(hurt), small: hurt === 1 ? 'try hurt' : 'tries hurt', about: 'Of what was tried before' }] : []),
    ];
});

// ── what needs saying now ────────────────────────────────────────────────────

const job = computed(() => job_of(props.card));
const back = computed(() => came_back_text(lesson.value, ago));
const change = computed(() => {
    const link = change_of(props.card);
    // Of one that came back, the change that did not hold is named with what brought it back.
    if (!link || (back.value && link === lesson.value.applied?.link)) return null;
    return {
        link,
        holds: link === lesson.value.applied?.link,
        word: props.landed.get(link) ?? '',
        aside: props.card.fix?.is_aside === true,
    };
});
const now_said = computed(() => Boolean(change.value || job.value || back.value || props.card.fix?.short || lesson.value.wrong));

const FIELDS: readonly { field: LessonField; label: string; rows: number; is_line?: boolean; placeholder?: string }[] = [
    { field: 'cue', label: 'When…', rows: 2, is_line: true },
    { field: 'lesson', label: 'Do this', rows: 4, is_line: true },
    { field: 'paths', label: 'Paths it fits, one to a line', rows: 2, placeholder: 'src/**' },
    { field: 'terms', label: 'Words a step would use, one to a line', rows: 2 },
];
const typed = (field: LessonField, event: Event): void => type(field, (event.target as HTMLTextAreaElement).value);
/** What each written decision is called, and the button that sends it. */
const WRITTEN: Readonly<Record<WrittenAct, { name: string; send: string }>> = {
    keep: { name: 'KEEP', send: 'KEEP AS EDITED' },
    drop: { name: 'DROP', send: 'DROP LESSON' },
    retire: { name: 'RETIRE', send: 'RETIRE LESSON' },
    applied: { name: 'ALREADY FIXED', send: 'MARK FIXED' },
};
/** The cue and the lesson are one line each. */
function hold_line(event: KeyboardEvent, is_line?: boolean): void {
    if (is_line) event.preventDefault();
}
/** Esc puts the form away. */
function escape_form(event: KeyboardEvent): void {
    if (!writing.value) return;
    event.stopPropagation();
    event.preventDefault();
    emit('cancel');
}
</script>

<template>
    <form class="lesson-card" @submit.prevent="emit('submit')" @keydown.esc="escape_form">
        <CardFrame :card="card" :beside="beside" :presses="presses" :armed="armed" :off="off" @press="emit('press', $event)">
            <h3 v-if="editing" id="lesson-card-title" class="lesson-card__edit" tabindex="-1">Edit it, then keep it</h3>
            <template v-else>
                <p id="lesson-card-cue" class="lesson-card__cue"><strong>When</strong> <CodeText :text="lesson.cue" /></p>
                <h3 id="lesson-card-title" class="lesson-card__do" tabindex="-1" aria-describedby="lesson-card-state lesson-card-cue">
                    <CodeText :text="lesson.lesson" />
                </h3>
            </template>

            <div v-if="now_said" class="lesson-card__now">
                <p v-if="back" class="lessons__note--bad">
                    {{ back }}
                    <template v-if="lesson.applied">
                        <SafeLink :text="lesson.applied.link" :label="fix_text(lesson.applied.link)" /> did not stop it.
                    </template>
                </p>
                <p v-if="job && card.stage === 'working'">
                    A fix job has it<template v-if="session ?? job.session">
                        in <b>{{ session ?? job.session?.name }}</b></template
                    ><template v-if="job_text(job)"
                        >:
                        <span :class="{ 'lessons__note--warn': job.held || job.session?.now === 'asks' }">{{
                            job_text(job)
                        }}</span></template
                    >.
                </p>
                <p v-if="change">
                    {{ change.holds ? 'Became code in' : 'Pull request' }}
                    <SafeLink :text="change.link" :label="fix_text(change.link)" />{{ change.word ? ` · ${change.word}` : ''
                    }}{{ change.aside ? ' · set aside' : '' }}
                </p>
                <p v-if="card.fix?.short" class="lesson-card__why lessons__note--warn">{{ short_text(card.fix.short, LESSON_WORDS) }}</p>
                <template v-if="lesson.wrong">
                    <p class="lessons__note--warn" :title="when(lesson.wrong.at)">
                        Reported wrong by {{ lesson.wrong.run }} {{ lesson.wrong.step }}, {{ ago(lesson.wrong.at)
                        }}{{ lesson.reports > 1 ? `. It is the newest of ${lesson.reports}` : '' }}:
                    </p>
                    <p class="lesson-card__why"><CodeText :text="lesson.wrong.reason" /></p>
                </template>
            </div>
            <p v-if="!writing && card.stage === 'draft'" class="lessons__note lesson-card__hint">
                KEEP makes this advice available to matching workers for 60 days. It starts no fix job.
            </p>
            <p v-else-if="!writing && card.stage === 'kept' && card.fix?.can_fix" class="lessons__note lesson-card__hint">
                FIX previews a job to turn this advice into code. If a pull request did that already, press ALREADY FIXED.
            </p>
            <p v-else-if="!writing && (card.stage === 'ready' || card.stage === 'landed') && job" class="lessons__note lesson-card__hint">
                The rack moves this lesson to History once it verifies the merge. MARK FIXED is a manual override.
            </p>
            <ul v-if="!editing" class="lesson-card__numbers" aria-label="In numbers">
                <li v-for="one in numbers" :key="one.small" :title="one.about">
                    <b>{{ one.big }}</b> {{ one.small }}
                </li>
            </ul>

            <p v-if="fits && preview_text(fits).broad && !writing" class="lesson-card__broad lessons__note--warn">
                {{ preview_text(fits).text }}
            </p>

            <div v-if="writing" class="lesson-card__form">
                <template v-if="editing">
                    <template v-for="{ field, label, rows, is_line, placeholder } in FIELDS" :key="field">
                        <label class="lesson-card__field">
                            {{ label }}
                            <textarea
                                class="lesson-card__input rack-panel-input"
                                :data-field="field"
                                :rows="rows"
                                :value="fields[field]"
                                :placeholder="placeholder"
                                :spellcheck="field !== 'paths'"
                                autocapitalize="off"
                                @input="typed(field, $event)"
                                @keydown.enter="hold_line($event, is_line)"
                            ></textarea>
                        </label>
                        <p v-if="field === 'lesson'" class="lessons__note" :class="{ 'lessons__note--warn': length > LESSON_DRAFT_MAX }">
                            {{ length }} of {{ LESSON_DRAFT_MAX }} characters
                        </p>
                    </template>
                    <p
                        class="lessons__note lessons__acts"
                        :class="{ 'lessons__note--warn': fits && preview_text(fits).broad }"
                        role="status"
                    >
                        <template v-if="fits">{{ preview_text(fits).text }}</template>
                        <template v-else-if="tried?.status === 'loading'">Trying it on past steps…</template>
                        <template v-else>
                            {{
                                tried?.status === 'failed'
                                    ? `Could not try it on past steps: ${tried.error}`
                                    : 'Not tried on past steps yet'
                            }}
                            <button type="button" class="rack-panel-action" data-act="try-scope" @click="try_scope">TRY SCOPE</button>
                        </template>
                    </p>
                </template>
                <label v-else-if="writing.act === 'applied'" class="lesson-card__field">
                    Which pull request fixed it? It cannot be undone.
                    <input
                        class="lesson-card__input rack-panel-input"
                        data-field="link"
                        type="text"
                        inputmode="url"
                        autocapitalize="off"
                        autocomplete="off"
                        spellcheck="false"
                        placeholder="https://github.com/…/pull/…"
                        :value="fields.link"
                        @input="typed('link', $event)"
                    />
                </label>
                <label v-else class="lesson-card__field">
                    Why {{ writing.act }} it? Optional. It cannot be undone.
                    <textarea
                        class="lesson-card__input rack-panel-input"
                        data-field="reason"
                        rows="2"
                        :value="fields.reason"
                        @input="typed('reason', $event)"
                    ></textarea>
                </label>
            </div>

            <LessonFolds
                :lesson="lesson"
                :detail="detail"
                :form="form"
                :has_findings="has_findings"
                @show_finding="emit('show_finding', $event)"
                @more_history="emit('more_history')"
            />
            <template #said>
                <p v-if="moved" class="lessons__note--warn">
                    This lesson changed while you were reading it. This is how it stands now{{ writing ? ', under what you typed' : '' }}.
                    <button type="button" class="rack-panel-action" data-act="accept" @click="emit('accept')">
                        I READ REV {{ lesson.rev }}
                    </button>
                </p>
                <p v-if="writing && !applies" class="lessons__note--warn">
                    {{ WRITTEN[writing.act].name }} does not apply to it as it stands now.
                </p>
                <p v-if="writing?.error" class="lessons__note--bad">{{ writing.error }}</p>
                <p v-if="outcome && outcome.status !== 'done'" :class="{ 'lessons__note--warn': outcome.status !== 'sending' }">
                    {{ outcome_text(outcome) }}
                </p>
                <p v-if="refused" class="lesson-card__said lessons__note--warn">{{ refused }}</p>
                <p v-if="detail?.status === 'failed'" class="lessons__note--bad">
                    Could not read all of it: {{ detail.error }}. Trying again.
                </p>
            </template>
            <template v-if="writing" #foot>
                <button type="submit" class="card__press card__press--main" :disabled="!can_decide || !applies">
                    {{ WRITTEN[writing.act].send }}
                </button>
                <button type="button" class="card__press" data-act="cancel" @click="emit('cancel')">CANCEL</button>
            </template>
        </CardFrame>
    </form>
</template>

<style scoped>
.lesson-card__hint {
    margin-bottom: 12px;
}
.lesson-card__cue {
    margin: 0 0 6px;
    font-size: 17px;
    line-height: 1.45;
    overflow-wrap: anywhere;
}
.lesson-card__do,
.lesson-card__edit {
    margin: 0 0 18px;
    font-size: 22px;
    font-weight: 700;
    line-height: 1.38;
    overflow-wrap: anywhere;
}
.lesson-card__do:focus,
.lesson-card__edit:focus {
    outline: none;
}
.lesson-card__edit {
    font-size: 17px;
}
.lesson-card__broad {
    margin: 0 0 14px;
}
.lesson-card__now {
    display: flex;
    flex-direction: column;
    gap: 6px;
    margin: 0 0 14px;
    padding: 11px 13px;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 60%, transparent);
    border-radius: 4px;
    font-size: 15px;
    overflow-wrap: anywhere;
}
.lesson-card__now p {
    margin: 0;
}
.lesson-card__why {
    white-space: pre-wrap;
}
.lesson-card__numbers {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 26px;
    margin: 0 0 14px;
    padding: 0;
    font-variant-numeric: tabular-nums;
    list-style: none;
}
.lesson-card__numbers b {
    font-size: 18px;
}
.lesson-card__form,
.lesson-card__field {
    display: flex;
    flex-direction: column;
    gap: 5px;
}
.lesson-card__form {
    gap: 12px;
    margin-bottom: 16px;
}
.lesson-card__field {
    font-size: 13px;
    font-weight: 700;
}
.lesson-card__input {
    padding: 8px 10px;
    font-weight: 400;
}
@media (max-width: 599.98px) {
    .lesson-card__cue {
        font-size: 15px;
    }
    .lesson-card__do {
        font-size: 19px;
    }
    /* Under 16px iOS zooms the page to the field. */
    .lesson-card__input {
        font-size: 16px;
    }
}
</style>
