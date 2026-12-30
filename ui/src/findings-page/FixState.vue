<script setup lang="ts">
/**
 * What an operator can do about the fix of one subject, in its row and where it is open (`full`): FIX, the job that has it
 * with its session and STOP, or why the last one ended short. What is said and when FIX is there: owned by `fix-rows.ts`.
 *
 * STOP takes two presses. Of a ready job it sets the pull request aside, and is called that. A row offers it only when the pull
 * request was closed. The open one offers it always, because GitHub may not have said.
 *
 * MERGE WHEN GREEN takes two presses too, because a merge cannot be taken back. DON'T MERGE takes one. Which job has either, and
 * what is said of one that finishes by itself: owned by `fix-finish.ts`. When it waits for the operator, the row has what an ordinary
 * pull request has where it is open: its link and SET ASIDE.
 *
 * A job's reason and its proof are an agent's text: interpolated, never bound as HTML.
 */
import type { FixJob } from '@tldrack/schemas/fixes.ts';

import type { SessionLabel } from '../agent-rack/findings-view.ts';
import { useArmedAction } from '../composables/useArmedAction.ts';
import { FINISH_NOTICE, can_ask_finish, can_take_back, finish_step, is_by_commit } from './fix-finish.ts';
import { finishing } from './fix-jobs.ts';
import { ARM_MS, is_unsettled, job_text, short_text, type SubjectFix } from './fix-rows.ts';
import type { FixWords } from './fix-words.ts';
import { CLOSED_WORD, LANDED_WORD, fix_text, one_line } from './problems-view.ts';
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
    full?: boolean;
}>();
const emit = defineEmits<{
    fix: [];
    stop: [job: FixJob];
    finish: [job: FixJob, on: boolean];
    show_session: [session: string, label: string];
}>();

const { armed, press } = useArmedAction(ARM_MS);
const row_of = ({ session }: FixJob): LiveRow | undefined => props.live?.find(({ lineage }) => lineage === session?.lineage);
function job_label(job: FixJob): string {
    const { session } = job;
    return (session && props.session_label?.(session.lineage, session.name)) ?? row_of(job)?.label ?? session?.name ?? '';
}
const word_of = ({ pr }: FixJob): string => props.landed.get(pr ?? '') ?? '';
/** It was to finish by itself, and is the operator's now. */
const is_left = (job: FixJob): boolean => finish_step(job)?.stage === 'ready';
const may_stop = (job: FixJob): boolean => is_unsettled(job) || props.full || word_of(job) === CLOSED_WORD || is_left(job);
function stop_text(job: FixJob): string {
    const verb = is_unsettled(job) ? 'STOP' : 'SET ASIDE';
    if (props.acting === job.id) return `${verb}…`;
    return armed.value === job.id ? `${verb}? PRESS AGAIN` : verb;
}
function finish_note(job: FixJob): string {
    // Merged by hand, which the bridge does not look for while something else is missing.
    if (is_left(job) && job.finish?.merged_at === null && word_of(job) === LANDED_WORD)
        return 'Waits for you: it has landed, so RESOLVE it.';
    return finish_step(job)?.note ?? '';
}
/** What a press would do about finishing by itself: null when there is no such press. */
function finish_press(job: FixJob): { on: boolean; key: string; text: string } | null {
    const on = can_ask_finish(job) && word_of(job) !== LANDED_WORD && word_of(job) !== CLOSED_WORD;
    if (!on && !can_take_back(job)) return null;
    const key = finishing(job.id);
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
const short_line = (job: FixJob): string => (props.full ? short_text(job, props.words) : one_line(short_text(job, props.words), 200));
</script>

<template>
    <div class="fix" :class="{ 'fix--full': full }">
        <div v-for="job in fix.jobs" :key="job.id" class="fix__job" :data-job="job.id">
            <button
                v-if="row_of(job)"
                type="button"
                class="fix__session"
                title="Show this session on the rack"
                @click="emit('show_session', row_of(job)!.session, job_label(job))"
            >
                {{ job_label(job) }}
            </button>
            <span v-else-if="job.session && is_unsettled(job)">{{ job_label(job) }}</span>
            <span v-if="job_text(job)" :class="{ 'fix__note--warn': job.held || job.session?.now === 'asks' }">{{ job_text(job) }}</span>
            <span v-if="finish_note(job)" :class="{ 'fix__note--warn': is_left(job) }">{{ finish_note(job) }}</span>
            <span v-if="(full || is_left(job)) && job.pr">
                <SafeLink :text="job.pr" :label="fix_text(job.pr)" />{{ full && word_of(job) ? ` · ${word_of(job)}` : '' }}
            </span>
            <button
                v-if="may_stop(job)"
                type="button"
                class="rack-panel-action"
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
                {{ stop_text(job) }}
            </button>
            <button
                v-if="finish_press(job)"
                type="button"
                class="rack-panel-action"
                :data-act="finish_press(job)!.on ? 'merge-when-green' : 'dont-merge'"
                :aria-label="`${finish_press(job)!.text}: ${line}`"
                :disabled="acting !== null && acting !== finish_press(job)!.key"
                @click="press_finish(job)"
            >
                {{ finish_press(job)!.text }}
            </button>
            <span v-if="armed === finishing(job.id)" role="status">{{ FINISH_NOTICE }}</span>
        </div>
        <p v-if="fix.proof" class="fix__proof">Its agent’s proof: {{ full ? fix.proof : one_line(fix.proof, 200) }}</p>
        <p v-if="fix.short" class="fix__short">{{ short_line(fix.short) }}</p>
        <button
            v-if="fix.can_fix"
            type="button"
            class="rack-panel-action fix__go"
            data-act="fix"
            title="Shows what it would start. It starts nothing yet."
            :aria-label="`${words.go}${fix.short ? ' AGAIN' : ''}: ${line}`"
            @click="emit('fix')"
        >
            {{ words.go }}{{ fix.short ? ' AGAIN' : '' }}
        </button>
    </div>
</template>

<style scoped>
.fix,
.fix__job {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 10px;
}
.fix {
    color: var(--rack-muted);
    font-size: 0.9em;
    overflow-wrap: anywhere;
}
.fix--full {
    margin: 10px 0;
    font-size: 1em;
}
.fix__proof {
    flex: 1 1 100%;
    margin: 0;
}
.fix--full .fix__proof {
    white-space: pre-wrap;
}
.fix__short {
    margin: 0;
    color: var(--fui-warn);
}
.fix--full .fix__short {
    flex: 1 1 100%;
    white-space: pre-wrap;
}
.fix__note--warn {
    color: var(--fui-warn);
}
.fix__go {
    border-color: var(--fui-accent);
    color: var(--rack-text);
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
