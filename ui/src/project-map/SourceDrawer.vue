<script setup lang="ts">
import { computed, defineAsyncComponent, h, nextTick, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import type { TimelineReply } from '@tldrack/schemas/map-timeline.ts';
import type { MapRecord, SourceRef } from '@tldrack/schemas/project-map.ts';
import { DECISIONS_PAGE, PLANS_PAGE } from '../config/pages.ts';
import { is_local_access_blocked } from '../engine/terminal/local-network-gate.ts';
import IdeaActions from './IdeaActions.vue';
import { MapFailure } from './client.ts';
import { read_source, revision_status } from './evidence.ts';
import EraseButton from './EraseButton.vue';

const TurnWords = defineAsyncComponent(() => import('./TurnWords.vue'));

const props = defineProps<{
    reading?: boolean;
    dated?: TimelineReply;
    result?: string;
    project: string;
    id: string;
    cited?: SourceRef;
    record: MapRecord | null;
}>();
const emit = defineEmits<{ pinned: []; close: []; checked: [source: SourceRef]; access_lost: [error: unknown] }>();
const dialog = ref<HTMLDialogElement>();
const back = ref<HTMLButtonElement>();
const failure = ref('');
/** The message of a turn that a pin comes from. The pin names its place and leaves its words where they are. */
const message = ref<number | null>(null);
const pending = new AbortController();
const reply = shallowRef<Awaited<ReturnType<typeof read_source>>>();
const current = computed(() => reply.value?.source);
const cited = computed(() => props.cited ?? current.value);

const Excerpt = () => {
    const excerpt = reply.value?.excerpt;
    if (excerpt) return h('div', [h('h3', 'Current excerpt' + (excerpt.cut ? ' · truncated' : '')), h('pre', excerpt.text)]);
    return current.value?.locator.kind === 'turn' ? null : h('p', 'No excerpt available.');
};

const dated_event = computed(() => props.dated?.events.find((event) => event.record === props.dated?.selection.ref));
const file = computed(() => dated_event.value?.files.find((item) => item.id === props.dated?.selection.file));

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
        if (props.dated) {
            const revision = props.cited?.revision;
            if (!revision || result.source.revision !== revision || result.source.latest !== revision || !result.excerpt) {
                failure.value = 'The cited report is no longer available at this revision.';
                return;
            }
        }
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

// The pin stands above a list that can be long.
async function choose_message(seq: number): Promise<void> {
    message.value = seq;
    await nextTick();
    dialog.value?.querySelector<HTMLElement>('.idea-actions :is([data-action=pin], input)')?.focus();
}

function retry(): void {
    if (!failure.value) return;
    back.value?.focus();
    void check_source();
}

onMounted(() => {
    dialog.value?.showModal();
    if (!props.dated || props.cited?.locator.kind === 'report') void check_source();
});
onUnmounted(() => pending.abort());
</script>

<template>
    <dialog ref="dialog" aria-labelledby="source-heading" @cancel.prevent="$emit('close')" @keydown.esc.stop>
        <button ref="back" autofocus @click="$emit('close')">
            ← Back to {{ dated ? (cited ? 'tree' : 'timeline') : record ? 'result' : reading ? 'recap' : 'runs' }} · Esc
        </button>
        <h2 id="source-heading">{{ dated ? (file?.path ?? cited?.title ?? dated_event?.source.title ?? 'Dated source') : 'Source' }}</h2>
        <template v-if="dated">
            <p v-if="file?.symbol">Symbol · {{ file.symbol }}</p>
            <p v-if="cited">{{ Object.values(cited.locator).join(' · ') }}</p>
            <p>
                Revision <code>{{ (cited ? cited.revision : dated_event?.revision) ?? 'Unknown' }}</code>
            </p>
            <p v-if="dated.selection.cutoff !== null">Through {{ new Date(dated.selection.cutoff * 1000).toLocaleString() }}</p>
            <template v-if="dated.excerpt">
                <p>File at merge{{ dated.excerpt.cut ? ' · truncated' : '' }}</p>
                <pre>{{ dated.excerpt.text }}</pre>
            </template>
            <p v-else-if="file">Historical file unavailable. Use the path and revision above to locate it.</p>
            <template v-else-if="!cited && dated_event">
                <p>{{ Object.values(dated_event.source.locator).join(' · ') }} · {{ dated_event.source.state }}</p>
                <p>{{ dated_event.detail ?? 'No answer recorded.' }}</p>
            </template>
            <template v-else-if="cited?.locator.kind === 'report'">
                <p v-if="failure" role="alert">{{ failure }}</p>
                <p v-else-if="!reply" role="status">Checking report revision…</p>
                <pre v-else-if="reply.excerpt">{{ reply.excerpt.text }}{{ reply.excerpt.cut ? '…' : '' }}</pre>
            </template>
            <p v-else>Only the dated citation is shown here.</p>
        </template>
        <div v-else-if="failure">
            <p role="alert">{{ failure }}</p>
            <button @click="retry">Retry</button>
        </div>
        <p v-else-if="!current || !cited" role="status">Checking source…</p>
        <template v-else>
            <strong v-if="reading">{{
                current.locator.kind === 'report' ? 'Saved report' : current.locator.kind.replace('_', ' ')
            }}</strong>
            <strong v-else>{{ current.locator.kind.replace('_', ' ') }} · {{ current.title }}</strong>
            <p v-if="reading">{{ Object.values(current.locator).slice(1).join(' · ') }}</p>
            <p>{{ revision_status(cited, current) }}</p>
            <p v-if="!reading && current.abandoned">
                Set aside by the lead
                {{ current.abandoned.at === null ? '' : new Date(current.abandoned.at * 1000).toLocaleString() }} · Reason ·
                {{ current.abandoned.reason ?? 'None recorded' }}
            </p>
            <Excerpt v-if="!reading" />
            <EraseButton v-if="!reading" :project="project" :item="current" />
            <p v-if="!reading">{{ Object.values(current.locator).slice(1).join(' · ') }}</p>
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
            <a v-if="owner && !reading" :href="owner.href" target="_blank" rel="noopener noreferrer">{{ owner.label }} ↗</a>
            <IdeaActions
                v-if="!reading && !['missing', 'unavailable'].includes(current.coverage.state)"
                :key="message ?? undefined"
                :project="project"
                :origin="current.id"
                :about="message === null ? undefined : 'message-' + message"
                :suggestion="message === null ? undefined : { detail: `From message ${message} of this turn.` }"
                :result="result"
                @pinned="emit('pinned')"
                @failed="emit('access_lost', $event)"
            />
            <TurnWords
                v-if="current.locator.kind === 'turn'"
                :project="project"
                :source="current.id"
                :chosen="message"
                @choose="choose_message"
            />
            <slot v-if="!reading" name="actions" :source="current" :record="record" />
            <Excerpt v-if="reading" />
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
dialog :deep(pre) {
    background: var(--rack-base);
    padding: 12px;
}
dialog :deep(pre),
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
