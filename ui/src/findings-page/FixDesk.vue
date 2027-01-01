<script setup lang="ts">
/**
 * The fix jobs of the page, above a list of problems (`ProblemsTab.vue`) or of lessons (`LessonsTab.vue`): how many work, wait and
 * are ready, what is pressed about many of them, and the box that shows what FIX would start (`StartFixes.vue`). It tells the list
 * where the fix of each subject stands. When the jobs are read and how a press is sent: owned by `fix-jobs.ts`. What a row says:
 * owned by `fix-rows.ts`.
 *
 * THE NUMBERS ARE OF EVERY JOB, and so are STOP QUEUED and CLOSE FINISHED: one queue has one limit. When there are jobs of the
 * other kind, the line and both presses say that problems and lessons are counted together.
 *
 * WHAT FINISHES BY ITSELF has two places in the line: how many the bridge still sees to, and, above the problems, how many were merged
 * and resolved since the operator last looked. DON'T MERGE ANY takes it back from all of them in one press.
 *
 * WHERE THE PRESSES ARE is the list's to say. LESSONS has them beside the numbers. The problems have FIX ALL in their bar (`bar`), and
 * the others, which are wanted now and then, in its menu while that is open (`more`). There the numbers are drawn only where the
 * jobs are listed, and otherwise only what the operator has not seen yet (`brief`).
 *
 * A bridge from before the jobs draws nothing here, and the list is as it was: there is no FIX to press.
 *
 * CLOSE FINISHED closes the sessions of jobs whose pull request has landed, and only idle ones: owned by
 * `bridge/tldrack/fixes/engine.py` — see the note there. Whether one landed is what the list's own reader of GitHub said.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';

import type { FixJob } from '@tldrack/schemas/fixes.ts';

import { watch_page_return } from '../agent-rack/page-return.ts';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { mdiWrench } from '../config/icons.ts';
import { can_take_back, finished_since, is_finishing, keep_seen, last_finished, read_seen } from './fix-finish.ts';
import { create_fix_jobs, type FixJobsView } from './fix-jobs.ts';
import { ARM_MS, finished_jobs, jobs_of, open_pulls, subject_fixes, type FixSubject, type FixesView } from './fix-rows.ts';
import type { FixWords } from './fix-words.ts';
import FixLimit from './FixLimit.vue';
import PathIcon from './PathIcon.vue';
import { at_least, counted } from './problems-view.ts';
import StartFixes from './StartFixes.vue';
import { base_url } from './use-section.ts';

const props = defineProps<{
    words: FixWords;
    subjects: readonly FixSubject[];
    /** The ids of those in the view, with the search: what FIX ALL is about. */
    listed: readonly string[];
    /** All of them were read. */
    whole: boolean;
    /** What is said beside each pull request, by its link. */
    landed: ReadonlyMap<string, string>;
    /** The ids that FIX was pressed for; a new list is a new press. */
    asked: readonly string[] | null;
    /** The list says itself what came of a press on one of its own: of STOP, and of a START that left nothing to decide. */
    tells?: boolean;
    /** Where FIX ALL is drawn, and where the presses on the queue are. Absent: here. Null: nowhere for now. */
    bar?: HTMLElement | null;
    more?: HTMLElement | null;
    /** Say only what was done since the operator last looked. */
    brief?: boolean;
}>();
const emit = defineEmits<{
    /** Null: the bridge has no fix jobs, or they were not read yet. */
    fixes: [fixes: FixesView | null];
    /** The pull requests worth asking about, beside those of the subjects that wait. */
    pulls: [refs: readonly string[]];
    ask: [ids: readonly string[] | null];
    queued: [ids: readonly string[]];
    /** The bridge was asked for its jobs. `without`: it has none to read, and not that they could not be read. */
    answered: [without: boolean];
    /** The box was put away, and what came of it. Empty: nothing was started. */
    closed: [text: string];
}>();

let gone = false;
const view = shallowRef<FixJobsView | null>(null);
const desk = create_fix_jobs({
    base_url,
    words: props.words,
    visible: () => !document.hidden,
    on_change: () => {
        if (!gone) view.value = desk.view();
    },
});
let stop_return = (): void => {};
onMounted(() => {
    stop_return = watch_page_return((how) => {
        if (how !== 'visible') return;
        seen.value = read_seen();
        desk.refresh();
    });
    document.addEventListener('visibilitychange', leave);
    desk.refresh();
});
onBeforeUnmount(() => {
    gone = true;
    document.removeEventListener('visibilitychange', leave);
    look_away();
    stop_return();
    desk.dispose();
});

// ── what the list is told ────────────────────────────────────────────────────

/** Until every job was read, nobody knows that a subject has none. */
const known = computed(() => (view.value?.whole ? view.value : null));
const jobs = computed(() => known.value?.jobs ?? []);
const acting = computed(() => view.value?.acting ?? null);
/** What was resolved by itself up to here was on screen when the operator last left. */
const seen = ref(read_seen());
const is_problems = props.words.kind === 'problem';
function look_away(): void {
    if (is_problems) keep_seen(last_finished(jobs.value));
}
function leave(): void {
    if (document.hidden) look_away();
}
/** The last press was STOP on one job, and the list says what came of it. */
const told = ref(false);
async function stop_one(job: FixJob): ReturnType<FixesView['stop']> {
    told.value = props.tells;
    return desk.stop(job);
}
async function start_one_now(job: FixJob): ReturnType<FixesView['start_now']> {
    const answer = await desk.start_now(job);
    await focus_said();
    return answer;
}
/** The button that was pressed went away, and what came of it is said here. */
async function focus_said(): Promise<void> {
    await nextTick();
    if (document.activeElement === document.body) said_line.value?.focus();
}
const is_in = computed(() => view.value !== null && view.value.status !== 'loading' && (view.value.whole || view.value.status !== 'ready'));
watch(
    [is_in, () => view.value?.status === 'missing'],
    ([said, without]) => {
        if (said) emit('answered', without);
    },
    { immediate: true }
);
const fixes = computed(() => (known.value ? subject_fixes(props.subjects, jobs.value) : null));
watch([fixes, acting], () =>
    emit('fixes', fixes.value && { rows: fixes.value, acting: acting.value, stop: stop_one, start_now: start_one_now, finish: desk.finish })
);
watch(
    () => open_pulls(jobs.value).join('\n'),
    (refs) => emit('pulls', refs ? refs.split('\n') : [])
);

// ── the line ─────────────────────────────────────────────────────────────────

const counts = computed(() => view.value?.counts ?? null);
const is_queued = (id: string): boolean => fixes.value?.get(id)?.jobs.some(({ state }) => state === 'queued') === true;
// A decision settles a fix that waited and ends a job that was queued, and the line and the row would not say so until the next poll.
watch(
    () => new Map(props.subjects.map(({ id, waits, standing }) => [id, waits ? 'waits' : standing])),
    (now, before) => {
        if ([...before].some(([id, stood]) => now.get(id) !== stood && (stood === 'waits' || is_queued(id)))) desk.refresh();
    }
);
const line = computed(() => {
    if (!counts.value) return '';
    const { working, queued, ready, short } = counts.value;
    const finishing = jobs.value.filter(is_finishing).length;
    const done = is_problems ? finished_since(jobs.value, seen.value) : 0;
    const any = working || queued || ready || short;
    const since = done && `${done} merged and resolved since you last looked`;
    if (props.brief) return since || '';
    return [
        any && `${working} working · ${queued} queued · ${Math.max(0, ready - finishing)} ready`,
        any && finishing && `${finishing} finishing by ${finishing === 1 ? 'itself' : 'themselves'}`,
        any && short && `${short} ended without a fix`,
        any && together.value,
        since,
    ]
        .filter(Boolean)
        .join(' · ');
});
const together = computed(() => jobs_of(jobs.value, props.words));
const startable = computed(() => props.listed.filter((id) => fixes.value?.get(id)?.can_fix));
const finished = computed(() => finished_jobs(jobs.value, props.landed));

/** Some job is on its way to a merge that nobody will press for. */
const can_take_all_back = computed(() => is_problems && jobs.value.some(can_take_back));
async function take_all_back(): Promise<void> {
    await desk.finish_off();
    await focus_said();
}

const { armed, press, disarm } = useArmedAction(ARM_MS);
watch(acting, disarm);

// ── the box ──────────────────────────────────────────────────────────────────

/** What came of a start that left nothing to decide. The next press puts it away. */
const done = ref('');
watch(acting, (now) => {
    if (now === null) return;
    done.value = '';
    // A job's own id is the press that stops it.
    if (!jobs.value.some(({ id }) => id === now)) told.value = false;
});
const said = computed(() => (done.value ? { ok: true, text: done.value } : told.value ? null : view.value?.said));
const status_line = ref<HTMLElement | null>(null);
const said_line = ref<HTMLElement | null>(null);
const all_button = ref<HTMLElement | null>(null);
async function close(text = ''): Promise<void> {
    done.value = props.tells ? '' : text;
    emit('ask', null);
    // The button that was pressed is gone.
    await nextTick();
    (said_line.value ?? all_button.value ?? status_line.value)?.focus();
    emit('closed', text);
}
/** Which press on FIX the box is about, so that another one opens it afresh. */
const opened = ref(0);
watch(
    () => props.asked,
    (ids) => {
        if (ids !== null) opened.value += 1;
    }
);
</script>

<template>
    <div v-if="view && known" class="desk">
        <div class="problems__acts">
            <span ref="status_line" class="desk__line" role="status" tabindex="-1">{{ line }}</span>
            <Teleport v-if="bar !== null" :to="bar" :disabled="bar === undefined">
                <button
                    v-if="startable.length && !asked"
                    ref="all_button"
                    type="button"
                    class="rack-panel-action desk__go"
                    data-act="fix-all"
                    title="Shows what it would start. It starts nothing yet."
                    @click="emit('ask', startable)"
                >
                    <PathIcon v-if="bar" :path="mdiWrench" />{{ words.go }} ALL · {{ at_least(startable.length, whole) }}
                </button>
            </Teleport>
            <Teleport v-if="more !== null" :to="more" :disabled="more === undefined">
                <button
                    v-if="counts?.queued"
                    type="button"
                    class="rack-panel-action"
                    data-act="stop-queued"
                    :title="`What is at work goes on.${together ? ' It stops those of problems and of lessons.' : ''}`"
                    :disabled="acting !== null"
                    @click="press('queued', () => desk.stop_queued())"
                >
                    {{ acting === 'stop_queued' ? 'STOPPING…' : armed === 'queued' ? 'STOP QUEUED? PRESS AGAIN' : 'STOP QUEUED' }}
                </button>
                <button
                    v-if="can_take_all_back"
                    type="button"
                    class="rack-panel-action"
                    data-act="finish-off"
                    title="The jobs go on, and their pull requests are yours to merge."
                    :disabled="acting !== null"
                    @click="take_all_back"
                >
                    {{ acting === 'finish_off' ? 'TAKING BACK…' : 'DON’T MERGE ANY' }}
                </button>
                <button
                    v-if="finished.length"
                    type="button"
                    class="rack-panel-action"
                    data-act="close-finished"
                    :disabled="acting !== null"
                    @click="press('close', () => desk.close_sessions(finished))"
                >
                    {{ acting === 'close' ? 'CLOSING…' : `CLOSE ${finished.length} FINISHED${armed === 'close' ? '? PRESS AGAIN' : ''}` }}
                </button>
                <FixLimit
                    v-if="counts && (counts.queued || counts.working) && !asked"
                    :limit="counts.limit"
                    :disabled="acting !== null"
                    @limit="desk.set_limit"
                />
            </Teleport>
        </div>
        <p v-if="armed === 'close'" class="desk__note">
            The pull request of {{ counted(finished.length, 'job') }} has landed{{ together ? `, ${together}` : '' }}. Only idle sessions
            are closed, and their worktrees stay for the rack's CLEANUP.
        </p>
        <p v-if="view.status === 'failed'" class="desk__note desk__note--warn" role="status">
            Could not read the fix jobs again: {{ view.error }}. This is what was read before. Trying again.
        </p>
        <p v-if="said" ref="said_line" class="desk__note desk__said" tabindex="-1" :class="{ 'desk__note--warn': !said.ok }" role="status">
            {{ said.text }}
        </p>
        <StartFixes
            v-if="asked && fixes"
            :key="opened"
            :ids="asked"
            :words="words"
            :subjects="subjects"
            :fixes="fixes"
            :limit="counts?.limit ?? null"
            :landed="landed"
            :acting="acting !== null"
            :start="desk.start"
            :suggest="desk.suggest"
            :checks="desk.checks"
            @close="close()"
            @done="close"
            @limit="desk.set_limit"
            @queued="emit('queued', $event)"
        />
    </div>
    <p v-else-if="view?.status === 'failed'" class="desk__note desk__note--warn" role="status">
        Could not read the fix jobs: {{ view.error }}. Trying again.
    </p>
</template>

<style scoped>
.desk {
    margin: 8px 0;
}
.desk__line {
    font-variant-numeric: tabular-nums;
}
.desk__line:empty {
    display: none;
}
.desk__go {
    border-color: var(--fui-accent);
    color: var(--rack-text);
}
.desk__note {
    margin: 6px 2px;
    color: var(--rack-muted);
    overflow-wrap: anywhere;
}
.desk__note--warn {
    color: var(--fui-warn);
}
</style>
