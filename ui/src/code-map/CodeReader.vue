<script setup lang="ts">
/** One file's text over the drawing, a window of lines at a time. */
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { CODE_MAP_ROUTE, code_text_schema, type CodeText } from '@tldrack/schemas/code-map.ts';
import { bridge_read } from '../settings/bridge-call.ts';
import { fmt_lines } from './code-map-model.ts';

const props = defineProps<{ repo: string; path: string; target: number }>();
const emit = defineEmits<{ close: [] }>();

const WINDOW = 1000;
const closer = ref<HTMLButtonElement | null>(null);
const selected = ref<HTMLElement | null>(null);
const start = ref(0);
const lines = ref<string[]>([]);
const last = ref<CodeText | null>(null);
const error = ref('');
const reading = ref(false);
const more = computed(() => (last.value === null ? 0 : Math.max(0, last.value.total_lines - start.value - lines.value.length)));

let asked = 0;
async function read_on(previous = false): Promise<void> {
    const mine = ++asked;
    reading.value = true;
    const offset = previous ? Math.max(0, start.value - WINDOW) : start.value + lines.value.length;
    const query = new URLSearchParams({
        repo: props.repo,
        path: props.path,
        from: String(offset),
        count: String(previous ? start.value - offset : WINDOW),
    });
    const reply = await bridge_read(`${CODE_MAP_ROUTE}/file?${query}`, code_text_schema, 'a file');
    if (mine !== asked) return;
    reading.value = false;
    error.value = reply.ok ? '' : reply.error;
    if (!reply.ok) return;
    if (reply.data.path !== props.path || reply.data.from !== offset || (previous && offset + reply.data.lines.length !== start.value)) {
        error.value = 'The file changed. Refresh the repository and search again.';
        return;
    }
    last.value = reply.data;
    if (previous) {
        start.value = offset;
        lines.value = [...reply.data.lines, ...lines.value];
        return;
    }
    lines.value = [...lines.value, ...reply.data.lines];
    if (props.target && props.target > start.value + lines.value.length) error.value = 'That line is no longer available.';
    if (props.target && reply.data.from === start.value) {
        await nextTick();
        selected.value?.querySelector('mark')?.scrollIntoView?.({ block: 'center' });
    }
}
watch(
    () => [props.repo, props.path, props.target],
    () => {
        start.value = Math.max(0, props.target - 8);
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
        <div ref="selected" class="cm-text" tabindex="0" role="region" aria-label="File text">
            <button v-if="start" type="button" class="board-btn" :disabled="reading" @click="read_on(true)">
                PREVIOUS {{ Math.min(start, WINDOW).toLocaleString('en-US') }} LINES
            </button>
            <ol :style="{ '--cm-digits': String(start + lines.length).length, counterReset: 'line ' + start }">
                <li v-for="(line, index) in lines" :key="index">
                    <mark v-if="target === start + index + 1">{{ line || ' ' }}</mark><template v-else>{{ line || ' ' }}</template>
                </li>
            </ol>
            <button v-if="more" type="button" class="board-btn" :disabled="reading" @click="read_on()">
                NEXT {{ Math.min(more, WINDOW).toLocaleString('en-US') }} LINES
            </button>
            <p v-else-if="last?.truncated" class="cm-dim">The file is longer than this page reads.</p>
        </div>
    </section>
</template>
