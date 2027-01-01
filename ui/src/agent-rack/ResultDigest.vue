<script setup lang="ts">
/** A press on a completed row reads its own results. Only the project digest can spend a slot on another session. */
import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue';
import type { MapSelectReply, ProjectRef, Result, SourceRef } from '@tldrack/schemas/project-map.ts';
import { load_rack_run } from '../project-map/selection.ts';
import { open_map } from '../project-map/address.ts';
import { map_call, MapFailure } from '../project-map/client.ts';
import ReadingDigest from '../project-map/ReadingDigest.vue';
import { MAP_BLOCKED } from './map-open.ts';

const props = defineProps<{ lineage?: string; run: string | null }>();
const projects = shallowRef<ProjectRef[]>([]);
const project = ref('');
const results = shallowRef<Result[]>([]);
const selected = ref<string | null>(null);
const sources = new Map<string, SourceRef>();
const run_rev = ref<number>();
const more = shallowRef<{ rev: number; before: number }>();
const state = ref<'loading' | 'ready' | 'failed'>('loading');
const blocked = ref(false);
let pending = new AbortController();

function clear(): void {
    pending.abort();
    pending = new AbortController();
    results.value = [];
    run_rev.value = undefined;
    sources.clear();
    more.value = undefined;
    blocked.value = false;
    state.value = 'loading';
}

function fail(): void {
    clear();
    projects.value = [];
    selected.value = null;
    project.value = '';
    state.value = 'failed';
}

async function refresh(): Promise<void> {
    clear();
    projects.value = [];
    if (document.hidden) return;
    const { signal } = pending;
    try {
        const run = props.run ? await load_rack_run(project.value || null, props.run, signal) : null;
        const reply = run ?? (await map_call({ op: 'projects' }, signal));
        if (signal.aborted) return;
        if (project.value && !reply.projects.some((item) => item.id === project.value)) return fail();
        projects.value = reply.projects;
        if (reply.projects.length === 1) project.value = reply.projects[0].id;
        if (run?.landing === 'limited' || run?.landing === 'ambiguous') return fail();
        if (run?.page) {
            run_rev.value = run.page.rev;
            keep(run.page, run.records);
        }
        if (!project.value || run) state.value = 'ready';
    } catch {
        if (!signal.aborted) fail();
    }
}

function choose_project(event: Event): void {
    project.value = (event.target as HTMLSelectElement).value;
    selected.value = null;
    void refresh();
}

function belongs(card: Result, page: MapSelectReply): boolean {
    if (props.run) {
        return page.sources.some(({ id, locator }) => card.evidence.includes(id) && 'run' in locator && locator.run === props.run);
    }
    return card.actor.kind === 'session' && card.actor.lineage === props.lineage;
}

function keep(page: MapSelectReply, records = page.records): void {
    const cards = records.filter((record): record is Result => record.kind === 'result' && belongs(record, page));
    for (const source of page.sources) if (cards.some((card) => card.evidence.includes(source.id))) sources.set(source.id, source);
    results.value = [...results.value, ...cards];
}

// No conversation id travels on a rack row. Match the writer's lineage in one page at the digest's revision.
async function read(rev: number, before?: number): Promise<void> {
    if (props.run) return;
    const { signal } = pending;
    state.value = 'loading';
    try {
        if (rev) {
            const page = await map_call({ op: 'select', project: project.value, ref: null, known_at: null, rev, before }, signal);
            if (signal.aborted) return;
            if (
                page.project.id !== project.value ||
                page.rev !== rev ||
                page.selection.ref !== null ||
                page.selection.known_at !== null ||
                (before !== undefined && page.records[0]?.rev >= before)
            )
                throw new MapFailure('fault');
            keep(page);
            more.value = page.next_before === null ? undefined : { rev, before: page.next_before };
        }
        state.value = 'ready';
    } catch {
        if (!signal.aborted) fail();
    }
}

function open(ref: string | null): void {
    blocked.value = !open_map({ project: project.value, ref, known_at: null });
}
onMounted(() => {
    document.addEventListener('visibilitychange', refresh);
    void refresh();
});
onBeforeUnmount(() => {
    pending.abort();
    document.removeEventListener('visibilitychange', refresh);
});
</script>

<template>
    <section class="results" aria-label="Result digest">
        <template v-if="projects.length">
            <label v-if="projects.length > 1">
                Project
                <select :value="project" @change="choose_project">
                    <option value="">Choose a project</option>
                    <option v-for="item in projects" :key="item.id" :value="item.id">{{ item.label }} · {{ item.id.slice(-6) }}</option>
                </select>
            </label>
            <template v-if="project">
                <p>{{ projects.find((item) => item.id === project)?.label }} · {{ run ? 'Citing ' + run : 'From this session' }}</p>
                <ReadingDigest
                    v-if="!run || results.length"
                    :key="project"
                    :run_rev="run_rev"
                    :project="project"
                    :results="results"
                    :selected="selected"
                    @loaded="read"
                    @failed="fail"
                    @select="selected = selected === $event ? null : $event"
                    v-slot="{ card }"
                >
                    <div class="detail">
                        <p><strong>How</strong> · {{ card.card?.how ?? 'No method recorded' }}</p>
                        <p><strong>Weakest point</strong> · {{ card.limits ?? 'Unknown' }}</p>
                        <p><strong>Next decision</strong> · {{ card.card?.next?.decision ?? (card.card ? 'None' : 'Unknown') }}</p>
                        <p v-if="card.card?.next?.changes">What would change · {{ card.card.next.changes }}</p>
                        <p v-if="card.card?.next?.unless">Stop if · {{ card.card.next.unless }}</p>
                        <p v-for="id in card.evidence" :key="id">Evidence · {{ sources.get(id)?.title ?? id }}</p>
                        <button class="fui-control" @click="open(card.id)">Check sources in project map →</button>
                    </div>
                </ReadingDigest>
                <p v-if="state === 'ready' && !results.length" role="status">
                    {{ more ? 'No match in these records.' : 'No matching result.' }}
                </p>
                <button v-if="more" class="fui-control" :disabled="state === 'loading'" @click="read(more.rev, more.before)">
                    Older results
                </button>
                <button class="fui-control" @click="open(null)">All project results →</button>
            </template>
        </template>
        <p v-else-if="state === 'ready'">No projects are enabled.</p>
        <p v-if="state === 'loading'" role="status">Checking results…</p>
        <p v-if="state === 'failed'" role="alert">Results unavailable. <button class="fui-control" @click="refresh">Retry</button></p>
        <p v-if="blocked" role="alert">{{ MAP_BLOCKED }}</p>
    </section>
</template>

<style scoped>
.results {
    padding: 8px;
    font:
        15px/1.45 system-ui,
        sans-serif;
    color: var(--rack-text);
    overflow-wrap: anywhere;
    max-height: 55dvh;
    overflow: auto;
    user-select: text;
}
.results :is(select, button) {
    max-width: 100%;
    min-height: 40px;
    white-space: normal;
}
p {
    margin: 6px 0;
}
.detail {
    padding: 6px 10px;
    border-inline-start: 2px solid var(--fui-accent);
}
</style>
