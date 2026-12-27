<script setup lang="ts">
/**
 * One section, always open and at the width of the page. The section and its client are in `agent-rack/`, and can also be
 * drawn folded. The page draws this for the tab that is shown and for no other, with the tab as its key: one mount is one section, and leaving it ends every read.
 *
 * WHAT THE RACK HAS BESIDE A SECTION. A session's row is on the rack, so a press on one goes there (`rack-focus-ask.ts`). A
 * finding, and a memory key that a script touched, are other tabs of this page (`go`). A review is asked for on a session's
 * row, which opens this page on what of it can be reviewed (`review_in_hash`); from there on, everything is here.
 */
import { computed, defineAsyncComponent, ref } from 'vue';

import { create_feature_switch } from '../agent-rack/feature-switch.ts';
import { create_findings_owner } from '../agent-rack/findings-client.ts';
import { create_lessons_owner, type LessonsCommand } from '../agent-rack/lessons-client.ts';
import { focus_text, show_on_rack } from '../agent-rack/rack-focus-ask.ts';
import { create_review_owner, type ReviewsCommand } from '../agent-rack/review-client.ts';
import { create_script_runs_owner } from '../agent-rack/script-runs-client.ts';
import { create_memory_owner } from '../agent-rack/shared-memory-client.ts';
import { create_trial_arms_owner } from '../agent-rack/trial-arms-client.ts';
import { review_in_hash, type PageTab, type PageTabId } from './page-tabs.ts';
import { base_url, use_late, use_live_rows, use_section } from './use-section.ts';

// One chunk each: a tab reads the code of its own section.
const LessonsBar = defineAsyncComponent(() => import('../agent-rack/LessonsBar.vue'));
const ReviewPanel = defineAsyncComponent(() => import('../agent-rack/ReviewPanel.vue'));
const SharedMemoryBar = defineAsyncComponent(() => import('../agent-rack/SharedMemoryBar.vue'));
const TrialArmsBar = defineAsyncComponent(() => import('../agent-rack/TrialArmsBar.vue'));
const ScriptRunsBar = defineAsyncComponent(() => import('../agent-rack/ScriptRunsBar.vue'));

const props = defineProps<{
    tab: PageTab;
    /** What was asked to be seen here: in LESSONS, a lesson; in MEMORY, a key; in REVIEWS, the address that asked. */
    target: string | null;
    /** MEMORY has a tab, so a key can open in it. FINDINGS has the same switch. */
    has_memory: boolean;
}>();
const emit = defineEmits<{ go: [tab: PageTabId, target: string]; gone: [] }>();

const gone = (): void => emit('gone');
const only = <T,>(ids: readonly PageTabId[], start: () => T): T | null => (ids.includes(props.tab.id) ? start() : null);

const lessons = only(['lessons'], () => use_section(create_lessons_owner, gone));
const reviews = only(['reviews'], () => use_section(create_review_owner, gone));
const memory = only(['memory'], () => use_section(create_memory_owner, gone));
/** PROMOTE keeps a note as a finding. Folded, so it reads counts and no finding. */
const findings = only(['memory'], () => use_section(create_findings_owner, () => {}));
const script_runs = only(['script-runs'], () => use_section(create_script_runs_owner, gone));
const trial = only(['trial'], () =>
    use_section((io) => {
        const runner = create_feature_switch({ ...io, key: props.tab.needs.key, wanted: io.visible });
        const arms = create_trial_arms_owner({ ...io, runner_on: () => runner.state() === true, on_off: () => void runner.tick() });
        runner.start();
        return {
            ...arms,
            dispose: () => {
                runner.stop();
                arms.dispose();
            },
        };
    }, gone)
);

const rows = only(['reviews', 'script-runs'], use_live_rows);
const labels = computed(() => Object.fromEntries((rows?.value ?? []).map(({ session, label }) => [session, label])));
const sources = computed(() =>
    Object.fromEntries((rows?.value ?? []).flatMap(({ session, label, lineage }) => (lineage ? [[lineage, { session, label }]] : [])))
);

/** Something is drawn. Without the live rows every session would read as closed, so those two wait for them. */
const ready = computed(() => {
    const section = lessons ?? reviews ?? memory ?? trial ?? script_runs;
    return section?.view.value !== undefined && rows?.value !== null;
});
const late = use_late();

const said = ref('');
async function select(session: string): Promise<void> {
    const name = labels.value[session] ?? session;
    said.value = '';
    said.value = focus_text(await show_on_rack(session, { base_url }), name);
}

/** The section opens itself, once: then it opens on the lesson that was asked for. */
let lesson_ask = props.target;
function act_lessons(command: LessonsCommand): void {
    lessons?.act(JSON.stringify(command));
    if (command.do !== 'open' || lesson_ask === null) return;
    lessons?.act(JSON.stringify({ do: 'read', id: lesson_ask } satisfies LessonsCommand));
    lesson_ask = null;
}

const reveal = ref<{ key: string; at: number } | null>(null);
/** A key that was asked for may be any key, so MEMORY then opens on all of them. */
function act_memory(action: string): void {
    memory?.act(action);
    if (action !== 'open' || props.target === null) return;
    memory?.act('all');
    reveal.value = { key: props.target, at: Date.now() };
}
/** The section opens itself, once, with no session named: then it opens on what the address asked for. */
let review_ask = props.target === null ? null : review_in_hash(props.target);
function act_reviews(command: ReviewsCommand): void {
    const opening = command.do === 'open' && command.lineage === undefined;
    reviews?.act(JSON.stringify((opening && review_ask) || command));
    if (opening) review_ask = null;
}
const promote = (key: string, rev: number): void =>
    findings?.act(JSON.stringify({ do: 'send', action: { action: 'promote', scope: 'rack', key, rev } }));
</script>

<template>
    <div class="section-tab">
        <p v-if="said" class="section-tab__line" role="status">{{ said }}</p>
        <p v-if="!ready" class="section-tab__line" role="status">
            {{ late ? 'The bridge has not answered for this section. An older bridge does not have it.' : 'reading…' }}
        </p>
        <LessonsBar
            v-else-if="lessons?.view.value"
            :lessons="lessons.view.value"
            :has_findings="has_memory"
            always_open
            @act="act_lessons"
            @select="select"
            @show_finding="(id) => emit('go', 'findings', id)"
        />
        <ReviewPanel
            v-else-if="reviews?.view.value"
            :reviews="reviews.view.value"
            :sources="sources"
            :has_findings="has_memory"
            always_open
            @act="act_reviews"
            @select="select"
            @show_finding="(id) => emit('go', 'findings', id)"
        />
        <SharedMemoryBar
            v-else-if="memory?.view.value"
            :memory="memory.view.value"
            :findings="findings?.view.value"
            :reveal="reveal"
            always_open
            @act="act_memory"
            @promote="promote"
            @show_finding="(id) => emit('go', 'findings', id)"
        />
        <TrialArmsBar v-else-if="trial?.view.value" :trial="trial.view.value" always_open @act="trial.act" />
        <ScriptRunsBar
            v-else-if="script_runs?.view.value"
            :runs="script_runs.view.value"
            :labels="labels"
            :memory_drawn="has_memory"
            always_open
            @act="script_runs.act"
            @select="select"
            @open_key="(key) => emit('go', 'memory', key)"
        />
    </div>
</template>

<style scoped>
/* The sections are drawn for a narrow column, in pixels. Here there is room, so the same type is a reading size. */
.section-tab {
    margin-top: 12px;
    zoom: 1.12;
}
.section-tab__line {
    margin: 8px 2px;
    color: var(--rack-muted);
}
/* The page scrolls, so nothing sticks. The class twice: it outranks the rack's rule for the same head. */
.section-tab :deep(.section-head--page.section-head--page) {
    position: static;
    display: flex;
    align-items: center;
    margin: 0 0 4px;
    padding: 0 6px;
    background: none;
    font-size: 13px;
}
@media (prefers-color-scheme: light) {
    .section-tab :deep(.rack-panel-input) {
        border-color: color-mix(in srgb, var(--rack-muted) 60%, transparent);
        background: var(--rack-surface);
    }
    /* The rack's state and group hues are inline and made for graphite. */
    .section-tab :deep(.script-runs) {
        --run-busy: var(--fui-slate) !important;
    }
    .section-tab :deep(.run__mark),
    .section-tab :deep(.script-runs__running),
    .section-tab :deep(.trace__legend),
    .section-tab :deep(.call__glyph) {
        filter: brightness(0.55) saturate(1.6);
    }
}
</style>
