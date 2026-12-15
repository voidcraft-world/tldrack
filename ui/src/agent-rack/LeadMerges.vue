<script setup lang="ts">
import { computed, ref } from 'vue';
import type { LeadRun } from './lead-client.ts';
import { recent_merges } from './recent-merges.ts';
import { pr_label } from './plan-client.ts';

const props = defineProps<{ run: LeadRun }>();
const limit = 5;
const expanded = ref(false);
const merges = computed(() => recent_merges(props.run));
const shown = computed(() => expanded.value ? merges.value : merges.value.slice(0, limit));
</script>

<template>
    <section class="merges" aria-label="Recent merges">
        <header>
            <strong>Recent merges</strong>
            <span>{{ merges.length }} merged</span>
            <button v-if="merges.length > limit" type="button" class="fui-control" :aria-expanded="expanded" @click="expanded = !expanded">
                {{ expanded ? 'Show latest' : 'Show all' }}
            </button>
        </header>
        <ul v-if="merges.length" :key="String(expanded)">
            <li v-for="merge in shown" :key="merge.url">
                <a :href="merge.url" target="_blank" rel="noopener noreferrer"
                    :title="merge.at === null ? merge.title : `${merge.title} · Verified ${new Date(merge.at * 1000).toLocaleString()}`">
                    <b><span aria-hidden="true">✓ </span>{{ pr_label(merge.url) }}</b>
                    <span class="subject">{{ merge.title }}</span>
                </a>
            </li>
        </ul>
    </section>
</template>

<style scoped>
.merges {
    --merged: var(--color-accent-green, #93ffd4);
    background: var(--rack-raised);
    border-left: 2px solid var(--merged);
    color: var(--rack-text);
    font-size: 14px;
    padding: 6px 8px;
}
header, a { display: flex; align-items: center; gap: 8px; min-height: 28px; }
header { flex-wrap: wrap; }
header span { font-size: 12px; color: var(--rack-muted); }
button { margin-left: auto; }
button, b { color: var(--merged); }
ul { margin: 0; padding: 0; list-style: none; max-height: 40vh; overflow: auto; }
li { padding: 3px 0; border-top: 1px solid rgba(255, 255, 255, 0.08); }
a { color: inherit; text-decoration: none; outline-offset: -2px; }
a:hover, a:focus-visible { background: var(--rack-surface); }
b { flex: none; font-family: monospace; }
.subject { flex: 1; overflow-wrap: anywhere; }
</style>
