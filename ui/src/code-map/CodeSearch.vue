<script setup lang="ts">
import { ref, shallowRef, watch } from 'vue';
import { CODE_MAP_ROUTE, code_search_schema, type CodeSearchResult, type CodeState } from '@tldrack/schemas/code-map.ts';
import { bridge_read } from '../settings/bridge-call.ts';

const props = defineProps<{ state: CodeState }>();
const emit = defineEmits<{ open: [file: string, line: number] }>();
const query = ref('');
const definition = ref(false);
const semantic = ref(false);
const result = shallowRef<CodeSearchResult>();
const error = ref('');
const busy = ref(false);
let request = 0;

watch([query, definition, semantic, () => props.state], () => {
    request++;
    result.value = undefined;
    error.value = '';
    busy.value = false;
});

async function search() {
    if (busy.value || !query.value.trim()) return;
    const current = ++request;
    const repo = props.state.repo;
    const mode = definition.value ? 'definition' : semantic.value ? 'semantic' : 'text';
    const params = new URLSearchParams({ repo, q: query.value.trim(), mode });
    busy.value = true;
    result.value = undefined;
    error.value = '';
    const reply = await bridge_read(`${CODE_MAP_ROUTE}/search?${params}`, code_search_schema, 'code matches', 30000);
    if (request !== current) return;
    busy.value = false;
    if (!reply.ok) error.value = reply.error;
    else if (reply.data.repo !== repo) error.value = 'The repository changed. Search again.';
    else result.value = reply.data;
}
</script>

<template>
    <form class="cm-lookup" role="search" aria-label="Search repository" @submit.prevent="search">
        <h2>Code and docs</h2>
        <div>
            <input
                v-model="query"
                class="cm-field"
                type="search"
                maxlength="120"
                required
                placeholder="Symbol or text"
                aria-label="Symbol or text"
            />
            <button type="submit" class="board-btn" :disabled="busy || !query.trim()">{{ busy ? 'FINDING' : 'FIND' }}</button>
        </div>
        <label><input v-model="definition" type="checkbox" :disabled="semantic" /> Definitions only</label>
        <label><input v-model="semantic" type="checkbox" :disabled="definition" /> Semantic search</label>
        <p v-if="error" role="alert">{{ error }}</p>
        <template v-if="result">
            <p role="status">
                {{ result.rows.length ? 'Matches across the repository' : 'No matches found' }}{{ result.cut ? ' · partial results' : '' }}
            </p>
            <p v-if="result.embedded">MiniLM compared {{ result.embedded }} passages locally.</p>
            <p v-else-if="result.embedded === 0">Showing keyword results. Check <code>tldrack embeddings status</code>.</p>
            <ul>
                <li v-for="row in result.rows" :key="row.path + ':' + row.line">
                    <button type="button" :title="row.text" @click="emit('open', row.path, row.line)">
                        <span
                            >{{ row.path }}:{{ row.line }}<small>{{ row.text }}</small></span
                        >
                    </button>
                </li>
            </ul>
        </template>
    </form>
</template>
