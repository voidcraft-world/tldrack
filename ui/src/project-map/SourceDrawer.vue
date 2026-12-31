<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import type { MapRecord, SourceRef } from '@tldrack/schemas/project-map.ts';
import { DECISIONS_PAGE, PLANS_PAGE } from '../config/pages.ts';
import { read_source, revision_status } from './selection.ts';

const props = defineProps<{ project: string; id: string; cited?: SourceRef; record: MapRecord | null }>();
const emit = defineEmits<{ close: []; checked: [source: SourceRef]; failed: [error: unknown] }>();
const dialog = ref<HTMLDialogElement>();
const pending = new AbortController();
const reply = shallowRef<Awaited<ReturnType<typeof read_source>>>();
const current = computed(() => reply.value?.source);
const cited = computed(() => props.cited ?? current.value);

const owner = computed(() => {
    const source = current.value;
    if (!source || ['missing', 'unavailable'].includes(source.coverage.state)) return null;
    if (source.locator.kind === 'plan_step') return { href: PLANS_PAGE, label: 'Open plans' };
    if (source.locator.kind === 'decision') return { href: DECISIONS_PAGE, label: 'Open decisions' };
    const proof = props.record?.kind === 'result' ? props.record.proof : null;
    if (source.locator.kind === 'merge' && proof?.kind === 'merge' && proof.head === source.revision && proof.pr && URL.canParse(proof.pr))
        return { href: proof.pr, label: 'Open pull request · ' + new URL(proof.pr).host };
    return null;
});

onMounted(async () => {
    dialog.value?.showModal();
    try {
        const result = await read_source(props.project, props.id, props.cited, pending.signal);
        if (pending.signal.aborted) return;
        reply.value = result;
        emit('checked', result.source);
    } catch (error) {
        if (!pending.signal.aborted) emit('failed', error);
    }
});
onUnmounted(() => pending.abort());
</script>

<template>
    <dialog ref="dialog" aria-labelledby="source-heading" @cancel.prevent="$emit('close')" @keydown.esc.stop>
        <button autofocus @click="$emit('close')">← Back to {{ record ? 'result' : 'runs' }} · Esc</button>
        <h2 id="source-heading">Source</h2>
        <p v-if="!current || !cited" role="status">Checking source…</p>
        <template v-else>
            <strong>{{ current.locator.kind.replace('_', ' ') }} · {{ current.title }}</strong>
            <p>{{ Object.values(current.locator).slice(1).join(' · ') }}</p>
            <p>{{ revision_status(cited, current) }}</p>
            <div class="versions">
                <div>
                    Cited revision <code>{{ cited.revision ?? 'Unknown' }}</code> Observed
                    {{ new Date(cited.observed_at * 1000).toLocaleString() }}
                </div>
                <div>
                    Latest revision <code>{{ current.latest ?? 'Unknown' }}</code> Observed
                    {{ new Date(current.observed_at * 1000).toLocaleString() }}
                </div>
            </div>
            <p v-if="current.revision !== cited.revision">Source now cites {{ current.revision ?? 'an unknown revision' }}</p>
            <p v-if="current.effective_at !== null">Effective {{ new Date(current.effective_at * 1000).toLocaleString() }}</p>
            <a v-if="owner" :href="owner.href" target="_blank" rel="noopener noreferrer">{{ owner.label }} ↗</a>
            <slot name="actions" :source="current" :record="record" />
            <template v-if="reply?.excerpt">
                <h3>Current excerpt{{ reply.excerpt.cut ? ' · truncated' : '' }}</h3>
                <pre>{{ reply.excerpt.text }}</pre>
            </template>
            <p v-else>No excerpt available.</p>
        </template>
    </dialog>
</template>

<style scoped>
dialog {
    color: var(--rack-text);
    background: var(--rack-surface);
    border: 1px solid var(--line);
    width: min(44rem, 96vw);
    max-height: 94dvh;
    padding: 18px;
    box-sizing: border-box;
    user-select: text;
    overscroll-behavior: contain;
}
dialog::backdrop {
    background: rgb(0 0 0 / 55%);
}
dialog button {
    position: sticky;
    top: 0;
}
.versions {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 16em), 1fr));
    gap: 8px;
    margin: 12px 0;
}
.versions > div,
pre {
    background: var(--rack-base);
    padding: 12px;
}
pre,
code {
    font: 14px/1.6 var(--fui-mono);
    white-space: pre-wrap;
    user-select: text;
}
code {
    display: block;
}
a {
    color: var(--fui-accent);
}
</style>
