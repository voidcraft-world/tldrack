<script setup lang="ts">
/**
 * What an operator can do about the fix of one subject, in its row and where it is open (`full`): FIX, the job that has it
 * with its session and STOP, or why the last one ended short. What is said and when FIX is there: owned by `fix-rows.ts`.
 *
 * STOP takes two presses. Of a ready job it sets the pull request aside, and is called that. A row offers it only when the pull
 * request was closed. The open one offers it always, because GitHub may not have said.
 *
 * A job's reason is an agent's text: interpolated, never bound as HTML.
 */
import type { FixJob } from '@tldrack/schemas/fixes.ts';

import { useArmedAction } from '../composables/useArmedAction.ts';
import { ARM_MS, is_unsettled, job_text, short_text, type SubjectFix } from './fix-rows.ts';
import type { FixWords } from './fix-words.ts';
import { CLOSED_WORD, fix_text, one_line } from './problems-view.ts';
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
    /** What is said beside each pull request, by its link. */
    landed: ReadonlyMap<string, string>;
    full?: boolean;
}>();
const emit = defineEmits<{ fix: []; stop: [job: FixJob]; show_session: [session: string, label: string] }>();

const { armed, press } = useArmedAction(ARM_MS);
const row_of = ({ session }: FixJob): LiveRow | undefined => props.live?.find(({ lineage }) => lineage === session?.lineage);
const word_of = ({ pr }: FixJob): string => props.landed.get(pr ?? '') ?? '';
const may_stop = (job: FixJob): boolean => is_unsettled(job) || props.full || word_of(job) === CLOSED_WORD;
function stop_text(job: FixJob): string {
    const verb = is_unsettled(job) ? 'STOP' : 'SET ASIDE';
    if (props.acting === job.id) return `${verb}…`;
    return armed.value === job.id ? `${verb}? PRESS AGAIN` : verb;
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
                @click="emit('show_session', row_of(job)!.session, row_of(job)!.label)"
            >
                {{ row_of(job)!.label }}
            </button>
            <span v-else-if="job.session && is_unsettled(job)">{{ job.session.name }}</span>
            <span v-if="job_text(job)" :class="{ 'fix__note--warn': job.held || job.session?.now === 'asks' }">{{ job_text(job) }}</span>
            <span v-if="full && job.pr">
                <SafeLink :text="job.pr" :label="fix_text(job.pr)" />{{ word_of(job) ? ` · ${word_of(job)}` : '' }}
            </span>
            <button
                v-if="may_stop(job)"
                type="button"
                class="rack-panel-action"
                data-act="stop-fix"
                :title="
                    is_unsettled(job)
                        ? 'The job is over. Its session stays open.'
                        : `Its pull request stays as it is on GitHub, and ${words.go} can be pressed again.`
                "
                :aria-label="`${stop_text(job)}: ${line}`"
                :disabled="acting !== null"
                @click="press(job.id, () => emit('stop', job))"
            >
                {{ stop_text(job) }}
            </button>
        </div>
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
