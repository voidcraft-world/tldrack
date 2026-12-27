<script setup lang="ts">
/**
 * One of the rack's sections, always open and at the width of the page. The section and its client are the rack's own
 * (`agent-rack/rack-section-clients.ts`), so a press here means what it means there. The page draws this for the tab that is
 * shown and for no other, with the tab as its key: one mount is one section, and leaving it ends every read.
 *
 * WHAT THE RACK HAS BESIDE A SECTION. A session's row is on the rack, so a press on one goes there (`rack-focus-ask.ts`). A
 * finding, and a memory key that a script touched, are other tabs of this page (`go`). A review is asked for on a session's
 * row, so that stays in the rack; from the review on, everything is here.
 */
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref } from 'vue';

import { create_feature_switch } from '../agent-rack/feature-switch.ts';
import { focus_text, show_on_rack } from '../agent-rack/rack-focus-ask.ts';
import {
    create_findings_owner,
    create_lessons_owner,
    create_memory_owner,
    create_review_owner,
    create_script_runs_owner,
    create_trial_arms_owner,
} from '../agent-rack/rack-section-clients.ts';
import type { PageTab, PageTabId } from './page-tabs.ts';
import { base_url, use_live_rows, use_section } from './use-section.ts';

// One chunk each, as the rack loads them: a tab reads the code of its own section.
const LessonsBar = defineAsyncComponent(() => import('../agent-rack/LessonsBar.vue'));
const ReviewPanel = defineAsyncComponent(() => import('../agent-rack/ReviewPanel.vue'));
const SharedMemoryBar = defineAsyncComponent(() => import('../agent-rack/SharedMemoryBar.vue'));
const TrialArmsBar = defineAsyncComponent(() => import('../agent-rack/TrialArmsBar.vue'));
const ScriptRunsBar = defineAsyncComponent(() => import('../agent-rack/ScriptRunsBar.vue'));

/** How long the bridge has before the page says that it may never answer. */
const LATE_MS = 3_000;

const props = defineProps<{
    tab: PageTab;
    /** What another section asked to see here: in MEMORY, a key. */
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
// The rack reads this switch through SCRIPT RUNS, whose client reads the runs as well. This tab has no use for those.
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
const late = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;
onMounted(() => (timer = setTimeout(() => (late.value = true), LATE_MS)));
onBeforeUnmount(() => clearTimeout(timer));

const said = ref('');
async function select(session: string): Promise<void> {
    const name = labels.value[session] ?? session;
    said.value = '';
    said.value = focus_text(await show_on_rack(session, { base_url }), name);
}

const reveal = ref<{ key: string; at: number } | null>(null);
/** A key that was asked for may be any key, so MEMORY then opens on all of them, as it does in the rack. */
function act_memory(action: string): void {
    memory?.act(action);
    if (action !== 'open' || props.target === null) return;
    memory?.act('all');
    reveal.value = { key: props.target, at: Date.now() };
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
            always_open
            @act="(command) => lessons?.act(JSON.stringify(command))"
        />
        <ReviewPanel
            v-else-if="reviews?.view.value"
            :reviews="reviews.view.value"
            :sources="sources"
            :has_findings="has_memory"
            always_open
            @act="(command) => reviews?.act(JSON.stringify(command))"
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
