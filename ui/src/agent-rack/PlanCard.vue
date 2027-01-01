<script setup lang="ts">
import './rack-preview-dialog.css';
/**
 * The PLAN card: the plan the opened row follows, drawn without being asked for.
 *
 * A tldrack plan (`kind: 'plan'`): the count and a bar with one segment per step, the chart (phases
 * down, waves across, one chip per step in its model's hue), and NOW, the steps being worked with
 * who holds each, its PR and its CI. The title opens the plan's own page; a chip opens it at that step.
 *
 * While the plan's body is on its way (`kind: 'unread'`) the card is its head: the title, the count, the page and the mark. The
 * chart comes in below it. Which plans are here before their card is: owned by `plan-poller.ts` — see the note there.
 *
 * A LEAD whose document is not a tldrack plan (`kind: 'run'`) still gets a card: its run's steps,
 * and the one command that draws the chart.
 *
 * MARK COMPLETE and REOPEN, on the card and on the opened plan, are the operator's word on the whole
 * plan: they tick no step. The plan's own page cannot carry the button, because it is confined; the
 * host sends the press. What the mark is: owned by `bridge/tldrack/plans.py` — see the note there.
 *
 * It owns no transport and no arithmetic: `plan-client.ts` builds `card` from what the bridge said.
 * The page is framed with no `allow-same-origin`, and the bridge serves it confined besides
 * (`bridge/tldrack/plans.py` `PAGE_POLICY`), so a plan's own markup can reach neither this page nor
 * the bridge. Placement (the canvas pane, and nowhere else) is the rack's: owned by
 * `AgentRackComponent.vue`, the `<Teleport>` — see the note there.
 */
import './rack-card.css';
import { RACK_SWITCHES } from './use-feature-switch.ts';
import { use_settled } from './use-settled.ts';
import { MAP_BLOCKED, open_project_map } from './map-open.ts';
import { computed, defineAsyncComponent, inject, nextTick, ref, watch } from 'vue';
import {
    plan_page_url,
    pr_label,
    step_tooltip,
    STATUS_MARKS,
    type CardRunStep,
    type CardStep,
    type PlanCard,
    type PlanCompleteRequest,
} from './plan-client.ts';

const props = defineProps<{
    card: PlanCard;
    origin: string;
    /** Reviews are on. Off, no report can be read, so what a run already did is said with no link to it. Vue takes a name
     *  that starts with `on_` for a listener. */
    reviews_on?: boolean;
    /** Nothing can service a press. */
    frozen?: boolean;
    /** Where a page keeps the steps closed until they are asked for (PLANS): which it is, and the card draws the button. Absent
     *  draws none. */
    steps?: 'open' | 'closed';
}>();
const emit = defineEmits<{ complete: [request: PlanCompleteRequest]; steps: [] }>();

const project_map_on = inject(RACK_SWITCHES, null)?.project_map_on;
const map_run = computed(() => props.card.run?.id ?? props.card.reviewed?.id);
const map_blocked = ref(false);
const dialog = ref<HTMLDialogElement | null>(null);
/** The step the page is open at; `''` is the top of the page, null is closed. */
const open_at = ref<string | null>(null);

/** The card of a tldrack plan, its body here or not. */
const plan = computed(() => (props.card.kind === 'run' ? null : props.card));
const page_url = computed(() => (plan.value?.plan.has_page ? plan_page_url(props.origin, plan.value.plan) : null));
const frame_url = computed(() =>
    plan.value?.plan.has_page && open_at.value !== null ? plan_page_url(props.origin, plan.value.plan, open_at.value || undefined) : null
);
/** Its own chunk: owned by `review-basics.ts` — see the note there. */
const PlanReviews = defineAsyncComponent(() => import('./PlanReviews.vue'));
/** With reviews off, only a run some were chosen for has anything to say about them. */
const reviewed = computed(() => {
    const { reviewed: run } = props.card;
    return run?.reviews || run?.reviews_unbound || props.reviews_on ? run : null;
});
const percent = computed(() => {
    const [done, total] = props.card.kind === 'run' ? [props.card.run.closed, props.card.run.total] : [props.card.done, props.card.owed];
    return total > 0 ? Math.round((done / total) * 100) : 0;
});

async function open_page(step = ''): Promise<void> {
    if (!plan.value?.plan.has_page) return;
    open_at.value = step;
    await nextTick();
    dialog.value?.showModal();
}
function close(): void {
    dialog.value?.close();
    open_at.value = null;
}
watch(() => plan.value?.plan.key ?? null, close);

const mark = computed(() => {
    const completed = plan.value?.offers_completed ?? null;
    if (completed === null) return null;
    return completed
        ? { completed, label: 'MARK COMPLETE', title: 'Mark the whole plan complete. No step is ticked and the file is not touched' }
        : { completed, label: 'REOPEN', title: 'Clear the complete mark. The steps stand as they are' };
});
/** The row can follow another plan while the finger comes down. */
const settled = use_settled(() => `${plan.value?.plan.key} ${mark.value?.completed}`, { appears: false });
function press_mark(): void {
    if (settled.value && plan.value && mark.value) emit('complete', { key: plan.value.plan.key, completed: mark.value.completed });
}
/** The mark in words: when, and how much of the plan it left undone. */
const marked_words = computed(() => {
    if (!plan.value || plan.value.completed_at === null) return '';
    const left = plan.value.owed - plan.value.done;
    const day = new Date(plan.value.completed_at * 1000).toLocaleDateString(undefined, { dateStyle: 'medium' });
    return `marked complete ${day}${left > 0 ? ` · ${left} ${left === 1 ? 'step' : 'steps'} not done` : ''}`;
});

function hue(step: CardStep): Record<string, string> {
    return { '--plan-hue': `var(--plan-m${step.hue})` };
}
/** A run step's state in the card's words: what the operator would call it. */
function run_words(step: CardRunStep): string {
    const words = [step.parked ? 'parked' : step.state, step.worker_session ?? ''].filter(Boolean);
    return words.join(' · ');
}
function now_words(step: CardStep): string {
    if (step.run) return run_words(step.run);
    return [step.status === 'ready' && step.gate ? 'ready · with you' : step.status, step.note].filter(Boolean).join(' · ');
}
</script>

<template>
    <section class="plan rack-card" :aria-label="card.kind === 'run' ? `Run ${card.run.id}` : `Plan: ${card.title}`" @click.stop>
        <header class="plan__head">
            <template v-if="card.kind !== 'run'">
                <button
                    type="button"
                    class="plan__title"
                    :disabled="!card.plan.has_page"
                    :title="card.plan.has_page ? `Open the plan: ${card.plan.path}` : `${card.plan.path} — no page yet: tldrack plan sync`"
                    @click.stop="open_page()"
                >
                    <span class="plan__tag fui-techtext">PLAN</span> {{ card.title }}
                </button>
                <span class="plan__count" :title="`${card.done} of ${card.owed} steps done`">{{ card.done }} / {{ card.owed }}</span>
                <a
                    v-if="page_url"
                    class="plan__out"
                    :href="page_url"
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label="Open the plan in a new tab"
                    title="Open in a new tab"
                    >↗</a
                >
                <button
                    v-if="mark"
                    type="button"
                    class="plan__mark-btn"
                    :disabled="frozen"
                    :aria-disabled="!settled"
                    :title="mark.title"
                    @click.stop="press_mark"
                >
                    {{ mark.label }}
                </button>
            </template>
            <template v-else>
                <span class="plan__title plan__title--plain" :title="card.run.title || card.run.id">
                    <span class="plan__tag fui-techtext">RUN</span> {{ card.run.title || card.run.id }}
                </span>
                <span class="plan__count" :title="`${card.run.closed} of ${card.run.total} steps closed`"
                    >{{ card.run.closed }} / {{ card.run.total }}</span
                >
            </template>
        </header>

        <div class="plan__progress">
            <!-- One segment per step: where the plan stands, at a glance. -->
            <div
                v-if="card.kind === 'plan'"
                class="plan__bar"
                role="progressbar"
                aria-valuemin="0"
                :aria-valuemax="card.owed"
                :aria-valuenow="card.done"
                :aria-label="`${card.done} of ${card.owed} steps done`"
            >
                <span
                    v-for="step in card.steps"
                    :key="step.id"
                    :class="['plan__seg', `plan__seg--${step.status}`]"
                    :title="step_tooltip(step)"
                />
            </div>
            <div
                v-else
                class="fui-meter"
                role="progressbar"
                aria-valuemin="0"
                :aria-valuemax="card.kind === 'run' ? card.run.total : card.owed"
                :aria-valuenow="card.kind === 'run' ? card.run.closed : card.done"
                :aria-label="
                    card.kind === 'run' ? `${card.run.closed} of ${card.run.total} steps closed` : `${card.done} of ${card.owed} steps done`
                "
            >
                <span class="fui-meter__fill" :style="{ width: `${percent}%` }" />
            </div>
            <button
                v-if="steps"
                type="button"
                class="plan__steps-btn"
                :aria-expanded="steps === 'open'"
                title="The plan’s phases and steps, and who is on each"
                @click.stop="emit('steps')"
            >
                STEPS <span aria-hidden="true">{{ steps === 'open' ? '▴' : '▾' }}</span>
            </button>
        </div>

        <template v-if="card.kind === 'plan'">
            <!-- The chart: a phase per row, its steps grouped by wave. -->
            <div class="plan__chart" :aria-label="`${card.phases.length} phases across ${card.waves} waves`">
                <div v-for="phase in card.phases" :key="phase.id" class="plan__phase">
                    <span class="plan__phase-id" :title="`Phase ${phase.id} · ${phase.title}`">{{ phase.id }}</span>
                    <span class="plan__waves">
                        <!-- Only the waves this phase has a step in: a rule per empty wave would fence a
                             sparse row in. Each chip's tooltip still says its wave. -->
                        <template v-for="(wave, index) in phase.waves" :key="index">
                            <span v-if="wave.length > 0" class="plan__wave" :title="`Wave ${index + 1}`">
                                <button
                                    v-for="step in wave"
                                    :key="step.id"
                                    type="button"
                                    :class="['plan__chip', `plan__chip--${step.status}`, { 'plan__chip--own': step.run?.own }]"
                                    :style="hue(step)"
                                    :title="step_tooltip(step)"
                                    :aria-label="step_tooltip(step)"
                                    @click.stop="open_page(step.id)"
                                >
                                    <span class="plan__mark">{{ STATUS_MARKS[step.status] }}</span>{{ step.id }}
                                </button>
                            </span>
                        </template>
                    </span>
                </div>
            </div>

            <!-- NOW: what is being worked and by whom, then what could start. -->
            <ul v-if="card.now.length > 0" class="plan__now">
                <li v-for="step in card.now" :key="step.id" :class="['plan__row', { 'plan__row--own': step.run?.own }]">
                    <span :class="['plan__mark', `plan__mark--${step.status}`]">{{ STATUS_MARKS[step.status] }}</span>
                    <span class="plan__row-id">{{ step.id }}</span>
                    <span class="plan__row-title" :title="step.title">{{ step.title }}</span>
                    <span class="plan__row-words" :title="now_words(step)">{{ now_words(step) }}</span>
                    <a
                        v-if="step.run?.pr_url"
                        class="plan__pr"
                        :href="step.run.pr_url"
                        target="_blank"
                        rel="noopener noreferrer"
                        :title="step.run.pr_url"
                        >{{ pr_label(step.run.pr_url) }}</a
                    >
                    <span
                        v-if="step.run?.pr_url && step.run.ci"
                        :class="['plan__ci', `plan__ci--${step.run.ci}`]"
                        :title="`CI ${step.run.ci}`"
                        >{{ step.run.ci }}</span
                    >
                </li>
                <li v-if="card.more > 0" class="plan__more">and {{ card.more }} more</li>
            </ul>
        </template>
        <p v-else-if="card.kind === 'unread' && steps !== 'closed'" class="plan__foot" role="status">
            {{ card.failed ? 'The steps did not load. Trying again.' : 'Loading the steps…' }}
        </p>

        <template v-if="card.kind !== 'run'">
            <p v-if="marked_words" class="plan__foot">✓ {{ marked_words }}</p>
            <p v-if="card.run" class="plan__foot" :title="card.run.title || card.run.id">
                this run · {{ card.run.id }} · {{ card.run.closed }} / {{ card.run.total }} steps closed
            </p>
        </template>
        <template v-else>
            <ul class="plan__now">
                <li v-for="step in card.steps" :key="step.step_id" :class="['plan__row', { 'plan__row--own': step.own }]">
                    <span class="plan__row-id">{{ step.step_id }}</span>
                    <span class="plan__row-title" :title="step.title">{{ step.title }}</span>
                    <span class="plan__row-words" :title="run_words(step)">{{ run_words(step) }}</span>
                    <a
                        v-if="step.pr_url"
                        class="plan__pr"
                        :href="step.pr_url"
                        target="_blank"
                        rel="noopener noreferrer"
                        :title="step.pr_url"
                        >{{ pr_label(step.pr_url) }}</a
                    >
                    <span v-if="step.pr_url && step.ci" :class="['plan__ci', `plan__ci--${step.ci}`]" :title="`CI ${step.ci}`">{{
                        step.ci
                    }}</span>
                </li>
            </ul>
            <p class="plan__foot plan__foot--hint" :title="card.run.plan_path ?? ''">
                Not a tldrack plan, so there is no chart. <code>tldrack plan import</code> converts its Markdown.
            </p>
        </template>

        <template v-if="project_map_on && map_run">
            <button
                type="button"
                class="plan__mark-btn plan__map"
                :disabled="frozen"
                title="Open this run in the project map"
                @click.stop="map_blocked = !open_project_map($event, map_run)"
            >
                PROJECT MAP ↗ · {{ map_run }}
            </button>
            <p v-if="map_blocked" class="plan__foot plan__foot--hint" role="alert">{{ MAP_BLOCKED }}</p>
        </template>

        <!-- What the run may have reviewed, and each review's own words and report. It only advises. -->
        <PlanReviews v-if="reviewed" :run="reviewed" :reviews_on="reviews_on" />

        <dialog ref="dialog" class="plan__dialog rack-preview-dialog fui-panel" aria-label="The plan" @close="open_at = null">
            <header>
                <strong>{{ plan?.title }}</strong>
                <button
                    v-if="mark"
                    type="button"
                    class="fui-btn"
                    :disabled="frozen"
                    :aria-disabled="!settled"
                    :title="mark.title"
                    @click="press_mark"
                >
                    {{ mark.label }}
                </button>
                <button type="button" class="fui-btn" @click="close">Close ✕</button>
            </header>
            <iframe v-if="frame_url" :src="frame_url" title="The plan" sandbox="allow-scripts" referrerpolicy="no-referrer" />
        </dialog>
    </section>
</template>

<style scoped>
/* Graphite chrome, like the DECISIONS card beside it. The hues here are the plan's own: one per model
   on a chip's edge, and the four step states. */
.plan {
    --plan-m0: #86b4ff;
    --plan-m1: #5cd3c6;
    --plan-m2: #b9a6ff;
    --plan-m3: #f0b65a;
    --plan-m4: #f29ac6;
    --plan-m5: #a5d86b;
    --plan-m6: #d9a984;
    --plan-m7: #b9b5ac;
    --plan-done: #62d59c;
    --plan-doing: #f0b65a;
    --plan-ready: #86b4ff;
    flex-direction: column;
    gap: 6px;
}
.plan__head {
    display: flex;
    align-items: baseline;
    gap: 8px;
    min-width: 0;
}
.plan__title {
    flex: 1 1 auto;
    min-width: 0;
    padding: 0;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    cursor: pointer;
}
.plan__title:hover:not(:disabled) {
    text-decoration: underline;
}
.plan__title:disabled,
.plan__title--plain {
    cursor: default;
}
.plan__tag {
    font-size: 0.68rem;
    letter-spacing: 0.12em;
    color: var(--rack-muted, #b5bdc6);
    margin-right: 4px;
}
.plan__count {
    flex: none;
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-variant-numeric: tabular-nums;
}
.plan__out {
    flex: none;
    color: var(--color-accent-green, #93ffd4);
    text-decoration: none;
    padding: 0 2px;
}
.plan__mark-btn,
.plan__steps-btn {
    flex: none;
    min-height: 22px;
    padding: 0 8px;
    color: inherit;
    background: none;
    border: 1px solid rgba(244, 247, 255, 0.22);
    border-radius: 3px;
    cursor: pointer;
    font:
        0.68rem ui-monospace,
        'SF Mono',
        Menlo,
        monospace;
    letter-spacing: 0.06em;
}
.plan__map {
    align-self: flex-start;
}
.plan__mark-btn:hover:not(:disabled),
.plan__steps-btn:hover {
    border-color: rgba(244, 247, 255, 0.5);
}
.plan__mark-btn:disabled {
    opacity: 0.55;
    cursor: default;
}

.plan__progress {
    display: flex;
    align-items: center;
    gap: 8px;
}
.plan__bar,
.plan__progress .fui-meter {
    flex: 1 1 auto;
    min-width: 0;
}
.plan__bar {
    display: flex;
    gap: 1px;
    height: 8px;
}
.plan__seg {
    flex: 1 1 0;
    min-width: 1px;
    border-radius: 1px;
    background: rgba(244, 247, 255, 0.1);
}
.plan__seg--done {
    background: var(--plan-done);
}
.plan__seg--doing {
    background: var(--plan-doing);
}
.plan__seg--ready {
    background: color-mix(in srgb, var(--plan-ready) 55%, transparent);
}
.plan__seg--dropped {
    background: transparent;
    outline: 1px dashed rgba(244, 247, 255, 0.2);
    outline-offset: -1px;
}

.plan__chart {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
}
.plan__phase {
    display: flex;
    align-items: flex-start;
    gap: 6px;
    min-width: 0;
}
.plan__phase-id {
    flex: none;
    min-width: 2.2em;
    padding-top: 2px;
    text-align: right;
    color: var(--rack-muted, #b5bdc6);
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-size: 0.72rem;
}
.plan__waves {
    display: flex;
    flex-wrap: wrap;
    gap: 3px 0;
    min-width: 0;
}
/* A wave's steps sit together; a rule marks where the next wave starts. */
.plan__wave {
    display: flex;
    flex-wrap: wrap;
    gap: 3px;
    min-height: 20px;
    padding: 0 5px;
    border-left: 1px solid rgba(244, 247, 255, 0.22);
}
.plan__wave:first-child {
    padding-left: 0;
    border-left: 0;
}
.plan__chip {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    min-height: 20px;
    padding: 0 5px 0 3px;
    border: 1px solid rgba(244, 247, 255, 0.14);
    border-left: 3px solid var(--plan-hue);
    border-radius: 3px;
    background: rgba(244, 247, 255, 0.04);
    color: var(--rack-muted, #b5bdc6);
    font:
        0.72rem ui-monospace,
        'SF Mono',
        Menlo,
        monospace;
    font-variant-numeric: tabular-nums;
    cursor: pointer;
}
.plan__chip:hover {
    border-color: rgba(244, 247, 255, 0.4);
    border-left-color: var(--plan-hue);
}
.plan__chip--done {
    background: color-mix(in srgb, var(--plan-done) 20%, transparent);
    color: var(--rack-text, #edf0f3);
}
.plan__chip--doing {
    background: color-mix(in srgb, var(--plan-doing) 26%, transparent);
    color: var(--rack-text, #edf0f3);
}
.plan__chip--ready {
    border-color: color-mix(in srgb, var(--plan-ready) 70%, transparent);
    border-left-color: var(--plan-hue);
    color: var(--rack-text, #edf0f3);
}
.plan__chip--dropped {
    border-style: dashed;
    text-decoration: line-through;
}
.plan__chip--own {
    outline: 1px solid var(--rack-text, #edf0f3);
    outline-offset: 1px;
}
.plan__mark {
    display: inline-block;
    width: 1em;
    text-align: center;
}
.plan__chip--done .plan__mark,
.plan__mark--done {
    color: var(--plan-done);
}
.plan__chip--doing .plan__mark,
.plan__mark--doing {
    color: var(--plan-doing);
}
.plan__chip--ready .plan__mark,
.plan__mark--ready {
    color: var(--plan-ready);
}

.plan__now {
    display: flex;
    flex-direction: column;
    gap: 2px;
    margin: 0;
    padding: 4px 0 0;
    list-style: none;
    border-top: 1px solid rgba(244, 247, 255, 0.08);
}
.plan__row {
    display: flex;
    align-items: baseline;
    gap: 6px;
    min-width: 0;
}
.plan__row--own {
    font-weight: 600;
}
.plan__row-id {
    flex: none;
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-size: 0.72rem;
    font-variant-numeric: tabular-nums;
}
.plan__row-title {
    flex: 0 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.plan__row-words {
    flex: 1 1 0;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    text-align: right;
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-size: 0.72rem;
    color: var(--rack-muted, #b5bdc6);
}
.plan__pr {
    flex: none;
    color: var(--color-accent-green, #93ffd4);
    text-decoration: none;
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-size: 0.72rem;
}
.plan__pr:hover {
    text-decoration: underline;
}
.plan__ci {
    flex: none;
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-size: 0.68rem;
    letter-spacing: 0.04em;
    color: var(--rack-muted, #b5bdc6);
}
.plan__ci--passing {
    color: var(--plan-done);
}
.plan__ci--failing {
    color: #f8c146;
}
.plan__more,
.plan__foot {
    margin: 0;
    color: var(--rack-muted, #b5bdc6);
    font-size: 0.72rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
/* The one line that tells the operator what to do: it wraps instead of ending in an ellipsis. */
.plan__foot--hint {
    white-space: normal;
    overflow: visible;
}
.plan__foot code {
    font: inherit;
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    color: var(--rack-text, #edf0f3);
}

.plan__dialog {
    --preview-width: 1280px;
}
.plan__dialog iframe {
    border-radius: 4px;
    background: #0e1013;
}
@media (pointer: coarse) {
    .plan__chip {
        min-height: 30px;
        padding: 0 8px 0 5px;
    }
    .plan__title,
    .plan__out,
    .plan__mark-btn,
    .plan__steps-btn {
        min-height: 44px;
    }
}
</style>
