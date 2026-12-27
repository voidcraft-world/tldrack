<script setup lang="ts">
/**
 * Where the code of one lesson stands, in its row and where it is open (`full`): its stage, the change that claims it or took its
 * place, the job that has it (`FixState.vue`), and MARK APPLIED.
 *
 * MARK APPLIED takes two presses, because it retires the lesson for good. A row offers it once the change has landed. The open
 * lesson offers it always, because GitHub may not have said.
 */
import { computed } from 'vue';

import type { FixJob } from '@tldrack/schemas/fixes.ts';
import type { LessonRecord } from '@tldrack/schemas/lessons.ts';

import { useArmedAction } from '../composables/useArmedAction.ts';
import { ARM_MS, type FixSubject, type FixesView } from './fix-rows.ts';
import { LESSON_WORDS } from './fix-words.ts';
import FixState from './FixState.vue';
import { LANDED_WORD, fix_text, one_line } from './problems-view.ts';
import SafeLink from './SafeLink.vue';
import type { LiveRow } from './use-section.ts';

const props = defineProps<{
    lesson: LessonRecord;
    subject: FixSubject;
    /** Null until the jobs were read, and with a bridge that has none. */
    fixes: FixesView | null;
    live: readonly LiveRow[] | null;
    /** What is said beside each change, by its link. */
    landed: ReadonlyMap<string, string>;
    /** The lesson can be marked now: no press is out, and what stands was read. */
    ready: boolean;
    full?: boolean;
}>();
const emit = defineEmits<{ fix: []; mark: [lesson: LessonRecord]; show_session: [session: string, label: string] }>();

const { armed, press } = useArmedAction(ARM_MS);
const line = computed(() => one_line(props.subject.line));
const fix = computed(() => props.fixes?.rows.get(props.lesson.id) ?? null);
const stop = (job: FixJob): void => props.fixes?.stop(job);
/** What became of it, or is claimed to. */
const change = computed(() => {
    const { fix: claimed } = props.subject;
    if (claimed === null) return null;
    const word = props.landed.get(claimed.ref) ?? '';
    return {
        link: claimed.ref,
        word: `${word ? ` · ${word}` : ''}${fix.value?.is_aside ? ' · set aside' : ''}`,
        landed: word === LANDED_WORD,
    };
});
/** A job can outlive what it was for, and then it can still be stopped. */
const has_state = computed(() => fix.value !== null && (fix.value.stage !== null || fix.value.jobs.length > 0));
const may_mark = computed(() => props.subject.settles && (props.full || change.value?.landed === true));
/** The rev is in the key, so a lesson that moved between the two presses is asked about again. */
const key = computed(() => `${props.lesson.id} ${props.lesson.rev}`);
</script>

<template>
    <div v-if="change || has_state" class="lesson-fix" :class="{ 'lesson-fix--full': full }">
        <span v-if="fix && fix.stage !== null" class="lesson-fix__stage" :data-stage="fix.stage">{{ fix.word }}</span>
        <span v-if="change">
            {{ lesson.applied ? 'became code in' : 'claimed by' }} <SafeLink :text="change.link" :label="fix_text(change.link)" />{{
                change.word
            }}
        </span>
        <button
            v-if="may_mark"
            type="button"
            class="rack-panel-action"
            data-act="mark-applied"
            :title="change?.landed ? 'It has landed. No later step is given the lesson.' : 'It is not known to have landed.'"
            :aria-label="`${armed === key ? 'MARK APPLIED? PRESS AGAIN' : 'MARK APPLIED'}: ${line}`"
            :disabled="!ready"
            @click="press(key, () => emit('mark', lesson))"
        >
            {{ armed === key ? 'MARK APPLIED? PRESS AGAIN' : 'MARK APPLIED' }}
        </button>
        <FixState
            v-if="fix && fixes"
            :words="LESSON_WORDS"
            :fix="fix"
            :line="line"
            :acting="fixes.acting"
            :live="live"
            :landed="landed"
            :full="full"
            @fix="emit('fix')"
            @stop="stop"
            @show_session="(session, label) => emit('show_session', session, label)"
        />
    </div>
</template>

<style scoped>
.lesson-fix {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 10px;
    color: var(--rack-muted);
    overflow-wrap: anywhere;
}
.lesson-fix__stage[data-stage='working'] {
    color: var(--fui-accent);
}
.lesson-fix__stage[data-stage='ready'],
.lesson-fix__stage[data-stage='done'] {
    color: var(--color-accent-green, #93ffd4);
}
</style>
