<script setup lang="ts">
/**
 * One problem in the list (`ProblemsTab.vue`): who found it, its first sentence on one line, its pull requests, how old it is, and
 * what can be done about it now. A second line is there only when a fix job has something to say. Everything else about it is in
 * the open problem (`ProblemPane.vue`), and in the tips.
 *
 * THE ICON IS WHO FOUND IT, until a fix has more to say: an agent works on it, its fix is ready, or its agent gave up. Under the
 * pointer and in Select mode the icon is the tick box of the row.
 *
 * WHAT IS DRAWN AS A SIGN IS READ OUT AS WORDS: the state, and the number of reports also when it is one.
 *
 * Every text here is whatever some session wrote: interpolated, never bound as HTML. Only `SafeLink.vue` makes an address.
 */
import { computed } from 'vue';

import type { FindingDecision } from '@tldrack/schemas/findings.ts';
import type { FixJob } from '@tldrack/schemas/fixes.ts';

import { closed_ago } from '../agent-rack/ago.ts';
import type { SessionLabel } from '../agent-rack/findings-view.ts';
import { mdiUndo } from '../config/icons.ts';
import DecisionButtons from './DecisionButtons.vue';
import type { SubjectFix } from './fix-rows.ts';
import { PROBLEM_WORDS } from './fix-words.ts';
import FixState from './FixState.vue';
import FoundBy from './FoundBy.vue';
import PathIcon from './PathIcon.vue';
import { STANDING_WORDS, counted, fix_text, one_line, seen_in_pulls, title_of, type Problem } from './problems-view.ts';
import { row_buttons } from './row-decisions.ts';
import SafeLink from './SafeLink.vue';
import type { LiveRow } from './use-section.ts';

const props = defineProps<{
    problem: Problem;
    /** Where its fix stands; null with a bridge that has no fix jobs, and until they were read. */
    fix: SubjectFix | null;
    /** It is the one that is open. */
    open: boolean;
    /** The list is in Select mode. */
    picking: boolean;
    /** The list is of every state, so each says its own. */
    mixed: boolean;
    /** A press on a fix job that is out, and whether a decision is. */
    acting: string | null;
    sending: boolean;
    live: readonly LiveRow[] | null;
    session_label: SessionLabel;
    landed: ReadonlyMap<string, string>;
}>();
const selected = defineModel<string[]>('selected', { required: true });
const emit = defineEmits<{
    open: [];
    decide: [decision: FindingDecision];
    fix: [];
    stop: [job: FixJob];
    finish: [job: FixJob, on: boolean];
    show_session: [session: string, label: string];
}>();

/** A name in backticks is code where the problem is open. Here the line is read as one. */
const line = computed(() => one_line(title_of(props.problem)[0]).replaceAll('`', ''));
const buttons = computed(() => row_buttons(props.problem, props.fix, props.landed));
const is_solved = computed(() => props.problem.standing === 'resolved');

const word = computed(() => props.fix?.word ?? STANDING_WORDS[props.problem.standing]);
/** It says more than the list it is in. */
const says_word = computed(() => {
    const { fix, problem } = props;
    if (props.mixed || fix?.stage === 'ready') return true;
    return fix ? fix.stage === 'working' && fix.word !== 'Working' : problem.standing === 'fix_waits';
});

/** The pull requests of its fix, then those it was found in. */
const pulls = computed(() => {
    const said = (ref: string): string => {
        const landed = props.landed.get(ref);
        return landed ? `, ${landed}` : '';
    };
    const fixed = [props.problem.fix?.ref, ...(props.fix?.jobs ?? []).map(({ pr }) => pr)].filter(
        (ref) => ref !== undefined && ref !== null
    );
    const of_fix = [...new Set(fixed)].map((ref) => ({
        ref,
        about: `Its fix: ${fix_text(ref)}${said(ref)}${props.fix?.is_aside ? ', set aside' : ''}`,
    }));
    const found = seen_in_pulls(props.problem).filter((ref) => !fixed.includes(ref));
    return [...of_fix, ...found.map((ref) => ({ ref, about: `Found in ${fix_text(ref)}${said(ref)}` }))];
});
/** `#12` of one on GitHub. */
const short_name = (ref: string): string => fix_text(ref).replace(/^[\w.-]+\/[\w.-]+(?=[#@])/, '');

/** Who settled it, when that was nobody's press here. */
const settled_by = computed(() => {
    if (!is_solved.value) return '';
    if (props.problem.by_agent) return 'by an agent';
    return props.fix?.by_itself ? 'by itself' : props.problem.fix ? '' : 'no fix recorded';
});
const when = (at: number): string => new Date(at * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
const at = computed(() => (is_solved.value ? props.problem.settled : null) ?? props.problem.last);
const times = computed(() => {
    const { first, last, settled } = props.problem;
    const reported = first === last ? `Reported ${when(first)}` : `Reported first ${when(first)}, last ${when(last)}`;
    return settled === null ? reported : `Resolved ${when(settled)}. ${reported}`;
});
</script>

<template>
    <li class="problems__row" :class="{ 'problems__row--open': open, 'problems__row--picking': picking }">
        <FoundBy class="problems__source" :problem="problem" :fix="fix" :session_label="session_label">
            <label class="problems__tick">
                <input
                    v-model="selected"
                    type="checkbox"
                    class="problems__check"
                    :value="problem.id"
                    :disabled="!problem.knows_groups || problem.headless"
                    :aria-label="`Select: ${line}`"
                />
            </label>
        </FoundBy>
        <button
            type="button"
            class="problems__open"
            :data-problem="problem.id"
            :aria-current="open"
            :title="one_line(problem.findings[0].description, 1000)"
            @click="emit('open')"
        >
            <span class="problems__line">{{ line }}</span>
            <span class="problems__marks">
                <span
                    class="problems__standing"
                    :class="{ problems__unseen: !says_word }"
                    :data-standing="problem.standing"
                    :data-stage="fix?.stage"
                    >{{ word }}</span
                >
                <span
                    class="problems__times"
                    :class="{ problems__unseen: problem.reports === 1 }"
                    :title="`Reported ${counted(problem.reports, 'time')}`"
                >
                    <span aria-hidden="true">×</span><span class="problems__count">{{ problem.reports }}</span>
                    <span class="problems__unseen">{{ problem.reports === 1 ? 'report' : 'reports' }}</span>
                </span>
                <span
                    v-if="problem.standing === 'came_back'"
                    class="problems__back"
                    role="img"
                    aria-label="Came back after a fix"
                    title="Came back after a fix"
                    ><PathIcon :path="mdiUndo"
                /></span>
            </span>
        </button>
        <div class="problems__side">
            <span v-if="settled_by" class="problems__meta">{{ settled_by }}</span>
            <SafeLink
                v-for="pull in pulls"
                :key="pull.ref"
                class="problems__pull"
                :text="pull.ref"
                :label="short_name(pull.ref)"
                :title="pull.about"
                :aria-label="pull.about"
            />
            <span class="problems__age" :title="times">{{ closed_ago(at, Date.now()) }}</span>
        </div>
        <FixState
            v-if="fix"
            row
            class="problems__fix"
            :words="PROBLEM_WORDS"
            :fix="fix"
            :line="line"
            :acting="acting"
            :live="live"
            :session_label="session_label"
            :landed="landed"
            @fix="emit('fix')"
            @stop="(job) => emit('stop', job)"
            @finish="(job, on) => emit('finish', job, on)"
            @show_session="(session, label) => emit('show_session', session, label)"
        >
            <DecisionButtons :buttons="buttons" :line="line" :disabled="sending" @decide="emit('decide', $event)" />
        </FixState>
        <div v-else class="problems__presses">
            <DecisionButtons :buttons="buttons" :line="line" :disabled="sending" @decide="emit('decide', $event)" />
        </div>
    </li>
</template>

<style scoped>
.problems__row {
    display: grid;
    grid-template-columns: 32px minmax(0, 1fr) auto auto;
    align-content: center;
    align-items: center;
    column-gap: 14px;
    min-height: 56px;
    padding: 0 12px 0 14px;
}
.problems__row + .problems__row {
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 28%, transparent);
}
.problems__row:hover {
    background: color-mix(in srgb, var(--rack-raised) 45%, var(--rack-surface));
}
.problems__row--open,
.problems__row--open:hover {
    background: var(--rack-raised);
    box-shadow: inset 3px 0 0 var(--fui-accent);
}
/* A press on one of its jobs and what that says go in two places of the row, and the presses stay the last. */
.problems__fix {
    display: contents;
}
.problems__fix :deep(.fix__notes) {
    grid-row: 2;
    grid-column: 2 / span 2;
    padding-bottom: 9px;
}
.problems__fix :deep(.fix__acts),
.problems__presses {
    display: flex;
    grid-row: 1;
    grid-column: 4;
    flex-wrap: nowrap;
    justify-content: flex-end;
    gap: 6px;
}
.problems__source {
    position: relative;
    width: 32px;
    height: 32px;
}
.problems__tick {
    display: grid;
    position: absolute;
    inset: 0;
    border-radius: 6px;
    place-items: center;
}
.problems__check {
    width: 18px;
    height: 18px;
    margin: 0;
    accent-color: var(--fui-accent);
    opacity: 0;
}
.problems__check:checked,
.problems__check:focus-visible,
.problems__row--picking .problems__check:not(:disabled) {
    opacity: 1;
}
.problems__source:has(.problems__check:is(:checked, :focus-visible)) :deep(.found__icon),
.problems__row--picking .problems__source:has(.problems__check:not(:disabled)) :deep(.found__icon) {
    visibility: hidden;
}
@media (hover: hover) {
    .problems__row:hover .problems__check:not(:disabled) {
        opacity: 1;
    }
    .problems__row:hover .problems__source:has(.problems__check:not(:disabled)) :deep(.found__icon) {
        visibility: hidden;
    }
}
.problems__open {
    display: flex;
    align-items: center;
    gap: 9px;
    min-width: 0;
    min-height: 44px;
    padding: 0;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.problems__line {
    min-width: 0;
    overflow: hidden;
    font-size: 16px;
    font-weight: 500;
    line-height: 1.4;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.problems__open:hover .problems__line {
    text-decoration: underline;
    text-decoration-color: var(--fui-accent);
    text-underline-offset: 3px;
}
.problems__marks {
    display: flex;
    position: relative;
    flex: none;
    align-items: center;
    gap: 9px;
}
.problems__standing {
    color: var(--rack-muted);
    font-size: 13px;
    font-weight: 600;
    white-space: nowrap;
}
.problems__standing[data-stage='working'] {
    color: var(--fui-accent);
}
.problems__standing[data-standing='fix_waits']:not([data-stage='todo'], [data-stage='working']),
.problems__standing[data-stage='ready'] {
    color: var(--color-accent-green, #93ffd4);
}
.problems__times {
    padding: 1px 7px;
    border-radius: 10px;
    background: var(--rack-raised);
    font-size: 12.5px;
    font-weight: 650;
    font-variant-numeric: tabular-nums;
}
.problems__row--open .problems__times {
    background: var(--rack-surface);
}
.problems__back {
    display: grid;
    width: 24px;
    height: 24px;
    border-radius: 50%;
    background: color-mix(in srgb, var(--fui-bad, #ff7b72) 12%, transparent);
    color: var(--fui-bad, #ff7b72);
    place-items: center;
}
/* Read out, and not drawn: what a sign beside it says. */
.problems__unseen {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
}
.problems__side {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 10px;
    color: var(--rack-muted);
    font-size: 13px;
    white-space: nowrap;
}
.problems__side .problems__pull {
    padding: 2px 7px;
    border-radius: 4px;
    background: var(--rack-raised);
    color: var(--rack-text);
    font-size: 12.5px;
    font-weight: 600;
    text-decoration: none;
}
.problems__side a.problems__pull:hover {
    color: var(--fui-accent);
    text-decoration: underline;
}
.problems__age {
    min-width: 30px;
    text-align: right;
    font-variant-numeric: tabular-nums;
}
/* Too narrow for one line: the presses go under the text. */
@container problems-list (max-width: 759.98px) {
    .problems__row {
        grid-template-columns: 32px minmax(0, 1fr) auto;
        padding-block: 8px;
    }
    .problems__open {
        flex-direction: column;
        align-items: flex-start;
        justify-content: center;
        gap: 2px;
    }
    .problems__line {
        display: -webkit-box;
        white-space: normal;
        overflow-wrap: anywhere;
        -webkit-box-orient: vertical;
        -webkit-line-clamp: 2;
    }
    .problems__fix :deep(.fix__notes) {
        padding-block: 2px 4px;
    }
    .problems__fix :deep(.fix__acts),
    .problems__presses {
        flex-wrap: wrap;
        grid-row: 3;
        grid-column: 2 / -1;
        justify-content: flex-start;
        padding-top: 4px;
    }
    .problems__fix :deep(.fix__acts:empty),
    .problems__presses:empty {
        display: none;
    }
}
/* A finger needs more room than a pointer. */
@media (max-width: 599.98px) {
    .problems__row {
        column-gap: 8px;
        grid-template-columns: 44px minmax(0, 1fr) auto;
        padding-inline: 6px 10px;
    }
    .problems__source {
        display: grid;
        width: 44px;
        height: 44px;
        place-items: center;
    }
    .problems__check {
        width: 20px;
        height: 20px;
    }
    .problems__fix :deep(.fix__acts),
    .problems__presses {
        grid-column: 1 / -1;
    }
    .problems__side .problems__pull {
        display: grid;
        min-width: 44px;
        min-height: 44px;
        box-sizing: border-box;
        background: none;
        place-items: center;
        text-decoration: underline;
    }
}
</style>
