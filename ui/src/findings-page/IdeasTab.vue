<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import { MAP_PAGE_MAX, type Idea, type ProjectRef } from '@tldrack/schemas/project-map.ts';
import { MAP_PAGE } from '../config/pages.ts';
import { idea_hash, idea_in_hash, map_hash } from '../project-map/address.ts';
import { map_call, MapFailure } from '../project-map/client.ts';
import { idea_word } from '../project-map/record-words.ts';
import { same_selection } from '../project-map/selection.ts';
import { provide_idea_drafts } from '../project-map/idea-drafts.ts';
import IdeaActions from '../project-map/IdeaActions.vue';
import SafeLink from './SafeLink.vue';
import CardQueue from './CardQueue.vue';
import './lessons.css';

const GoalEditor = defineAsyncComponent(() => import('../project-map/GoalEditor.vue'));
defineProps<{ has_memory?: boolean }>();
const expanded = ref(false);
const emit = defineEmits<{ gone: [] }>();
provide_idea_drafts();
const projects = shallowRef<ProjectRef[]>([]);
const project = ref('');
const ideas = shallowRef<Idea[]>([]);
const selected = ref<string | null>(null);
const idea = computed(() => ideas.value.find((item) => item.id === selected.value));
const cards = computed(() =>
    ideas.value.map((item) => ({
        kind: 'idea' as const,
        key: item.id,
        line: item.title,
        word: idea_word(item.state),
        hue: item.state === 'proposed' ? ('warn' as const) : ('work' as const),
        meta: 'r' + item.rev,
    }))
);
const busy = ref(true);
const error = ref('');
const heading = ref<HTMLElement>();
const before = ref<number | null>(null);
let rev: number | undefined;
let pending: AbortController | undefined;

function fail(reason: unknown) {
    pending?.abort();
    busy.value = false;
    projects.value = [];
    ideas.value = [];
    before.value = null;
    if (reason instanceof MapFailure && reason.code === 'off') emit('gone');
    error.value =
        reason instanceof MapFailure && ['unknown_project', 'unknown_ref', 'unplaced'].includes(reason.code)
            ? 'This project or idea is unavailable.'
            : 'Cannot read ideas. Check the connection and project access.';
}

function open(id: string, focus = true) {
    if (selected.value !== id) expanded.value = false;
    selected.value = id;
    history.replaceState(null, '', idea_hash(project.value, id));
    if (focus) void nextTick(() => heading.value?.focus());
}

async function read(more = false, focus = false) {
    pending?.abort();
    pending = new AbortController();
    const { signal } = pending;
    const address = idea_in_hash(location.hash);
    if (!more) {
        projects.value = [];
        project.value = address?.project ?? '';
        selected.value = address?.id ?? null;
        ideas.value = [];
        before.value = null;
        rev = undefined;
    }
    if (document.hidden) {
        busy.value = true;
        return;
    }
    if (!address && location.hash.toLowerCase().startsWith('#ideas/')) {
        error.value = 'Invalid idea link.';
        return;
    }
    error.value = '';
    busy.value = true;
    try {
        if (!more) {
            const reply = await map_call({ op: 'projects' }, signal);
            if (signal.aborted) return;
            projects.value = reply.projects;
            if (!address) return;
            if (!projects.value.some((p) => p.id === address.project)) throw new MapFailure('unknown_project');
        }
        const selection = { project: project.value, ref: null, known_at: null };
        // Page at one revision until the linked idea is found. A page with only results is not an empty project.
        do {
            const page = await map_call(
                { op: 'select', ...selection, limit: MAP_PAGE_MAX, rev, before: before.value ?? undefined },
                signal
            );
            if (signal.aborted) return;
            if (
                !same_selection(page.selection, selection) ||
                (rev !== undefined && rev !== page.rev) ||
                (before.value !== null && page.records[0]?.rev >= before.value)
            )
                throw new MapFailure('fault');
            rev = page.rev;
            before.value = page.next_before;
            const next = page.records.filter((row): row is Idea => row.kind === 'idea');
            if (next.some((row) => ideas.value.some((old) => old.id === row.id))) throw new MapFailure('fault');
            ideas.value = [...ideas.value, ...next];
        } while (before.value && (selected.value ? !idea.value : !ideas.value.length));
        if (selected.value && !idea.value) throw new MapFailure('unknown_ref');
        if (!more && ideas.value.length) open(selected.value ?? ideas.value[0].id, focus);
    } catch (reason) {
        if (!signal.aborted) fail(reason);
    } finally {
        if (!signal.aborted) busy.value = false;
    }
}

function pick(id: string) {
    expanded.value = false;
    history.replaceState(null, '', id ? idea_hash(id) : '#ideas');
    void read();
}
function refresh() {
    void read(false, true);
}
function href(id: string) {
    return MAP_PAGE + map_hash({ project: project.value, ref: id, known_at: null });
}
onMounted(() => {
    document.addEventListener('visibilitychange', refresh);
    void read();
});
onUnmounted(() => {
    pending?.abort();
    document.removeEventListener('visibilitychange', refresh);
});
</script>

<template>
    <div class="ideas lessons">
        <div v-if="error" role="alert">
            <p>{{ error }}</p>
            <button type="button" @click="refresh">Retry</button>
            <button type="button" @click="pick('')">Choose a project</button>
        </div>
        <template v-else>
            <label for="ideas-project">Project</label>
            <select id="ideas-project" :value="project" @change="pick(($event.target as HTMLSelectElement).value)">
                <option value="">Choose a project</option>
                <option v-for="item in projects" :key="item.id" :value="item.id">{{ item.label }} · {{ item.id.slice(-6) }}</option>
            </select>
            <button v-if="project" type="button" :disabled="busy" @click="refresh">Refresh</button>
            <p v-if="busy" role="status">Reading ideas…</p>
            <p v-else-if="!projects.length">No enabled projects. <a :href="MAP_PAGE">Manage projects</a></p>
            <p v-else-if="project && !ideas.length">
                No ideas yet. Inspect a source in <a :href="MAP_PAGE + map_hash({ project, ref: null, known_at: null })">Project map</a> to
                pin one.
            </p>
            <div v-if="ideas.length" class="review">
                <div>
                    <CardQueue label="Ideas" :cards="cards" :current="selected" :whole="!before" @open="open" />
                    <button v-if="before" type="button" :disabled="busy" @click="read(true)">Read older records</button>
                </div>
                <article v-if="idea" :key="idea.id" aria-labelledby="idea-title">
                    <strong
                        >{{ idea.state === 'proposed' ? 'Draft for review' : idea.state }} · r{{ idea.rev }} ·
                        {{ idea.actor.kind === 'session' ? idea.actor.name : idea.actor.kind }}</strong
                    >
                    <h3 id="idea-title" ref="heading" tabindex="-1">{{ idea.title }}</h3>
                    <p v-if="idea.reason">Reason · {{ idea.reason }}</p>
                    <p v-if="idea.revisit || idea.state === 'parked'">Revisit when · {{ idea.revisit ?? 'No condition recorded' }}</p>
                    <p v-if="idea.detail">{{ idea.detail }}</p>
                    <p v-if="idea.test">Check · {{ idea.test }}</p>
                    <p v-if="idea.owner">Owner · <SafeLink :text="idea.owner" /></p>
                    <p v-if="idea.scope">
                        Scope · {{ [...idea.scope.paths, idea.scope.conditions, idea.scope.revision].filter(Boolean).join(' · ') }}
                    </p>
                    <nav>
                        <a v-for="id in idea.evidence.filter((ref) => ref.startsWith('result-'))" :key="id" :href="href(id)"
                            >Open result · {{ id.slice(-6) }} →</a
                        >
                        <a :href="href(idea.id)">View on map →</a>
                    </nav>
                    <IdeaActions :idea="idea" :project="project" review @refresh="refresh" @failed="fail" />
                    <details class="lessons__fold" :open="expanded" @toggle="expanded = ($event.target as HTMLDetailsElement).open">
                        <summary>Goals and linked defects</summary>
                        <GoalEditor
                            v-if="expanded"
                            :key="String(has_memory)"
                            :idea="idea"
                            :has_memory="!!has_memory"
                            @refresh="refresh"
                            @failed="fail"
                        />
                    </details>
                </article>
            </div>
        </template>
    </div>
</template>

<style scoped>
.ideas {
    font-size: 16px;
    overflow-wrap: anywhere;
}
select,
button {
    max-width: 100%;
    margin: 4px;
    min-height: 44px;
    padding: 8px;
    color: inherit;
    font: inherit;
    background: var(--rack-surface);
    border: 1px solid var(--rack-muted);
    border-radius: 4px;
    cursor: pointer;
}
.review {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 2fr);
    gap: 14px;
    margin-top: 12px;
}
article {
    border: 1px solid color-mix(in srgb, var(--rack-muted) 40%, transparent);
    background: var(--rack-surface);
    border-radius: 6px;
    padding: 18px;
}
article p {
    white-space: pre-wrap;
}
strong {
    color: var(--fui-accent);
    text-transform: uppercase;
    font: 700 14px var(--fui-mono);
}
nav {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
}
a {
    color: var(--fui-accent);
}
@media (max-width: 779px) {
    .review {
        grid-template-columns: minmax(0, 1fr);
    }
}
</style>
