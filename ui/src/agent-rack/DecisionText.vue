<script setup lang="ts">
import { computed } from 'vue';

const props = defineProps<{ text: string }>();

// The inbox stores one line for safe reuse in agent prompts (bridge/tldrack/inbox.py).
// Only split matching pairs or longer runs. A lone parenthetical number may just be a reference.
const list = computed(() => {
    const markers = [...props.text.matchAll(/(?<!\S)(?:\(\d{1,2}\)|\d{1,2}[.)]|•)(?=\s+\S)/g)];
    const starts = markers.filter((marker, i) => follows(markers[i - 1], marker) || follows(marker, markers[i + 1]));
    return {
        intro: props.text.slice(0, starts[0]?.index),
        items: starts.map((match, i) => ({
            marker: match[0],
            body: props.text.slice(match.index + match[0].length, starts[i + 1]?.index),
        })),
    };
});

function follows(first?: RegExpMatchArray, second?: RegExpMatchArray): boolean {
    if (!first || !second) return false;
    return second[0] === first[0].replace(/\d+/, (digits) => String(Number(digits) + 1));
}
</script>

<template>
    <span>
        <span v-if="list.intro">{{ list.intro }}</span>
        <span v-if="list.items.length" role="list">
            <span v-for="(item, i) in list.items" :key="i" role="listitem">
                <strong>{{ item.marker }}</strong><span>{{ item.body }}</span>
            </span>
        </span>
    </span>
</template>

<style scoped>
[role='listitem'] {
    display: grid;
    grid-template-columns: 2.3em minmax(0, 1fr);
}
strong {
    font-variant-numeric: tabular-nums;
}
</style>
