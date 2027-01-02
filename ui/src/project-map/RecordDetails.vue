<script setup lang="ts">
import { computed, ref, defineAsyncComponent } from 'vue';
import type { MapRecord } from '@tldrack/schemas/project-map.ts';
import type { MapDirectionReply } from '@tldrack/schemas/map-direction.ts';
import type { MapView } from './selection.ts';
import { record_words } from './record-words.ts';

const LinkInspector = defineAsyncComponent(() => import('./LinkInspector.vue'));
const {
    view,
    record,
    grid = undefined,
} = defineProps<{ view: MapView; record: MapRecord; grid?: MapDirectionReply; inspecting: boolean }>();
const emit = defineEmits<{
    select: [id: string];
    move: [event: KeyboardEvent, index: number];
    inspect: [source: string, event: MouseEvent];
    links: [];
    failed: [error: unknown];
}>();
const others = computed(() => view.records?.filter((item) => item.id !== record.id) ?? []);
const focused_record = ref(0);
// A link can cross runs. Only a cited source identifies a run, and only loaded
// direction entries can name its features. Never borrow current labels for a past view.
const context = computed(() => {
    const labels = new Map<string, Set<string>>();
    const add = (id: string, name: string) => {
        if (!labels.has(id)) labels.set(id, new Set());
        labels.get(id)?.add(name);
    };
    for (const source of view.page?.sources ?? []) {
        if ('run' in source.locator) add(source.id, 'Run ' + source.locator.run);
    }
    if (grid) {
        const names = new Map(grid.features.map((f) => [f.id, f.name]));
        for (const entry of grid.entries)
            for (const record of entry.records)
                for (const { feature } of entry.features) {
                    const name = names.get(feature);
                    if (name) add(record.ref, 'Feature ' + name);
                }
    }
    return labels;
});
function record_context(item: MapRecord) {
    const ids = [item.id, ...item.evidence];
    if (item.kind === 'idea' && item.origin) ids.push(item.origin);
    return [...new Set(ids.flatMap((id) => [...(context.value.get(id) ?? [])]))].join(' · ');
}
</script>
<template>
    <strong>REVISION {{ record.rev }}</strong>
    <p v-if="record_context(record)">{{ record_context(record) }}</p>
    <p>Observed {{ new Date(record.observed_at * 1000).toLocaleString() }}</p>
    <p v-if="record.kind === 'result' && record.proof.kind === 'merge'">Verified head · {{ record.proof.head }}</p>
    <p v-if="record.kind === 'result' && record.proof.kind !== 'claim' && record.proof.commit">Commit · {{ record.proof.commit }}</p>
    <template v-if="view.selection.known_at === null">
        <button data-links :aria-expanded="inspecting" @click="emit('links')">Inspect links</button>
        <LinkInspector
            v-if="inspecting"
            :project="record.project"
            :record="record.id"
            @inspect="(id, event) => emit('inspect', id, event)"
            @select="emit('select', $event)"
            @failed="emit('failed', $event)"
        />
    </template>
    <template v-if="others.length">
        <h3>Related records</h3>
        <p>Matching run IDs show work from the same run. Features reflect loaded periods.</p>
        <div>
            <button
                v-for="(item, index) in others"
                :key="item.id"
                class="related"
                :data-shown="item.id"
                :tabindex="focused_record === index ? 0 : -1"
                @focus="focused_record = index"
                @keydown="emit('move', $event, index)"
                @click="emit('select', item.id)"
            >
                {{ record_words(item) }} · {{ item.title }}<small v-if="record_context(item)"> · {{ record_context(item) }}</small>
            </button>
        </div>
    </template>
</template>
<style scoped>
.related {
    display: block;
    text-align: left;
    margin: 6px 0;
}
</style>
