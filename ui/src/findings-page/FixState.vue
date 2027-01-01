<script setup lang="ts">
/**
 * What an operator can do about the fix of one subject, in its row (`row`), where it is open (`full`), and among what is at work in
 * LESSONS: FIX, the job that has it with its session and STOP, or why the last one ended short. What is said and when FIX is there:
 * owned by `fix-rows.ts`. The slot is for presses that are not about a job, after these.
 *
 * WHAT IS SAID AND WHAT IS PRESSED ARE TWO PARTS, `fix__notes` and `fix__acts`, and a row puts each in a place of its own. A row
 * says OPEN for the session and not its name, and has no link: the list draws every pull request the same way.
 *
 * STOP takes two presses. Of a ready job it sets the pull request aside, and is called that. A row offers it only when the pull
 * request was closed. The open one offers it always, because GitHub may not have said.
 *
 * START NOW is there while a job waits for the pull request that its problem was found in, and ends that wait for good. GitHub cannot
 * always say that a bug is on the default branch, so without it such a job would wait for ever. It takes one press: FIX has shown
 * already what starts, and STOP is beside it.
 *
 * MERGE WHEN GREEN takes two presses too, because a merge cannot be taken back. DON'T MERGE takes one. Which job has either, and
 * what is said of one that finishes by itself: owned by `fix-finish.ts`. When it waits for the operator, the row has what an ordinary
 * pull request has where it is open: its link and SET ASIDE.
 *
 * A job's reason and its proof are an agent's text: interpolated, never bound as HTML.
 */
import { computed } from 'vue';

import type { FixJob } from '@tldrack/schemas/fixes.ts';

import type { SessionLabel } from '../agent-rack/findings-view.ts';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { mdiClose, mdiConsole, mdiPlay, mdiSourceBranch, mdiWrench } from '../config/icons.ts';
import { FINISH_NOTICE, finish_step, is_by_commit } from './fix-finish.ts';
import { finishing, starting_now } from './fix-jobs.ts';
import {
    ARM_MS,
    is_unsettled,
    job_text,
    merge_press,
    needs_operator,
    row_can_stop,
    short_text,
    waits_for_pull,
    type FixStateEmits,
    type SubjectFix,
} from './fix-rows.ts';
import type { FixWords } from './fix-words.ts';
import PathIcon from './PathIcon.vue';
import { LANDED_WORD, fix_text, one_line } from './problems-view.ts';
import SafeLink from './SafeLink.vue';
import type { LiveRow } from './use-section.ts';

const props = defineProps<{
    words: FixWords;
    fix: SubjectFix;
    /** The subject in a few words, for who hears the buttons and does not see the row. */
    line: string;
    /** The press that is out. */
    acting: string | null;
    live: readonly LiveRow[] | null;
    session_label?: SessionLabel;
    /** What is said beside each pull request, by its link. */
    landed: ReadonlyMap<string, string>;
    row?: boolean;
    full?: boolean;
}>();
const emit = defineEmits<FixStateEmits>();

const { armed, press } = useArmedAction(ARM_MS);
const row_of = ({ session }: FixJob): LiveRow | undefined => props.live?.find(({ lineage }) => lineage === session?.lineage);
function job_label(job: FixJob): string {
    const { session } = job;
    return (session && props.session_label?.(session.lineage, session.name)) ?? row_of(job)?.label ?? session?.name ?? '';
}
function show_session(job: FixJob): void {
    const row = row_of(job);
    if (row) emit('show_session', row.session, job_label(job));
}
const word_of = ({ pr }: FixJob): string => props.landed.get(pr ?? '') ?? '';
const may_stop = (job: FixJob): boolean => props.full || row_can_stop(job, word_of(job));
function stop_text(job: FixJob): string {
    const verb = is_unsettled(job) ? 'STOP' : 'SET ASIDE';
    if (props.acting === job.id) return `${verb}…`;
    return armed.value === job.id ? `${verb}? PRESS AGAIN` : verb;
}
function finish_note(job: FixJob): string {
    const step = finish_step(job);
    // Merged by hand, which the bridge does not look for while something else is missing.
    if (step?.stage === 'ready' && job.finish?.merged_at === null && word_of(job) === LANDED_WORD)
        return 'Waits for you: it has landed, so RESOLVE it.';
    return step?.note ?? '';
}
/** Each job with what there is to say of it. In a row, one that only works has nothing. */
const notes = computed(() =>
    props.fix.jobs
        .map((job) => ({
            job,
            name: (!props.row || props.fix.jobs.length > 1) && (row_of(job) || (job.session && is_unsettled(job))) ? job_label(job) : '',
            said: [job_text(job), finish_note(job)].filter(Boolean),
            link: props.full ? job.pr : null,
        }))
        .filter(({ job, name, said, link }) => name || said.length || link || armed.value === finishing(job.id))
);
/** What a press would do about finishing by itself: null when there is no such press. */
function finish_press(job: FixJob): { on: boolean; key: string; text: string } | null {
    const kind = merge_press(job, word_of(job));
    if (kind === null) return null;
    const key = finishing(job.id);
    const on = kind === 'ask';
    const verb = on ? 'MERGE WHEN GREEN' : is_by_commit(job) ? 'DON’T RESOLVE' : 'DON’T MERGE';
    return { on, key, text: props.acting === key ? `${verb}…` : armed.value === key ? `${verb}? PRESS AGAIN` : verb };
}
function press_finish(job: FixJob): void {
    const now = finish_press(job);
    // It is not disabled while its own press is out, so that it keeps the focus.
    if (now === null || props.acting !== null) return;
    if (now.on) press(now.key, () => emit('finish', job, true));
    else emit('finish', job, false);
}
const cut = (text: string): string => (props.full ? text : one_line(text, 200));
</script>

<template>
    <div class="fix" :class="{ 'fix--full': full }">
        <div v-if="notes.length || fix.proof || fix.short" class="fix__notes">
            <p
                v-for="{ job, name, said, link } in notes"
                :key="job.id"
                class="fix__note"
                :class="{ 'fix__note--warn': needs_operator(job) }"
            >
                <button
                    v-if="name && row_of(job)"
                    type="button"
                    class="fix__session"
                    title="Show this session on the rack"
                    @click="show_session(job)"
                >
                    {{ name }}
                </button>
                <span v-else-if="name">{{ name }}</span>
                <span v-for="text in said" :key="text">{{ text }}</span>
                <span v-if="link"><SafeLink :text="link" :label="fix_text(link)" />{{ word_of(job) ? ` · ${word_of(job)}` : '' }}</span>
                <span v-if="armed === finishing(job.id)" role="status">{{ FINISH_NOTICE }}</span>
            </p>
            <p v-if="fix.proof" class="fix__note fix__proof">Its agent’s proof: {{ cut(fix.proof) }}</p>
            <p v-if="fix.short" class="fix__note fix__short">{{ cut(short_text(fix.short, words)) }}</p>
        </div>
        <div class="fix__acts">
            <template v-for="job in fix.jobs" :key="job.id">
                <button
                    v-if="row && row_of(job)"
                    type="button"
                    class="rack-panel-action"
                    :class="{ 'act--go': job.session?.now === 'asks' }"
                    data-act="open-session"
                    :title="`Show ${job_label(job)} on the rack`"
                    :aria-label="`OPEN ${job_label(job)}: ${line}`"
                    @click="show_session(job)"
                >
                    <PathIcon :path="mdiConsole" />OPEN
                </button>
                <button
                    v-if="waits_for_pull(job)"
                    type="button"
                    class="rack-panel-action"
                    data-act="start-now"
                    title="Does not wait for the pull request. An agent starts on the default branch as it is now, when its turn comes."
                    :aria-label="`START NOW: ${line}`"
                    :disabled="acting !== null"
                    @click="emit('start_now', job)"
                >
                    <PathIcon :path="mdiPlay" />{{ acting === starting_now(job.id) ? 'STARTING…' : 'START NOW' }}
                </button>
                <button
                    v-if="finish_press(job)"
                    type="button"
                    class="rack-panel-action"
                    :class="finish_press(job)!.on && !is_unsettled(job) ? 'act--go' : 'act--plain'"
                    :data-act="finish_press(job)!.on ? 'merge-when-green' : 'dont-merge'"
                    :aria-label="`${finish_press(job)!.text}: ${line}`"
                    :disabled="acting !== null && acting !== finish_press(job)!.key"
                    @click="press_finish(job)"
                >
                    <PathIcon :path="mdiSourceBranch" />{{ finish_press(job)!.text }}
                </button>
                <button
                    v-if="may_stop(job)"
                    type="button"
                    class="rack-panel-action act--quiet"
                    data-act="stop-fix"
                    :title="
                        is_unsettled(job)
                            ? 'The job is over. Its session stays open.'
                            : `Its ${is_by_commit(job) ? 'commit' : 'pull request'} stays as it is on GitHub, and ${words.go} can be pressed again.`
                    "
                    :aria-label="`${stop_text(job)}: ${line}`"
                    :disabled="acting !== null"
                    @click="press(job.id, () => emit('stop', job))"
                >
                    <PathIcon :path="mdiClose" />{{ stop_text(job) }}
                </button>
            </template>
            <button
                v-if="fix.can_fix"
                type="button"
                class="rack-panel-action act--go"
                data-act="fix"
                title="Shows what it would start. It starts nothing yet."
                :aria-label="`${words.go}${fix.short ? ' AGAIN' : ''}: ${line}`"
                @click="emit('fix')"
            >
                <PathIcon :path="mdiWrench" />{{ words.go }}{{ fix.short ? ' AGAIN' : '' }}
            </button>
            <slot></slot>
        </div>
    </div>
</template>

<style scoped>
.fix,
.fix__acts,
.fix__note {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 10px;
}
.fix {
    color: var(--rack-muted);
    font-size: 13px;
    overflow-wrap: anywhere;
}
.fix__notes {
    display: grid;
    gap: 4px;
    min-width: 0;
}
.fix__note {
    gap: 2px 10px;
    margin: 0;
}
.fix__acts {
    gap: 6px;
}
.fix .rack-panel-action {
    display: inline-flex;
    align-items: center;
    gap: 6px;
}
.fix--full {
    flex-direction: column;
    align-items: stretch;
    font-size: 14px;
}
.fix--full .fix__proof,
.fix--full .fix__short {
    white-space: pre-wrap;
}
.fix__note--warn,
.fix__short {
    color: var(--fui-warn);
}
.fix__session {
    padding: 0;
    border: 0;
    background: none;
    color: var(--color-accent-green, #93ffd4);
    font: inherit;
    text-align: left;
    text-decoration: underline;
    cursor: pointer;
}
@media (max-width: 599.98px) {
    .fix__session {
        min-width: 44px;
        min-height: 44px;
    }
}
</style>
