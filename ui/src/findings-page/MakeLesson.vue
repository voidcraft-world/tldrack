<script setup lang="ts">
/**
 * MAKE A LESSON in an open problem, beside its fix: what its reports taught, or the press that starts one session to read them.
 * It is there for a resolved problem too, because what was fixed can still teach. When it is asked, and what an answer means:
 * owned by `problem-lesson.ts`. With a bridge that reads no problem it draws nothing.
 *
 * ONE PRESS STARTS IT, as REFLECT does: it is one session, and what comes of it is a draft that the operator keeps or drops. Where
 * the lesson would be given is on screen before the press.
 *
 * What a session said is its own text: interpolated, never bound as HTML.
 */
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';

import { LESSON_PROBLEM_REPORTS } from '@tldrack/schemas/lessons.ts';

import { run_reading } from '../agent-rack/lessons-view.ts';
import { watch_page_return } from '../agent-rack/page-return.ts';
import { repository_name } from './fix-rows.ts';
import { can_make, create_problem_lesson, type ProblemLessonView } from './problem-lesson.ts';
import { counted } from './problems-view.ts';
import { base_url, type LiveRow } from './use-section.ts';

const props = defineProps<{
    /** The problem's head. Another one is another component: give it as the key too. */
    id: string;
    /** Its reports, as the page counts them. */
    reports: number;
    live: readonly LiveRow[] | null;
}>();
const emit = defineEmits<{ show_lesson: [id: string]; show_session: [session: string, label: string] }>();

const PRESS = 'MAKE A LESSON';

let gone = false;
const view = shallowRef<ProblemLessonView | null>(null);
const lesson = create_problem_lesson({
    base_url,
    id: props.id,
    visible: () => !document.hidden,
    on_change: () => {
        if (!gone) view.value = lesson.view();
    },
});
let stop_return = (): void => {};
onMounted(() => {
    stop_return = watch_page_return((how) => {
        if (how === 'visible') lesson.refresh();
    });
    lesson.refresh();
});
onBeforeUnmount(() => {
    gone = true;
    stop_return();
    lesson.dispose();
});
// The third report makes it one that can be read.
watch(
    () => props.reports,
    () => lesson.refresh()
);

const problem = computed(() => view.value?.problem ?? null);
const reading = computed(() => (problem.value?.reflection ? run_reading(problem.value, PRESS) : null));
const taught = computed(() => problem.value?.reflection?.lesson ?? null);
const session = computed(() => {
    const name = problem.value?.session;
    return name === undefined ? null : { name, label: props.live?.find((row) => row.session === name)?.label ?? name };
});

const place = computed(() => view.value?.place ?? null);
const repositories = computed(() => (place.value?.status === 'ready' ? place.value.repositories : []));
/** What the operator chose, over what the bridge suggests, over where it was read before. */
const chosen = ref('');
const repository = computed({
    get: () => {
        if (place.value?.status !== 'ready') return '';
        const among = [chosen.value, problem.value?.repository, place.value.repository];
        return among.find((one) => one && repositories.value.includes(one)) ?? '';
    },
    set: (key) => (chosen.value = key),
});
</script>

<template>
    <div v-if="view && (reading || can_make(problem) || (view.status === 'failed' && reports >= LESSON_PROBLEM_REPORTS))" class="teach">
        <p v-if="view.status === 'failed'" class="teach__line teach__line--warn" role="status">
            Could not read whether it taught a lesson: {{ view.error }}. Trying again.
        </p>
        <p v-if="reading" class="teach__line" :class="{ 'teach__line--warn': reading.tone === 'failed' }" role="status">
            LESSON · {{ reading.text }}<template v-if="reading.fix">. {{ reading.fix }}</template>
        </p>
        <p v-if="problem?.reflection?.said" class="teach__line teach__said">{{ problem.reflection.said }}</p>
        <button
            v-if="session"
            type="button"
            class="rack-panel-action"
            data-act="lesson-session"
            title="Show this session on the rack"
            @click="emit('show_session', session.name, session.label)"
        >
            SHOW SESSION
        </button>
        <button v-if="taught" type="button" class="rack-panel-action" data-act="show-lesson" @click="emit('show_lesson', taught)">
            OPEN {{ taught }}
        </button>

        <template v-if="can_make(problem)">
            <p class="teach__line">
                {{ counted(problem.reports, 'report') }} of one problem. A session on your plan reads them and says what would have stopped
                it. You keep or drop the draft in LESSONS.
            </p>
            <p v-if="place?.status === 'failed'" class="teach__line teach__line--warn" role="status">
                Could not ask where it belongs: {{ place.error }}.
                <button type="button" class="rack-panel-action" data-act="ask-place" @click="lesson.ask_place()">ASK AGAIN</button>
            </p>
            <p v-else-if="place?.status === 'ready' && !repositories.length" class="teach__line teach__line--warn" role="status">
                The rack serves no repository to give a lesson in. The worktree plugin has them.
            </p>
            <label v-else class="teach__where">
                Give it in
                <select v-model="repository" class="rack-panel-input" :disabled="place?.status !== 'ready' || view.pressing">
                    <option value="" disabled>{{ place?.status === 'ready' ? 'choose a repository' : 'looking…' }}</option>
                    <option v-for="key in repositories" :key="key" :value="key">{{ repository_name(key, repositories) }}</option>
                </select>
            </label>
            <button
                type="button"
                class="rack-panel-action teach__go"
                data-act="make-lesson"
                title="Starts one session"
                :disabled="!repository || view.pressing"
                @click="lesson.make(repository)"
            >
                {{ view.pressing ? `${PRESS}…` : PRESS }}
            </button>
        </template>
        <p v-if="view.said" class="teach__line teach__line--warn" role="status">{{ view.said }}</p>
    </div>
</template>

<style scoped>
.teach {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 10px;
    margin: 10px 0;
    color: var(--rack-muted);
    overflow-wrap: anywhere;
}
.teach__line {
    flex: 1 1 100%;
    margin: 0;
}
.teach__line--warn {
    color: var(--fui-warn);
}
.teach__said {
    color: var(--rack-text);
    white-space: pre-wrap;
}
.teach__where {
    display: flex;
    align-items: center;
    gap: 6px;
    max-width: 100%;
    white-space: nowrap;
}
.teach__where option {
    background: var(--rack-surface);
    color: var(--rack-text);
}
.teach__go {
    border-color: var(--fui-accent);
    color: var(--rack-text);
}
</style>
