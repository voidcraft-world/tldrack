<script setup lang="ts">
/** One file's text over the drawing, a window of lines at a time. */
import { computed, onMounted, ref, watch } from 'vue';
import { CODE_MAP_ROUTE, code_text_schema, type CodeText } from '@tldrack/schemas/code-map.ts';
import { bridge_read } from '../settings/bridge-call.ts';
import { fmt_lines } from './code-map-model.ts';

const props = defineProps<{ repo: string; path: string }>();
const emit = defineEmits<{ close: [] }>();

const WINDOW = 1000;
const closer = ref<HTMLButtonElement | null>(null);
const lines = ref<string[]>([]);
const last = ref<CodeText | null>(null);
const error = ref('');
const reading = ref(false);
const more = computed(() => (last.value === null ? 0 : Math.max(0, last.value.total_lines - lines.value.length)));

let asked = 0;
async function read_on(): Promise<void> {
    const mine = ++asked;
    reading.value = true;
    const query = new URLSearchParams({ repo: props.repo, path: props.path, from: String(lines.value.length), count: String(WINDOW) });
    const reply = await bridge_read(`${CODE_MAP_ROUTE}/file?${query}`, code_text_schema, 'a file');
    if (mine !== asked) return;
    reading.value = false;
    error.value = reply.ok ? '' : reply.error;
    if (!reply.ok) return;
    last.value = reply.data;
    lines.value = [...lines.value, ...reply.data.lines];
}
watch(
    () => [props.repo, props.path],
    () => {
        lines.value = [];
        last.value = null;
        void read_on();
    },
    { immediate: true }
);
onMounted(() => closer.value?.focus());
</script>

<template>
    <section class="cm-reader" role="dialog" :aria-label="path" @keydown.esc="emit('close')">
        <header>
            <h2>{{ path }}</h2>
            <span v-if="last">{{ fmt_lines(last.total_lines) }}</span>
            <button ref="closer" type="button" class="board-btn" @click="emit('close')">CLOSE</button>
        </header>
        <p v-if="error" class="fui-callout fui-callout--warn cm-line" role="alert">{{ error }}</p>
        <div class="cm-text" tabindex="0" role="region" aria-label="File text">
            <ol :style="{ '--cm-digits': String(lines.length).length }">
                <li v-for="(line, index) in lines" :key="index">{{ line || ' ' }}</li>
            </ol>
            <button v-if="more" type="button" class="board-btn" :disabled="reading" @click="read_on">
                NEXT {{ Math.min(more, WINDOW).toLocaleString('en-US') }} LINES
            </button>
            <p v-else-if="last?.truncated" class="cm-dim">The file is longer than this page reads.</p>
        </div>
    </section>
</template>
