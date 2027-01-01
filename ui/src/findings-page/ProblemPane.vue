<script setup lang="ts">
/**
 * The open problem, beside the list (`ProblemsTab.vue`): what is wrong, why it matters and an example, then what can be done about
 * it, and the rest folded under that. What a press sends: owned by `problems-view.ts`. Which decisions there are, and the words that
 * go with a press when the operator wrote none: owned by `row-decisions.ts`.
 *
 * ONE PRESS DECIDES ABOUT ALL OF IT, at the revs that the operator read. Those are the ones on screen while the reason is
 * empty, and the ones from when they began to write after that. When any report moved, joined or left since, nothing can be
 * pressed until they say that they read what stands now. What they wrote stays, also after a refusal and after no answer.
 *
 * WHAT IS DRAWN IS ONE REPORT: the main one, until the operator opens another in REPORTS. The title stays the problem's.
 *
 * EVERY VALUE IS TEXT: interpolated, never bound as HTML. Only `SafeLink.vue` makes an address.
 */
import { computed, nextTick, ref, watch } from 'vue';

import type { FindingDecision, FindingFix, FindingRecord } from '@tldrack/schemas/findings.ts';

import { closed_ago } from '../agent-rack/ago.ts';
import type { FindingsCommand, FindingsDetail, FindingsOutcome } from '../agent-rack/findings-client.ts';
import { STATE_WORDS, type SessionLabel, actor_text, entry_text, link_text, make_fix, progress_text } from '../agent-rack/findings-view.ts';
import { head_and_rest } from '../agent-rack/first-sentence.ts';
import { mdiBug } from '../config/icons.ts';
import CodeText from './CodeText.vue';
import type { FixesView, FixStateEmits } from './fix-rows.ts';
import { PROBLEM_WORDS } from './fix-words.ts';
import FixState from './FixState.vue';
import FoundBy from './FoundBy.vue';
import PaneActs from './PaneActs.vue';
import PathIcon from './PathIcon.vue';
import {
    STANDING_WORDS,
    change_since,
    counted,
    fix_text,
    one_line,
    outcome_line,
    presses_for,
    review_of,
    revs_of,
    seen_in_pulls,
    title_of,
    ungroup_action,
    type Problem,
    type ProblemDraft,
    type ReviewOf,
} from './problems-view.ts';
import { decide as decision_of, pane_buttons } from './row-decisions.ts';
import SafeLink from './SafeLink.vue';
import type { LiveRow } from './use-section.ts';

const props = defineProps<{
    problem: Problem;
    /** The report of it that is being read. */
    reading: FindingsDetail;
    /** The last press, when it was about this problem. */
    outcome: FindingsOutcome | null;
    /** A press is out, about this problem or another. */
    sending: boolean;
    /** Known problems that look like this one. */
    alike: readonly { problem: Problem; strength: 'strong' | 'weak' }[];
    /** The rack's live rows; null until they were read. */
    live: readonly LiveRow[] | null;
    session_label: SessionLabel;
    /** Where the fix of each problem stands. Null with a bridge that has no fix jobs. */
    fixes: FixesView | null;
    landed: ReadonlyMap<string, string>;
    /** The page can draw a review's report. */
    reviews_on?: boolean;
}>();
const draft = defineModel<ProblemDraft | undefined>('draft');
const emit = defineEmits<
    FixStateEmits & {
        act: [command: FindingsCommand];
        close: [];
        select_both: [id: string];
        show_review: [review: ReviewOf];
    }
>();

const head = computed(() => props.problem.findings[0]);
const report = computed(() => props.problem.findings.find(({ id }) => id === props.reading.id) ?? head.value);
const is_main = computed(() => report.value.id === head.value.id);
const title = computed(() => title_of(props.problem)[0]);
/** What the title does not say already. */
const wrong = computed(() => (is_main.value ? head_and_rest(head.value.description)[1] : report.value.description));
const progress = computed(() => props.fixes?.rows.get(props.problem.id) ?? null);
const review = computed(() => (props.reviews_on ? review_of(props.problem, report.value.id, props.reading.history) : null));

const ago = (at: number): string => closed_ago(at, Date.now());
const when = (at: number): string => new Date(at * 1000).toLocaleString();
const row_of = (lineage: string): LiveRow | undefined => props.live?.find((row) => row.lineage === lineage);
const fix_by = ({ by, at }: FindingFix): string => `${by === 'agent' ? 'claimed by an agent' : 'linked by you'} · ${ago(at)}`;
const settled_by = computed(() => (props.problem.by_agent ? ' · by an agent' : progress.value?.by_itself ? ' · by itself' : ''));
const pull_text = (ref: string): string => {
    const word = props.landed.get(ref);
    return `${fix_text(ref)}${word ? ` · ${word}` : ''}`;
};

// ── deciding ─────────────────────────────────────────────────────────────────

const moved = computed(() => (draft.value ? change_since(draft.value.revs, props.problem) : null));
const locked = computed(() => props.sending || moved.value !== null);
const said = computed(() => (props.outcome && !props.outcome.batch ? outcome_line(props.outcome) : ''));
const error = ref('');
const reason_box = ref<HTMLTextAreaElement | null>(null);

const reason = computed({
    get: () => draft.value?.text ?? '',
    set: (text) => {
        error.value = '';
        // An emptied box that nothing moved under is no draft. One that something did move under still has to be read.
        draft.value = text === '' && moved.value === null ? undefined : { text, revs: draft.value?.revs ?? revs_of(props.problem) };
    },
});
const buttons = computed(() => pane_buttons(props.problem, progress.value, reason.value));
/** They are drawn with the problem's id as their key, so that one that waits for its second press does not wait on the next problem. */
const acts = computed(() => ({ buttons: buttons.value, review: review.value, line: one_line(title.value), disabled: locked.value }));
function decide(decision: FindingDecision): void {
    if (locked.value) return;
    const made = decision_of(props.problem, decision, reason.value);
    error.value = made.ok ? '' : made.error;
    if (!made.ok) {
        reason_box.value?.focus();
        return;
    }
    draft.value ??= { text: '', revs: revs_of(props.problem) };
    emit('act', { do: 'send', action: made.action });
}
function accept(): void {
    draft.value = reason.value === '' ? undefined : { text: reason.value, revs: revs_of(props.problem) };
    emit('act', { do: 'clear' });
    void nextTick(() => reason_box.value?.focus());
}

const fix_ref = ref('');
const fix_error = ref('');
function link_fix(): void {
    if (props.sending) return;
    const made = make_fix(head.value.id, head.value.rev, fix_ref.value);
    fix_error.value = made.ok ? '' : made.error;
    if (made.ok) emit('act', { do: 'send', action: made.action });
}
watch(
    () => props.problem.id,
    () => {
        error.value = '';
        fix_error.value = '';
        fix_ref.value = '';
    }
);
watch(
    () => props.outcome?.status === 'done' && props.outcome.action === 'link',
    (linked) => {
        if (linked) fix_ref.value = '';
    }
);

function read(finding: FindingRecord): void {
    emit('act', { do: 'read', id: finding.id });
}
</script>

<template>
    <article class="pane">
        <header class="pane__head">
            <FoundBy :problem="problem" :fix="progress" :session_label="session_label" />
            <p class="pane__state">
                <span class="pane__word">{{ progress?.word ?? STANDING_WORDS[problem.standing] }}</span> ·
                {{ counted(problem.reports, 'report') }}
            </p>
            <span class="pane__age" :title="when(problem.last)">{{ ago(problem.last) }}</span>
            <button type="button" class="rack-panel-action act--quiet" @click="emit('close')">CLOSE</button>
        </header>
        <h3 class="pane__title" tabindex="-1"><CodeText :text="title" /></h3>
        <p v-if="problem.headless" class="pane__note pane__note--bad" role="status">
            The main report of this problem was not read, so nothing can be decided about it here yet.
        </p>
        <p v-if="problem.standing === 'came_back'" class="pane__note pane__note--warn">
            It was reported again after it was resolved.
            <template v-if="problem.state === 'resolved'">It still counts as resolved: REOPEN it, then decide.</template>
        </p>
        <p v-if="reading.status === 'failed'" class="pane__note pane__note--bad" role="status">
            Could not read it again: {{ reading.error }}. Trying again.
        </p>

        <section class="pane__report" aria-label="The report being read">
            <template v-if="wrong">
                <h4 class="pane__sub pane__sub--wrong">
                    <PathIcon :path="mdiBug" />{{ is_main ? 'What is wrong' : 'What this report says' }}
                </h4>
                <p class="pane__text"><CodeText :text="wrong" /></p>
            </template>
            <template v-if="report.impact !== null">
                <h4 class="pane__sub">Why it matters</h4>
                <p class="pane__text"><CodeText :text="report.impact" /></p>
            </template>
            <template v-if="report.evidence.length">
                <h4 class="pane__sub">{{ report.evidence.length === 1 ? 'Example' : 'Examples' }}</h4>
                <p v-for="(item, i) in report.evidence" :key="i" class="pane__text pane__evidence">
                    <CodeText :text="item.text" />
                    <SafeLink v-if="item.link" :text="item.link" />
                </p>
            </template>
        </section>
        <p v-if="problem.fix" class="pane__fact">
            Its fix: <SafeLink :text="problem.fix.ref" :label="pull_text(problem.fix.ref)" /> · {{ fix_by(problem.fix) }}
        </p>
        <p v-if="seen_in_pulls(problem).length" class="pane__fact">
            Found in
            <template v-for="(pull, i) in seen_in_pulls(problem)" :key="pull"
                >{{ i ? ', ' : '' }}<SafeLink :text="pull" :label="pull_text(pull)"
            /></template>
        </p>

        <form class="pane__decide" @submit.prevent>
            <p v-if="moved" class="pane__note pane__note--warn" role="status">
                This problem changed since you read it: {{ moved }}. It is now {{ STANDING_WORDS[problem.standing] }} with
                {{ counted(problem.reports, 'report') }}.
                <button type="button" class="rack-panel-action" data-act="accept" :disabled="sending" @click="accept">I READ IT</button>
            </p>
            <FixState
                v-if="fixes && progress"
                full
                :words="PROBLEM_WORDS"
                :fix="progress"
                :line="one_line(title)"
                :acting="fixes.acting"
                :live="live"
                :session_label="session_label"
                :landed="landed"
                @fix="emit('fix')"
                @stop="(job) => emit('stop', job)"
                @start_now="(job) => emit('start_now', job)"
                @finish="(job, on) => emit('finish', job, on)"
                @show_session="(session, label) => emit('show_session', session, label)"
            >
                <PaneActs :key="problem.id" v-bind="acts" @decide="decide" @show_review="emit('show_review', $event)" />
            </FixState>
            <div v-else class="pane__acts">
                <PaneActs :key="problem.id" v-bind="acts" @decide="decide" @show_review="emit('show_review', $event)" />
            </div>
            <label v-if="presses_for(problem).length" class="pane__field">
                Why? You can leave it empty.
                <textarea
                    ref="reason_box"
                    v-model="reason"
                    class="rack-panel-input"
                    rows="1"
                    title="It goes on every report that the press decides about"
                    :readonly="sending"
                    :aria-invalid="error !== ''"
                ></textarea>
            </label>
            <p v-if="error" class="pane__note pane__note--bad" role="alert">{{ error }}</p>
        </form>
        <p v-if="said" class="pane__note pane__said" :class="{ 'pane__note--warn': !sending && outcome?.status !== 'done' }" role="status">
            {{ said }}
        </p>
        <slot></slot>

        <div class="pane__folds">
            <details v-if="report.next_check !== null" class="pane__fold" data-fold="next">
                <summary>What to check next</summary>
                <p class="pane__text"><CodeText :text="report.next_check" /></p>
            </details>
            <details class="pane__fold" data-fold="where">
                <summary>
                    Where <span class="pane__many">{{ problem.places.length }}</span>
                </summary>
                <dl class="pane__facts">
                    <dt>Seen in</dt>
                    <dd class="pane__places">
                        <template v-for="place in problem.places" :key="place.lineage">
                            <button
                                v-if="row_of(place.lineage)"
                                type="button"
                                class="pane__link"
                                title="Show this session on the rack"
                                @click="emit('show_session', row_of(place.lineage)!.session, session_label(place.lineage, place.label))"
                            >
                                {{ session_label(place.lineage, place.label) }}
                            </button>
                            <span v-else>{{ session_label(place.lineage, place.label) }}{{ live ? ' (closed)' : '' }}</span>
                        </template>
                    </dd>
                    <dt>Reported by</dt>
                    <dd :title="when(report.created_at)">
                        {{ report.author.kind === 'agent' ? 'agent' : actor_text(report.author, session_label) }} ·
                        {{ ago(report.created_at) }} · in {{ session_label(report.source.lineage, report.source.label) }},
                        {{ progress_text(reading.progress)
                        }}<template v-if="report.run"> · run {{ report.run.id }}{{ report.run.step ? ` ${report.run.step}` : '' }}</template
                        ><template v-if="report.revision"> · at {{ report.revision }}</template>
                    </dd>
                    <dt>Reported</dt>
                    <dd>first {{ when(problem.first) }} · last {{ when(problem.last) }}</dd>
                    <template v-if="problem.settled !== null">
                        <dt>Settled</dt>
                        <dd>{{ when(problem.settled) }}{{ settled_by }}</dd>
                    </template>
                    <template v-if="report.note">
                        <dt>From the note</dt>
                        <dd>{{ report.note.key }} r{{ report.note.rev }}</dd>
                    </template>
                </dl>
            </details>
            <details v-if="problem.findings.length > 1" class="pane__fold" data-fold="reports">
                <summary>
                    Reports <span class="pane__many">{{ problem.findings.length }}</span>
                </summary>
                <ul class="pane__list pane__reports" aria-label="Reports">
                    <li v-for="finding in problem.findings" :key="finding.id" class="pane__report-row">
                        <button
                            type="button"
                            class="pane__open"
                            :data-report="finding.id"
                            :aria-current="finding.id === report.id"
                            @click="read(finding)"
                        >
                            <span class="pane__line">{{ finding.description }}</span>
                            <span class="pane__meta">
                                {{ STATE_WORDS[finding.state] }} · {{ session_label(finding.source.lineage, finding.source.label) }} ·
                                {{ ago(finding.created_at) }}{{ finding.repeats ? ` · seen ×${finding.repeats + 1}` : '' }}
                            </span>
                        </button>
                        <button
                            v-if="finding.id !== problem.id"
                            type="button"
                            class="rack-panel-action"
                            data-act="ungroup"
                            title="Take this report out of the problem"
                            :disabled="sending"
                            @click="emit('act', { do: 'send', action: ungroup_action(finding) })"
                        >
                            UNGROUP
                        </button>
                    </li>
                </ul>
            </details>
            <details v-if="alike.length" class="pane__fold" data-fold="alike">
                <summary>
                    Looks alike <span class="pane__many">{{ alike.length }}</span>
                </summary>
                <ul class="pane__list" aria-label="Looks alike">
                    <li v-for="match in alike" :key="match.problem.id" class="pane__alike">
                        <span class="pane__line">{{ match.problem.findings[0].description }}</span>
                        <span class="pane__meta">
                            {{ match.strength === 'strong' ? 'likely the same bug' : 'maybe the same bug' }} ·
                            {{ STANDING_WORDS[match.problem.standing] }} · {{ counted(match.problem.reports, 'report') }}
                        </span>
                        <button
                            type="button"
                            class="rack-panel-action"
                            title="It joins nothing: GROUP does"
                            @click="emit('select_both', match.problem.id)"
                        >
                            SELECT BOTH
                        </button>
                    </li>
                </ul>
            </details>
            <details class="pane__fold" data-fold="history">
                <summary>
                    History <span class="pane__many">{{ reading.history.length }}{{ reading.more ? '+' : '' }}</span>
                </summary>
                <section aria-label="History">
                    <p v-if="problem.findings.length > 1" class="pane__note">Of the report being read.</p>
                    <p v-if="!reading.history.length" class="pane__note">
                        {{ reading.status === 'loading' ? 'reading…' : 'not read yet' }}
                    </p>
                    <ol class="pane__list">
                        <li v-for="entry in reading.history" :key="entry.rev">
                            <span class="pane__meta" :title="when(entry.at)"
                                >{{ entry_text(entry) }} · {{ actor_text(entry.actor, session_label) }} · {{ ago(entry.at) }}</span
                            >
                            <p v-if="entry.kind === 'decided'" class="pane__text">{{ entry.reason }}</p>
                            <p v-else-if="entry.kind === 'linked' || entry.kind === 'claimed'" class="pane__text">
                                <SafeLink :text="entry.kind === 'claimed' ? entry.ref : link_text(entry.link)" />
                            </p>
                            <template v-else-if="entry.kind === 'repeated'">
                                <p class="pane__text">{{ entry.description }}</p>
                                <p v-for="(item, i) in entry.evidence" :key="i" class="pane__text pane__evidence">
                                    {{ item.text }}
                                    <SafeLink v-if="item.link" :text="item.link" />
                                </p>
                            </template>
                        </li>
                    </ol>
                    <button
                        v-if="reading.more"
                        type="button"
                        class="rack-panel-action"
                        :disabled="reading.more_loading"
                        @click="emit('act', { do: 'more_history' })"
                    >
                        {{ reading.more_loading ? 'READING…' : 'OLDER HISTORY' }}
                    </button>
                </section>
            </details>
            <details v-if="!problem.headless" class="pane__fold pane__fix" data-fold="link">
                <summary>Link a fix</summary>
                <form class="pane__field" @submit.prevent="link_fix">
                    <label>
                        An https:// link or a full commit. It resolves nothing.
                        <input
                            v-model="fix_ref"
                            class="rack-panel-input"
                            autocomplete="off"
                            spellcheck="false"
                            :aria-invalid="fix_error !== ''"
                        />
                    </label>
                    <p v-if="fix_error" class="pane__note pane__note--bad" role="alert">{{ fix_error }}</p>
                    <button type="submit" class="rack-panel-action pane__press" data-act="link" :disabled="sending">LINK FIX</button>
                </form>
            </details>
        </div>
    </article>
</template>

<style scoped>
.pane {
    padding: 12px 16px 16px;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 28%, transparent);
    border-radius: 6px;
    background: var(--rack-surface);
    line-height: 1.5;
}
@media (min-width: 1000px) {
    .pane {
        position: sticky;
        top: 8px;
        max-height: calc(100vh - 16px);
        box-sizing: border-box;
        overflow: auto;
    }
}
.pane__head {
    display: flex;
    align-items: center;
    gap: 12px;
    color: var(--rack-muted);
    font-size: 13px;
}
.pane__state {
    flex: 1;
    min-width: 0;
    margin: 0;
}
.pane__word {
    color: var(--rack-text);
    font-weight: 600;
}
.pane__title {
    margin: 10px 0 0;
    font-size: 18px;
    font-weight: 650;
    line-height: 1.35;
    overflow-wrap: anywhere;
}
.pane__sub {
    display: flex;
    align-items: center;
    gap: 7px;
    margin: 14px 0 3px;
    color: var(--rack-muted);
    font-size: 13px;
    font-weight: 600;
}
.pane__sub--wrong {
    color: var(--fui-bad, #ff7b72);
}
.pane__text {
    margin: 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
.pane__report .pane__text {
    font-size: 15.5px;
}
.pane__report .pane__evidence {
    margin-top: 4px;
    padding: 8px 12px;
    border-radius: 4px;
    background: color-mix(in srgb, var(--rack-raised) 55%, transparent);
}
.pane__fact {
    margin: 12px 0 0;
    color: var(--rack-muted);
    font-size: 13.5px;
    overflow-wrap: anywhere;
}
.pane__fact + .pane__fact {
    margin-top: 2px;
}
.pane__note {
    margin: 6px 0;
    color: var(--rack-muted);
}
.pane__note--warn {
    color: var(--fui-warn);
}
.pane__note--bad {
    color: var(--fui-bad, #ff7b72);
}
.pane__decide {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin: 16px 0 12px;
}
.pane__field {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 4px;
    color: var(--rack-muted);
    font-size: 13px;
}
.pane__field .rack-panel-input {
    color: var(--rack-text);
    font-size: 14px;
}
.pane__decide .rack-panel-input {
    min-height: 34px;
    padding: 6px 8px;
}
.pane__acts {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
}
/* Every press on it is as large as the first. */
.problems .pane__decide :deep(.rack-panel-action) {
    min-height: 40px;
    padding: 0 16px;
    font-size: 13.5px;
}
.pane__press {
    align-self: flex-start;
}
.pane__folds {
    display: flex;
    flex-wrap: wrap;
    gap: 2px 6px;
    margin-top: 12px;
    padding-top: 8px;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 28%, transparent);
}
.pane__fold[open] {
    flex: 1 0 100%;
    min-width: 0;
    padding-bottom: 8px;
}
.pane__fold > summary {
    display: flex;
    align-items: center;
    gap: 7px;
    min-height: 34px;
    padding: 0 8px;
    border-radius: 4px;
    color: var(--rack-muted);
    font-size: 13.5px;
    list-style: none;
    cursor: pointer;
}
.pane__fold > summary::-webkit-details-marker {
    display: none;
}
.pane__fold > summary::before {
    content: '';
    flex: none;
    width: 6px;
    height: 6px;
    border: solid currentcolor;
    border-width: 1.5px 1.5px 0 0;
    transform: rotate(45deg);
}
.pane__fold[open] > summary::before {
    transform: rotate(135deg);
}
.pane__fold > summary:hover {
    background: var(--rack-raised);
    color: var(--rack-text);
}
.pane__fold > :not(summary) {
    margin: 4px 8px 0;
}
.pane__many {
    font-weight: 600;
    font-variant-numeric: tabular-nums;
}
.pane__facts {
    display: grid;
    grid-template-columns: 7.5em minmax(0, 1fr);
    gap: 4px 10px;
}
.pane__facts dt {
    color: var(--rack-muted);
    font-size: 13px;
}
.pane__facts dd {
    grid-column: 2;
    margin: 0;
    overflow-wrap: anywhere;
}
.pane__places {
    display: flex;
    flex-wrap: wrap;
    gap: 2px 12px;
}
.pane__list {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 0;
    list-style: none;
}
ol.pane__list {
    margin: 0;
}
.pane__report-row,
.pane__alike {
    display: flex;
    align-items: center;
    gap: 8px;
}
.pane__alike {
    flex-wrap: wrap;
}
.pane__alike .pane__line {
    flex: 1 1 100%;
}
.pane__open {
    flex: 1;
    min-width: 0;
    padding: 4px 8px;
    border: 0;
    border-left: 3px solid transparent;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.pane__open[aria-current='true'] {
    border-left-color: var(--fui-accent);
    background: var(--rack-raised);
}
.pane__line,
.pane__open .pane__meta {
    display: block;
}
.pane__line {
    font-size: 15px;
    font-weight: 500;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.pane__meta {
    color: var(--rack-muted);
    font-size: 13px;
    overflow-wrap: anywhere;
}
.pane__link {
    padding: 0;
    border: 0;
    background: none;
    color: var(--color-accent-green, #93ffd4);
    font: inherit;
    text-decoration: underline;
    cursor: pointer;
}
@media (max-width: 599.98px) {
    .problems .pane__decide :deep(.rack-panel-action) {
        min-height: 44px;
    }
    .pane__fold > summary,
    .pane__open {
        min-height: 44px;
    }
}
</style>
