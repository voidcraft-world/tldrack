<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import type { MapDirectionReply } from '@tldrack/schemas/map-direction.ts';
import type { DirectionRow } from './direction.ts';
import { branch_memory, feature_outline, reveal_features } from './feature-tree.ts';

const props = defineProps<{
    page: MapDirectionReply;
    rows: DirectionRow[];
    selected?: string | null;
    reveal?: string | null;
    both: boolean;
}>();
const emit = defineEmits<{ choose: [row: DirectionRow]; close: [] }>();
const tree = ref<HTMLElement>();
const memory = branch_memory(props.page.project.id);
const open = ref(memory.read());
const focus = ref<string | null>();
const items = computed(() => feature_outline(props.page.features, props.rows, open.value));
const current = computed(() => items.value.find((item) => item.row.id === focus.value) ?? items.value[0]);
const totals = computed(() => new Map(props.page.features.map((f) => [f.id, f.own_and_below])));
const has_branches = computed(() => props.page.features.some((f) => f.parent));

function summary(row: DirectionRow, branch: boolean) {
    const work = branch && row.id ? totals.value.get(row.id) : row;
    if (!work) return { label: 'Unknown', mark: '' };
    if (!branch && !row.mapped) return { label: 'Outside scope', mark: '' };
    const n = (cell: typeof work.current) => cell.changes + cell.decisions + cell.experiments + cell.verifications;
    const count = n(work.current) + n(work.prior);
    const unknown =
        work.partial || work.current.unproven_merges === null || work.prior.unproven_merges === null || row.mark === 'First unknown';
    const excluded = work.exceptions > 0 || work.current.unproven_merges || work.prior.unproven_merges;
    const mark = unknown ? '?' : excluded ? '*' : '';
    return { label: (branch ? 'Branch · ' : '') + count + (mark && ' ' + mark), mark };
}

watch(
    () => [props.page, props.selected, props.reveal],
    () => {
        reveal_features(props.page.features, [props.selected, props.reveal], open.value);
        memory.write(props.page.features, open.value);
        if (props.reveal || props.selected !== undefined) focus.value = props.reveal ?? props.selected;
    },
    { immediate: true }
);

function toggle(id: string | null) {
    if (!id) return;
    if (open.value.has(id)) {
        open.value.delete(id);
        if (props.selected && !items.value.some((item) => item.row.id === props.selected)) emit('close');
    } else open.value.add(id);
    focus.value = id;
    memory.write(props.page.features, open.value);
}
function move(event: KeyboardEvent, i: number) {
    const { row, expanded, parent } = items.value[i];
    const last = items.value.length - 1;
    let target = i;
    switch (event.key) {
        case 'ArrowUp':
            target = Math.max(0, i - 1);
            break;
        case 'ArrowDown':
            target = Math.min(last, i + 1);
            break;
        case 'Home':
            target = 0;
            break;
        case 'End':
            target = last;
            break;
        case 'ArrowRight':
            if (expanded === false) toggle(row.id);
            else if (expanded) target = i + 1;
            break;
        case 'ArrowLeft':
            if (expanded) toggle(row.id);
            else if (parent) target = items.value.findIndex((item) => item.row.id === parent);
            break;
        default:
            return;
    }
    event.preventDefault();
    void nextTick(() => tree.value?.querySelectorAll('button')[target]?.focus());
}

const summaries = computed(() => items.value.map(({ row, expanded }) => summary(row, expanded !== undefined)));
const marks = computed(() => new Set(summaries.value.map(({ mark }) => mark)));
defineExpose({ open_branches: open, toggle_branch: toggle, marks });
</script>
<template>
    <div ref="tree" role="tree" aria-label="Feature activity" class="feature-tree">
        <div
            v-for="({ row, level, position, size, expanded }, i) in items"
            :key="row.id ?? 'none'"
            role="none"
            :class="{ chosen: selected === row.id && both }"
        >
            <button
                role="treeitem"
                data-column="both"
                :aria-level="level"
                :aria-posinset="position"
                :aria-setsize="size"
                :aria-expanded="expanded"
                :aria-selected="selected === row.id"
                :aria-current="selected === row.id && both"
                :style="{ '--indent': level - 1 }"
                :tabindex="current.row === row ? 0 : -1"
                @focus="focus = row.id"
                @keydown="move($event, i)"
                @click="emit('choose', row)"
            >
                <span v-if="expanded !== undefined" class="arrow" aria-hidden="true" @click.stop="toggle(row.id)">{{
                    expanded ? '▾' : '▸'
                }}</span>
                <span v-else-if="has_branches" class="leaf" aria-hidden="true">·</span>
                <span>{{ row.name }}</span>
                <b>{{ summaries[i].label }}</b>
            </button>
        </div>
    </div>
</template>
<style scoped>
.feature-tree {
    overflow: auto;
    max-height: 55dvh;
    border: 1px solid var(--line);
    border-radius: 6px;
}
.feature-tree button {
    width: 100%;
    display: flex;
    align-items: center;
    text-align: left;
    min-height: 48px;
    padding: 2px 14px 2px calc(10px + min(38cqi, var(--indent) * 22px));
    outline-offset: -4px;
    border: 0;
    border-radius: 0;
    background: transparent;
    color: var(--rack-text);
    font:
        600 16px/1.4 system-ui,
        sans-serif;
}
.feature-tree > div + div {
    border-top: 1px solid var(--line);
}
.feature-tree button:is(:hover, :focus-visible, [aria-selected='true']) {
    background: var(--lit);
}
.feature-tree .chosen button {
    box-shadow: inset 4px 0 var(--fui-accent);
}
.arrow,
.leaf {
    display: grid;
    place-items: center;
    flex: 0 0 44px;
    min-height: 44px;
    font-size: 20px;
    color: var(--fui-accent);
}
.feature-tree b {
    margin-inline-start: auto;
    padding-inline-start: 8px;
    white-space: nowrap;
    font: 600 14px var(--fui-mono);
    color: var(--fui-accent);
}
@container (max-width:669px) {
    .feature-tree button {
        padding-inline: min(32cqi, var(--indent) * 10px) 8px;
    }
    .feature-tree b {
        white-space: normal;
        flex-shrink: 0;
        max-width: 40%;
    }
}
</style>
