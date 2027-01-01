/**
 * What the operator read of the open lesson, what they are writing about it, and the decision that a press sends. The card draws it
 * (`LessonCard.vue`), and the tab presses it (`LessonsTab.vue`), by a button or by its key. What is sent: `agent-rack/lessons-view.ts`.
 *
 * A DRAFT THAT NEEDS NO EDIT IS ONE PRESS, so that press must mean what is on screen. A decision goes out at the rev the operator
 * read, its evidence included, and a lesson that moved since waits until they say they have read what stands now.
 *
 * ONLY WHAT WAS TYPED IS HELD: a field nobody touched follows the lesson. It is kept while another lesson is open, until its own is
 * decided or the form is put away.
 */
import { computed, reactive, ref, watch, type ComputedRef, type Ref } from 'vue';

import type { LessonAction, LessonDecision, LessonRecord } from '@tldrack/schemas/lessons.ts';

import type { LessonsDetail, LessonsOutcome } from '../agent-rack/lessons-client.ts';
import {
    can_apply,
    decisions_for,
    form_link,
    form_reason,
    form_words,
    make_applied_by,
    make_decision,
    make_keep,
    make_preview,
    same_scope,
    scope_of,
} from '../agent-rack/lessons-view.ts';

export type LessonField = 'cue' | 'lesson' | 'paths' | 'terms' | 'reason' | 'link';
/** The decisions that are written before they are sent: a KEEP with an edit, and the three that are final. */
export type WrittenAct = Extract<LessonDecision, 'keep' | 'drop' | 'retire'> | 'applied';
interface Writing {
    act: WrittenAct;
    typed: Partial<Record<LessonField, string>>;
    error: string;
}

export interface LessonForm {
    /** What is being written about the open lesson. */
    writing: ComputedRef<Writing | null>;
    fields: ComputedRef<Record<LessonField, string>>;
    /** The cue and the lesson together, in characters. */
    length: ComputedRef<number>;
    /** The written decision applies to the lesson as it stands. */
    applies: ComputedRef<boolean>;
    /** Its evidence was read, so what stands can be decided about. */
    is_read: ComputedRef<boolean>;
    /** It changed since it was read. */
    moved: ComputedRef<boolean>;
    can_decide: ComputedRef<boolean>;
    /** The preview of the scope on screen. One of another scope says nothing about it. */
    tried: ComputedRef<LessonsDetail['preview']>;
    try_scope: () => void;
    type: (field: LessonField, text: string) => void;
    /** What was sent and not recorded is typed already. */
    begin: (act: WrittenAct) => void;
    cancel: () => void;
    accept: () => void;
    /** The decision as the screen has it. Null: it cannot be made, and the form says why. */
    make: (act: LessonDecision | 'applied') => LessonAction | null;
    /** It was recorded, at this rev. */
    settled: (id: string, rev: number) => void;
}

export function use_lesson_form(
    lesson: ComputedRef<LessonRecord | null>,
    detail: ComputedRef<LessonsDetail | null>,
    {
        busy,
        outcome,
        preview,
    }: {
        /** A press is out. While it is, a lesson that moves most likely moved by it. */
        busy: Readonly<Ref<boolean>>;
        /** What came of the last press on the open lesson. */
        outcome: Readonly<Ref<LessonsOutcome | null>>;
        preview: (command: Extract<ReturnType<typeof make_preview>, { ok: true }>['command']) => void;
    }
): LessonForm {
    /** The rev that the operator has in front of them, with its evidence. */
    const seen = ref<{ id: string; rev: number } | null>(null);
    watch(
        () => (detail.value?.source ? lesson.value : null),
        (now) => {
            if (lesson.value === null) seen.value = null;
            else if (now && seen.value?.id !== now.id) seen.value = { id: now.id, rev: now.rev };
        },
        { immediate: true }
    );
    // Another card is read afresh, also when it is this one again.
    watch(
        () => lesson.value?.id,
        () => (seen.value = null),
        { flush: 'sync' }
    );
    const is_read = computed(() => seen.value !== null && seen.value.id === lesson.value?.id);
    const moved = computed(() => is_read.value && !busy.value && seen.value?.rev !== lesson.value?.rev);
    const can_decide = computed(() => is_read.value && !moved.value && !busy.value);

    const forms = reactive(new Map<string, Writing>());
    const writing = computed(() => forms.get(lesson.value?.id ?? '') ?? null);
    const applies = computed(() => {
        const act = writing.value?.act;
        if (lesson.value === null || act === undefined) return false;
        return act === 'applied' ? can_apply(lesson.value) : decisions_for(lesson.value.state).includes(act);
    });
    const fields = computed<Record<LessonField, string>>(() => ({
        cue: lesson.value?.cue ?? '',
        lesson: lesson.value?.lesson ?? '',
        paths: lesson.value?.scope.paths.join('\n') ?? '',
        terms: lesson.value?.scope.terms.join('\n') ?? '',
        reason: '',
        link: '',
        ...writing.value?.typed,
    }));
    const length = computed(() => [...fields.value.cue.trim()].length + [...fields.value.lesson.trim()].length);

    function begin(act: WrittenAct): void {
        const now = lesson.value;
        if (!now || !can_decide.value) return;
        const { cue, lesson: text, scope } = form_words(now, outcome.value);
        const reason = form_reason(now, outcome.value);
        const link = form_link(now, outcome.value);
        forms.set(now.id, {
            act,
            typed: {
                ...(cue !== now.cue ? { cue } : {}),
                ...(text !== now.lesson ? { lesson: text } : {}),
                ...(same_scope(scope, now.scope) ? {} : { paths: scope.paths.join('\n'), terms: scope.terms.join('\n') }),
                ...(reason !== '' ? { reason } : {}),
                ...(link !== '' ? { link } : {}),
            },
            error: '',
        });
    }

    const scope_now = computed(() => scope_of(fields.value.paths, fields.value.terms));
    const tried = computed(() => {
        const held = detail.value?.preview;
        return held?.scope && same_scope(held.scope, scope_now.value) ? held : null;
    });
    function try_scope(): void {
        const made = make_preview(scope_now.value);
        if (writing.value) writing.value.error = made.ok ? '' : made.error;
        if (made.ok) preview(made.command);
    }
    // One that waits for KEEP is tried without a press, once, so its reach is on screen before the decision.
    watch(
        () => {
            const now = lesson.value;
            const asks = now && is_read.value && !moved.value && !writing.value && tried.value === null;
            return asks && decisions_for(now.state).includes('keep') ? JSON.stringify([now.id, scope_now.value]) : null;
        },
        (wanted) => {
            if (wanted !== null) try_scope();
        },
        { immediate: true }
    );

    function make(act: LessonDecision | 'applied'): LessonAction | null {
        const now = lesson.value;
        if (!now || !can_decide.value) return null;
        const { cue, lesson: text, paths, terms, reason, link } = fields.value;
        const made =
            act === 'keep'
                ? make_keep(now, { cue, lesson: text, scope: scope_of(paths, terms) })
                : act === 'applied'
                  ? make_applied_by(now, link)
                  : make_decision(now, act, reason);
        if (writing.value) writing.value.error = made.ok ? '' : made.error;
        return made.ok ? made.action : null;
    }

    return {
        writing,
        fields,
        length,
        applies,
        is_read,
        moved,
        can_decide,
        tried,
        try_scope,
        type: (field, text) => {
            if (writing.value) writing.value.typed[field] = text;
        },
        begin,
        cancel: () => void forms.delete(lesson.value?.id ?? ''),
        accept: () => {
            if (lesson.value) seen.value = { id: lesson.value.id, rev: lesson.value.rev };
        },
        make,
        settled: (id, rev) => {
            if (seen.value?.id === id) seen.value = { id, rev };
            forms.delete(id);
        },
    };
}
