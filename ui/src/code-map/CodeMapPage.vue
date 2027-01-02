<script setup lang="ts">
/**
 * CODE: one repository drawn so that a file's area is its lines. Press a directory to fill the page with it, a file to
 * read it. Which repositories there are, and what may be read: owned by `plugins/code-map/` — see its README.
 */
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue';
import { CODE_MAP_ROUTE, code_repos_schema, code_state_schema, type CodeRepo, type CodeState } from '@tldrack/schemas/code-map.ts';

import { RACK_PAGE, SETTINGS_PAGE } from '../config/pages.ts';
import { bridge_read, type BridgeFailure } from '../settings/bridge-call.ts';
import CodeSearch from './CodeSearch.vue';
import CodeReader from './CodeReader.vue';
import CodeTreemap from './CodeTreemap.vue';
import {
    address_hash,
    build_tree,
    CODE_GROUPS,
    crumbs,
    dir_at_path,
    fmt_files,
    fmt_lines,
    fmt_share,
    group_of,
    lang_color,
    lang_name,
    lang_totals,
    leaves,
    parse_address,
    path_matches,
    type CodeAddress,
    type CodeGroup,
    type CodeLeaf,
    type CodeNode,
} from './code-map-model.ts';

/** A first read of a large repository on a busy machine. */
const SCAN_TIMEOUT_MS = 30_000;
const LIST_ROWS = 100;

const page = (name: string): string => new URL(name, window.location.href).href;

const repos = ref<CodeRepo[] | null>(null);
const state = shallowRef<CodeState | null>(null);
const failure = ref<BridgeFailure | null>(null);
const reading = ref(false);
const at = ref<CodeAddress>(parse_address(window.location.hash));
const groups = ref<ReadonlySet<CodeGroup>>(new Set<CodeGroup>(['source']));
const lang = ref<string | null>(null);
const query = ref('');
const target = ref(0);

let asked = 0;
async function read(refresh = false): Promise<void> {
    const mine = ++asked;
    reading.value = true;
    const listed = await bridge_read(`${CODE_MAP_ROUTE}/repos`, code_repos_schema, 'a repository list', SCAN_TIMEOUT_MS);
    if (mine !== asked) return;
    if (listed.ok) repos.value = listed.data.repos;
    const repo = listed.ok ? (listed.data.repos.find(({ id }) => id === at.value.repo) ?? listed.data.repos[0]) : undefined;
    if (!repo) {
        reading.value = false;
        failure.value = listed.ok ? null : listed;
        return;
    }
    // A link to a repository that is no longer saved opens the first one, at its top.
    if (repo.id !== at.value.repo) at.value = { repo: repo.id, dir: '', file: '' };
    const query_text = new URLSearchParams({ repo: repo.id, ...(refresh ? { refresh: '1' } : {}) });
    const scanned = await bridge_read(`${CODE_MAP_ROUTE}/state?${query_text}`, code_state_schema, 'a repository', SCAN_TIMEOUT_MS);
    if (mine !== asked) return;
    reading.value = false;
    failure.value = scanned.ok ? null : scanned;
    if (scanned.ok) state.value = scanned.data;
}

function show(next: CodeAddress, line = 0): void {
    target.value = line;
    const other = next.repo !== at.value.repo;
    at.value = next;
    if (!other) return;
    state.value = null;
    lang.value = null;
    void read();
}
function go(to: Partial<CodeAddress>, line = 0): void {
    const next = { ...at.value, file: '', ...to };
    window.history.pushState(null, '', address_hash(next));
    show(next, line);
}
const follow_address = (): void => show(parse_address(window.location.hash));
onMounted(() => {
    window.addEventListener('popstate', follow_address);
    void read();
});
onBeforeUnmount(() => window.removeEventListener('popstate', follow_address));

const open = (node: CodeNode): void => go(node.kind === 'dir' ? { dir: node.path } : { file: node.path });
function toggle(group: CodeGroup): void {
    const next = new Set(groups.value);
    if (!next.delete(group)) next.add(group);
    groups.value = next;
}

const tree = computed(() => build_tree(state.value?.files ?? [], groups.value));
const dir = computed(() => dir_at_path(tree.value, at.value.dir));
const path_line = computed(() => crumbs(state.value?.name ?? '', dir.value.path));
const files = computed(() => leaves(dir.value));
const langs = computed(() => lang_totals(files.value));
const group_lines = computed(() => {
    const totals: Record<CodeGroup, number> = { source: 0, doc: 0, config: 0, vendored: 0 };
    for (const file of state.value?.files ?? []) {
        const group = group_of(file);
        if (group) totals[group] += file.lines ?? 0;
    }
    return totals;
});

/** A language that the directory does not hold dims nothing. */
const picked_lang = computed(() => (langs.value.some((row) => row.lang === lang.value) ? lang.value : null));
const narrowed = computed(() => picked_lang.value !== null || query.value.trim() !== '');
const lit = computed(() => {
    const [only, words] = [picked_lang.value, query.value];
    return (leaf: CodeLeaf): boolean => (only === null || leaf.file.lang === only) && path_matches(leaf.path, words);
});
const found = computed(() => files.value.filter(lit.value).sort((a, b) => b.lines - a.lines));
const changed = computed(() => found.value.filter(({ file }) => file.modified).length);
const found_lines = computed(() => found.value.reduce((sum, leaf) => sum + leaf.lines, 0));
/** What is in the directory, or while the page is narrowed the files that match, wherever they are in it. */
const rows = computed<CodeNode[]>(() => (narrowed.value ? found.value : dir.value.children));
const row_name = (node: CodeNode): string => {
    if (node.kind === 'dir') return `${node.name}/`;
    return narrowed.value && dir.value.path ? node.path.slice(dir.value.path.length + 1) : narrowed.value ? node.path : node.name;
};
</script>

<template>
    <div class="nv-board cm">
        <header class="nv-head fui-panel">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <h1 class="fui-techtext cm-title">CODE</h1>
            <select
                v-if="repos?.length"
                class="cm-field"
                aria-label="Repository"
                :value="at.repo"
                @change="go({ repo: ($event.target as HTMLSelectElement).value, dir: '' })"
            >
                <option v-for="repo in repos" :key="repo.id" :value="repo.id">{{ repo.name }}</option>
            </select>
            <input v-model="query" class="cm-field cm-search" type="search" placeholder="Find a file" aria-label="Find a file" />
            <div class="cm-groups" role="group" aria-label="What to count">
                <button
                    v-for="(label, group) in CODE_GROUPS"
                    :key="group"
                    type="button"
                    :aria-pressed="groups.has(group)"
                    :title="fmt_lines(group_lines[group])"
                    @click="toggle(group)"
                >
                    {{ label }}
                </button>
            </div>
            <span class="cm-grow"></span>
            <button type="button" class="board-btn" :disabled="reading" title="Read the repository again" @click="read(true)">
                {{ reading ? 'READING' : 'REFRESH' }}
            </button>
            <a class="board-btn" :href="page(RACK_PAGE)" title="Back to the rack">RACK</a>
        </header>

        <p v-if="failure?.kind === 'missing'" class="fui-callout cm-line" role="alert">
            The Code plugin is not running. Switch on <b>code-map</b> in <a :href="`${page(SETTINGS_PAGE)}#plugins`">Settings → Plugins</a>,
            then restart the bridge there.
        </p>
        <p v-else-if="failure" class="fui-callout fui-callout--warn cm-line" role="alert">{{ failure.error }}</p>
        <p v-else-if="repos?.length === 0" class="fui-callout cm-line">
            None of your saved directories is a git repository. Add one in
            <a :href="`${page(SETTINGS_PAGE)}#directories`">Settings → Directories</a>.
        </p>
        <p v-else-if="state === null" class="cm-dim cm-line" role="status">Reading the repository…</p>

        <main v-if="state" class="cm-main">
            <div class="cm-sum">
                <nav aria-label="Directory">
                    <template v-for="(crumb, index) in path_line" :key="crumb.path">
                        <span v-if="index" aria-hidden="true">/</span>
                        <button
                            type="button"
                            :aria-current="index === path_line.length - 1 ? 'location' : undefined"
                            @click="go({ dir: crumb.path })"
                        >
                            {{ crumb.name }}
                        </button>
                    </template>
                </nav>
                <strong>{{ fmt_lines(found_lines) }}</strong>
                <span>
                    {{ fmt_files(found.length)
                    }}<template v-if="changed">
                        · <em>{{ changed }} changed</em></template
                    ><template v-if="state.branch"> · {{ state.branch }}</template>
                </span>
            </div>

            <div class="cm-body">
                <div class="cm-stage">
                    <CodeTreemap v-if="dir.files" :dir="dir" :lit="lit" @open="open" />
                    <p v-else class="cm-dim cm-line">Nothing here to count. Switch on another kind above.</p>
                    <CodeReader v-if="at.file" :repo="at.repo" :path="at.file" :target="target" @close="go({})" />
                </div>
                <aside>
                    <CodeSearch :key="state.repo" :state="state" @open="(file, line) => go({ file }, line)" />
                    <h2>Languages</h2>
                    <ul class="cm-langs">
                        <li v-for="row in langs" :key="row.lang">
                            <button
                                type="button"
                                :aria-pressed="picked_lang === row.lang"
                                @click="lang = picked_lang === row.lang ? null : row.lang"
                            >
                                <i :style="{ background: lang_color(row.lang) }"></i>
                                <span>{{ lang_name(row.lang) }}</span>
                                <b>{{ row.lines.toLocaleString('en-US') }}</b>
                                <small>{{ fmt_share(row.lines, dir.lines) }}</small>
                            </button>
                        </li>
                    </ul>
                    <h2>{{ narrowed ? 'Matches' : 'Contents' }}</h2>
                    <p v-if="!rows.length" class="cm-dim">No file matches.</p>
                    <ul class="cm-rows">
                        <li v-for="row in rows.slice(0, LIST_ROWS)" :key="row.path">
                            <button type="button" :title="row.path" @click="open(row)">
                                <span>{{ row_name(row) }}</span>
                                <b>{{ row.lines.toLocaleString('en-US') }}</b>
                                <i :style="{ width: `${(row.lines / rows[0].lines) * 100}%` }"></i>
                            </button>
                        </li>
                    </ul>
                    <p v-if="rows.length > LIST_ROWS" class="cm-dim">and {{ (rows.length - LIST_ROWS).toLocaleString('en-US') }} smaller</p>
                </aside>
            </div>
        </main>
    </div>
</template>
