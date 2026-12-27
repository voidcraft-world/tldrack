<script setup lang="ts">
import { computed } from 'vue';

const props = defineProps<{ text: string; frozen: boolean }>();
const emit = defineEmits<{ reveal: [path: string] }>();

// Consume whole words so a URL cannot turn into a local path. Quoted paths may contain spaces.
const tokens = /(?:^|[\s([{])(?:(['"`])([^\n]+?)\1|([^\s<>'"`()[\]{}]+))/gu;
const extension = /\.(?:md|txt|json|ya?ml|toml|csv|log|pdf|png|jpe?g|svg|html|css|vue|[jt]sx?|py|sh|rs|go|sql|xml|zip)$/iu;

function looks_like_path(path: string): boolean {
    if (/[:\\<>*?|]|\/\/|(?:^|\/)\.\.(?:\/|$)/u.test(path)) return false;
    if (/^(?:~|\.)?\/./u.test(path)) return true;
    // Require file evidence for bare names and relative paths to skip branches, ratios and "and/or".
    if (!path.includes('/')) return /^[\p{L}\d_. -]+$/u.test(path) && extension.test(path);
    return /^[\p{L}\d_.@+-][\p{L}\d_.@+ -]*\//u.test(path) && (path.endsWith('/') || /\.[\p{L}\d]+$/u.test(path));
}

const parts = computed(() => {
    const result: { text: string; path?: boolean }[] = [];
    let start = 0;
    for (const match of props.text.matchAll(tokens)) {
        const word = match[2] ?? match[3];
        const path = word.replace(/[.,;!?]+$/, '').replace(/:(?:\d+(?::\d+)?)?$/, '');
        if (!looks_like_path(path)) continue;
        const at = match.index + match[0].indexOf(word);
        if (start < at) result.push({ text: props.text.slice(start, at) });
        result.push({ text: path, path: true });
        start = at + path.length;
    }
    if (start < props.text.length) result.push({ text: props.text.slice(start) });
    return result;
});
</script>

<template>
    <span>
        <template v-for="(part, index) in parts" :key="index">
            <button
                v-if="part.path"
                type="button"
                class="decision-path"
                :disabled="frozen"
                :aria-label="`Show in Finder: ${part.text}`"
                title="Show in Finder"
                @click.stop="emit('reveal', part.text)"
            >
                {{ part.text }}
            </button>
            <template v-else>{{ part.text }}</template>
        </template>
    </span>
</template>

<style scoped>
.decision-path {
    position: relative;
    margin: 0;
    padding: 0;
    max-width: 100%;
    border: 0;
    background: transparent;
    color: var(--color-accent-green, #93ffd4);
    font: inherit;
    vertical-align: baseline;
    text-align: left;
    text-decoration: underline;
    text-underline-offset: 0.15em;
    white-space: normal;
    overflow-wrap: anywhere;
    cursor: pointer;
}
.decision-path:hover {
    background: rgba(147, 255, 212, 0.12);
}
.decision-path:focus-visible {
    outline: 2px solid currentColor;
    outline-offset: 1px;
}
.decision-path:disabled {
    cursor: not-allowed;
}
</style>
