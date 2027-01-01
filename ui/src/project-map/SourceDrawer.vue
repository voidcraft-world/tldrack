<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import type { MapRecord, SourceRef } from '@tldrack/schemas/project-map.ts';
import { DECISIONS_PAGE, PLANS_PAGE } from '../config/pages.ts';
import { is_local_access_blocked } from '../engine/terminal/local-network-gate.ts';
import IdeaActions from './IdeaActions.vue';
import { MapFailure } from './client.ts';
import { read_source, revision_status } from './evidence.ts';

const props = defineProps<{ result?: string; project: string; id: string; cited?: SourceRef; record: MapRecord | null }>();
const emit = defineEmits<{ pinned: []; close: []; checked: [source: SourceRef]; access_lost: [error: unknown] }>();
const dialog = ref<HTMLDialogElement>();
const back = ref<HTMLButtonElement>();
const failure = ref('');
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

async function check_source(): Promise<void> {
    failure.value = '';
    try {
        const result = await read_source(props.project, props.id, props.cited, pending.signal);
        if (pending.signal.aborted) return;
        reply.value = result;
        emit('checked', result.source);
    } catch (error) {
        if (pending.signal.aborted) return;
        if (
            is_local_access_blocked(error) ||
            (error instanceof MapFailure && ['off', 'unsupported', 'unknown_project', 'unplaced', 'no_session'].includes(error.code))
        ) {
            emit('access_lost', error);
            return;
        }
        if (error instanceof MapFailure)
            failure.value =
                error.code === 'unknown_ref' ? 'The cited source could not be found.' : 'The bridge could not show this source.';
        else
            failure.value =
                error instanceof DOMException && error.name === 'TimeoutError'
                    ? 'The source request timed out.'
                    : 'Could not reach the bridge to read this source.';
    }
}

function retry(): void {
    if (!failure.value) return;
    back.value?.focus();
    void check_source();
}

onMounted(() => {
    dialog.value?.showModal();
    void check_source();
});
onUnmounted(() => pending.abort());
</script>

<template>
    <dialog ref="dialog" aria-labelledby="source-heading" @cancel.prevent="$emit('close')" @keydown.esc.stop>
        <button ref="back" autofocus @click="$emit('close')">← Back to {{ record ? 'result' : 'runs' }} · Esc</button>
        <h2 id="source-heading">Source</h2>
        <div v-if="failure">
            <p role="alert">{{ failure }}</p>
            <button @click="retry">Retry</button>
        </div>
        <p v-else-if="!current || !cited" role="status">Checking source…</p>
        <template v-else>
            <strong>{{ current.locator.kind.replace('_', ' ') }} · {{ current.title }}</strong>
            <p>{{ Object.values(current.locator).slice(1).join(' · ') }}</p>
            <p>{{ revision_status(cited, current) }}</p>
            <p v-if="current.abandoned">
                Set aside by the lead
                {{ current.abandoned.at === null ? '' : new Date(current.abandoned.at * 1000).toLocaleString() }} · Reason ·
                {{ current.abandoned.reason ?? 'None recorded' }}
            </p>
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
            <IdeaActions
                v-if="!['missing', 'unavailable'].includes(current.coverage.state)"
                :project="project"
                :origin="current.id"
                :result="result"
                @pinned="emit('pinned')"
                @failed="emit('access_lost', $event)"
            />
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
dialog > button {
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
