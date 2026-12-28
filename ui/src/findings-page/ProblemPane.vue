<script setup lang="ts">
/**
 * The open problem, beside the list (`ProblemsTab.vue`): what it is, the operator's decision about all of it, the report
 * being read with its evidence and history, and every other report. What a press sends: owned by `problems-view.ts`.
 *
 * ONE PRESS DECIDES ABOUT ALL OF IT, at the revs that the operator read. Those are the ones on screen while the reason is
 * empty, and the ones from when they began to write after that. When any report moved, joined or left since, nothing can be
 * pressed until they say that they read what stands now. What they wrote stays, also after a refusal and after no answer.
 *
 * What is pressed about its fix is the list's, in the slot (`FixState.vue`).
 *
 * EVERY VALUE IS TEXT: interpolated, never bound as HTML. Only `SafeLink.vue` makes an address.
 */
import { computed, nextTick, ref, watch } from 'vue';

import type { FindingDecision, FindingFix, FindingRecord } from '@tldrack/schemas/findings.ts';

import { closed_ago } from '../agent-rack/ago.ts';
import type { FindingsCommand, FindingsDetail, FindingsOutcome } from '../agent-rack/findings-client.ts';
import { STATE_WORDS, type SessionLabel, actor_text, entry_text, link_text, make_fix, progress_text } from '../agent-rack/findings-view.ts';
import {
    STANDING_WORDS,
    change_since,
    counted,
    decide_problem,
    fix_text,
    offered_reason,
    outcome_line,
    presses_for,
    revs_of,
    ungroup_action,
    type Problem,
    type ProblemDraft,
} from './problems-view.ts';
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
    /** Where its fix stands, in place of where it stands. Absent with a bridge that has no fix jobs. */
    word?: string;
}>();
const draft = defineModel<ProblemDraft | undefined>('draft');
const emit = defineEmits<{
    act: [command: FindingsCommand];
    close: [];
    select_both: [id: string];
    show_session: [session: string, label: string];
}>();

const head = computed(() => props.problem.findings[0]);
const report = computed(() => props.problem.findings.find(({ id }) => id === props.reading.id) ?? head.value);

const ago = (at: number): string => closed_ago(at, Date.now());
const when = (at: number): string => new Date(at * 1000).toLocaleString();
const row_of = (lineage: string): LiveRow | undefined => props.live?.find((row) => row.lineage === lineage);
const fix_by = ({ by, at }: FindingFix): string => `${by === 'agent' ? 'claimed by an agent' : 'linked by you'} · ${ago(at)}`;

// ── deciding ─────────────────────────────────────────────────────────────────

const presses = computed(() => presses_for(props.problem));
const offered = computed(() => offered_reason(props.problem));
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
function decide(decision: FindingDecision): void {
    if (locked.value) return;
    const made = decide_problem(props.problem, decision, reason.value);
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
            <h3 class="pane__title" tabindex="-1">
                {{ word ?? STANDING_WORDS[problem.standing] }} · {{ counted(problem.reports, 'report') }}
            </h3>
            <button type="button" class="rack-panel-action" @click="emit('close')">CLOSE</button>
        </header>
        <p class="pane__what">{{ head.description }}</p>
        <p v-if="problem.headless" class="pane__note pane__note--bad" role="status">
            The main report of this problem was not read, so nothing can be decided about it here yet.
        </p>
        <p v-if="problem.standing === 'came_back'" class="pane__note pane__note--warn">
            It was reported again after it was resolved.
            <template v-if="problem.state === 'resolved'">It still counts as resolved: REOPEN it, then decide.</template>
        </p>
        <dl class="pane__facts">
            <dt>FIX</dt>
            <dd v-if="problem.fix">
                <SafeLink :text="problem.fix.ref" :label="fix_text(problem.fix.ref)" />
                · {{ fix_by(problem.fix) }}
            </dd>
            <dd v-else>none recorded</dd>
            <dt>SEEN IN</dt>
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
            <dt>REPORTED</dt>
            <dd>first {{ when(problem.first) }} · last {{ when(problem.last) }}</dd>
            <template v-if="problem.settled !== null">
                <dt>SETTLED</dt>
                <dd>{{ when(problem.settled) }}</dd>
            </template>
        </dl>
        <slot></slot>

        <form v-if="presses.length" class="pane__decide" @submit.prevent>
            <p v-if="moved" class="pane__note pane__note--warn" role="status">
                This problem changed since you read it: {{ moved }}. It is now {{ STANDING_WORDS[problem.standing] }} with
                {{ counted(problem.reports, 'report') }}.
                <button type="button" class="rack-panel-action" data-act="accept" :disabled="sending" @click="accept">I READ IT</button>
            </p>
            <label class="pane__field">
                Why? This goes on every report that it decides about.
                <textarea
                    ref="reason_box"
                    v-model="reason"
                    class="rack-panel-input"
                    rows="2"
                    :readonly="sending"
                    :placeholder="offered ? `RESOLVE alone says: ${offered}` : ''"
                    :aria-invalid="error !== ''"
                ></textarea>
            </label>
            <p v-if="error" class="pane__note pane__note--bad" role="alert">{{ error }}</p>
            <div class="pane__acts">
                <button
                    v-for="press in presses"
                    :key="press.decision"
                    type="button"
                    class="rack-panel-action pane__press"
                    :class="{ 'pane__press--offered': press.decision === 'resolve' && offered }"
                    :data-act="press.decision"
                    :disabled="locked"
                    @click="decide(press.decision)"
                >
                    {{ press.decision
                    }}{{ problem.findings.length > 1 ? ` ${press.enters === problem.findings.length ? 'all' : press.enters}` : ''
                    }}{{ press.decision === 'resolve' && offered && !reason.trim() ? ` · by ${fix_text(problem.fix!.ref)}` : '' }}
                </button>
            </div>
        </form>
        <p v-if="said" class="pane__note pane__said" :class="{ 'pane__note--warn': !sending && outcome?.status !== 'done' }" role="status">
            {{ said }}
        </p>
        <details v-if="!problem.headless" class="pane__fix">
            <summary>LINK A FIX</summary>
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

        <section v-if="alike.length" class="pane__section" aria-label="Looks alike">
            <h4 class="pane__sub">LOOKS ALIKE</h4>
            <ul class="pane__list">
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
        </section>

        <section class="pane__section" aria-label="The report being read">
            <h4 class="pane__sub">{{ report.id === head.id ? 'MAIN REPORT' : 'THIS REPORT' }}</h4>
            <p v-if="reading.status === 'failed'" class="pane__note pane__note--bad" role="status">
                Could not read it again: {{ reading.error }}. Trying again.
            </p>
            <p v-if="report.id !== head.id" class="pane__text">{{ report.description }}</p>
            <dl class="pane__facts">
                <dt>EVIDENCE</dt>
                <dd v-if="!report.evidence.length">none recorded</dd>
                <dd v-for="(item, i) in report.evidence" :key="i" class="pane__text pane__evidence">
                    {{ item.text }}
                    <SafeLink v-if="item.link" :text="item.link" />
                </dd>
                <template v-if="report.impact !== null">
                    <dt>IMPACT</dt>
                    <dd class="pane__text">{{ report.impact }}</dd>
                </template>
                <template v-if="report.next_check !== null">
                    <dt>NEXT CHECK</dt>
                    <dd class="pane__text">{{ report.next_check }}</dd>
                </template>
                <dt>REPORTED BY</dt>
                <dd :title="when(report.created_at)">
                    {{ report.author.kind === 'agent' ? 'agent' : actor_text(report.author, session_label) }} ·
                    {{ ago(report.created_at) }} · in {{ session_label(report.source.lineage, report.source.label) }},
                    {{ progress_text(reading.progress)
                    }}<template v-if="report.run"> · run {{ report.run.id }}{{ report.run.step ? ` ${report.run.step}` : '' }}</template
                    ><template v-if="report.revision"> · at {{ report.revision }}</template>
                </dd>
                <template v-if="report.note">
                    <dt>FROM THE NOTE</dt>
                    <dd>{{ report.note.key }} r{{ report.note.rev }}</dd>
                </template>
            </dl>
        </section>

        <section v-if="problem.findings.length > 1" class="pane__section" aria-label="Reports">
            <h4 class="pane__sub">REPORTS · {{ problem.findings.length }}</h4>
            <ul class="pane__list pane__reports">
                <li v-for="finding in problem.findings" :key="finding.id" class="pane__report">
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
        </section>

        <section class="pane__section" aria-label="History">
            <h4 class="pane__sub">HISTORY{{ problem.findings.length > 1 ? ' OF THE REPORT BEING READ' : '' }}</h4>
            <p v-if="!reading.history.length" class="pane__note">{{ reading.status === 'loading' ? 'reading…' : 'not read yet' }}</p>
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
    </article>
</template>

<style scoped>
.pane {
    padding: 12px 16px 16px;
    background: var(--rack-surface);
    line-height: 1.45;
}
@media (min-width: 1000px) {
    .pane {
        position: sticky;
        top: 8px;
        max-height: calc(100vh - 16px);
        overflow: auto;
    }
}
.pane__head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
}
.pane__title,
.pane__sub {
    margin: 0;
}
.pane__title {
    font-size: 1.05em;
}
.pane__sub {
    margin-bottom: 6px;
    font-size: 0.82em;
    letter-spacing: 0.06em;
}
.pane__what {
    margin: 8px 0;
    font-size: 20px;
    font-weight: 600;
    line-height: 1.4;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
.pane__text {
    margin: 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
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
.pane__facts {
    display: grid;
    grid-template-columns: 8.5em minmax(0, 1fr);
    gap: 4px 10px;
    margin: 8px 0;
}
.pane__facts dt {
    color: var(--rack-muted);
    font-size: 0.82em;
    line-height: 1.75;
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
.pane__decide,
.pane__field {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 6px;
}
.pane__decide {
    margin: 10px 0;
    padding: 10px;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 40%, transparent);
    border-radius: 4px;
}
.pane__acts {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
}
.pane__press {
    align-self: flex-start;
    text-transform: uppercase;
    color: var(--rack-text);
}
.pane__press--offered {
    border-color: var(--color-accent-green, #93ffd4);
    color: var(--color-accent-green, #93ffd4);
}
.pane__fix summary {
    color: var(--rack-muted);
    font-size: 0.82em;
    cursor: pointer;
}
.pane__section {
    margin-top: 16px;
    padding-top: 10px;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 25%, transparent);
}
.pane__list {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin: 0;
    padding: 0;
    list-style: none;
}
.pane__report,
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
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.pane__meta {
    color: var(--rack-muted);
    font-size: 0.85em;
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
</style>
