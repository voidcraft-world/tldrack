<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, shallowRef } from 'vue';
import {
    MAP_LINE_MAX,
    MAP_TEXT_MAX,
    map_idea_next,
    map_idea_reasoned,
    type Idea,
    type MapIdeaDecision,
} from '@tldrack/schemas/project-map.ts';
import { new_press } from '../utils/new-press.ts';
import { FINDINGS_PAGE } from '../config/pages.ts';
import { idea_hash } from './address.ts';
import { map_call, MapFailure } from './client.ts';
import { use_idea_drafts, type Draft, type IdeaAction, type IdeaPress } from './idea-drafts.ts';
import EraseButton from './EraseButton.vue';
import { vMarker } from './marker-field.ts';

/** `about` names what a pin starts from, so that two starts from one source keep their own drafts. `suggestion` fills the form, and
 *  only Save sends it. */
const props = defineProps<{
    project: string;
    idea?: Idea;
    origin?: string;
    result?: string;
    review?: boolean;
    about?: string;
    suggestion?: Draft['fields'];
}>();
const emit = defineEmits<{ refresh: []; pinned: []; failed: [error: unknown] }>();
const labels: Record<IdeaAction, string> = {
    pin: props.about === 'next' ? 'Draft as idea' : 'Pin idea',
    edit: 'Edit',
    accept: 'Accept draft',
    park: 'Park',
    decline: 'Decline',
    settle: 'Settle',
    reopen: 'Reopen',
};
const decisions = ['accept', 'park', 'decline', 'settle', 'reopen'] as const satisfies readonly MapIdeaDecision[];
const actions = computed(() => {
    const idea = props.idea;
    return idea ? ['edit' as const, ...decisions.filter((act) => map_idea_next(idea.state, act))] : ['pin' as const];
});
const drafts = use_idea_drafts();
const key = [props.project, props.idea?.id, props.origin, props.result, props.about].join('/');
const draft = computed(() => drafts.get(key));
const changed = computed(() => draft.value && !draft.value.sent && draft.value.rev !== props.idea?.rev);
const editing = computed(() => draft.value?.action === 'pin' || draft.value?.action === 'edit');
const deciding = computed(() => decisions.some((act) => act === draft.value?.action && map_idea_reasoned(act)));
const pending = new AbortController();
const busy = ref(false);
const message = ref('');
const pinned = ref('');
const panel = ref<HTMLElement>();
const link = computed(() => FINDINGS_PAGE + idea_hash(props.project, props.idea?.id ?? pinned.value));

function focus(selector: string) {
    void nextTick(() => panel.value?.querySelector<HTMLElement>(selector)?.focus());
}
function start(action: IdeaAction) {
    message.value = '';
    drafts.set(key, { action, rev: props.idea?.rev, fields: action === 'pin' ? { ...props.suggestion } : {} });
    focus('input,textarea,button[type=submit]');
}
function cancel() {
    if (busy.value) return;
    const action = draft.value?.action;
    drafts.delete(key);
    message.value = '';
    focus(`[data-action="${action}"]`);
}

function request({ action, fields, rev }: Draft): IdeaPress | null {
    const common = { project: props.project, press: new_press() };
    if (action === 'pin') {
        if (!props.origin) return null;
        return {
            ...common,
            op: 'pin',
            origin: props.origin,
            evidence: props.result ? [props.result] : [],
            title: fields.title ?? '',
            detail: fields.detail || null,
            test: fields.test || null,
            owner: fields.owner || null,
            revisit: fields.revisit || null,
            scope: null,
        };
    }
    if (!props.idea || rev === undefined) return null;
    const target = { ...common, idea: props.idea.id, if_rev: rev };
    if (action === 'edit') {
        const changes = Object.fromEntries(Object.entries(fields).map(([name, value]) => [name, value || null]));
        return { ...target, op: 'edit', changes };
    }
    return {
        ...target,
        op: 'decide',
        decision: action,
        reason: fields.reason || null,
        evidence: [],
        scope: action === 'settle' ? { paths: [], revision: null, conditions: fields.holds ?? '' } : null,
        revisit: map_idea_reasoned(action) ? (fields.revisit ?? props.idea.revisit) || null : null,
    };
}

function lost(error: unknown) {
    if (!(error instanceof MapFailure) || !['unknown_project', 'unknown_ref', 'off', 'unplaced', 'unsupported'].includes(error.code))
        return false;
    emit('failed', error);
    return true;
}

async function save() {
    const form = draft.value;
    if (!form || changed.value || busy.value) return;
    const body = form.sent ?? request(form);
    if (!body) {
        emit('failed', new MapFailure('unknown_ref'));
        return;
    }
    form.sent = body;
    busy.value = true;
    message.value = '';
    const { signal } = pending;
    try {
        const reply = await map_call(body, signal);
        if (signal.aborted) return;
        const idea = reply.idea;
        if (idea.project !== body.project || (body.op === 'pin' ? idea.origin !== body.origin : idea.id !== body.idea))
            throw new MapFailure('fault');
        drafts.delete(key);
        if (body.op === 'pin') {
            pinned.value = idea.id;
            emit('pinned');
            focus('a');
        } else emit('refresh');
    } catch (error) {
        if (signal.aborted || lost(error)) return;
        if (error instanceof MapFailure && error.code !== 'fault') {
            delete form.sent;
            if (error.code === 'stale_rev') {
                emit('refresh');
                return;
            }
            message.value =
                error.code === 'invalid'
                    ? (error.erased ?? 'Check the fields and make at least one change.')
                    : 'Save refused · ' + error.code.replaceAll('_', ' ');
        } else message.value = 'Save unconfirmed. Retry sends the same request once more.';
    } finally {
        busy.value = false;
    }
}

const versions = shallowRef<Idea[]>([]);
const before = ref<number>();
const reading = ref(false);
const history_error = ref(false);
async function history_page() {
    const { idea, project } = props;
    if (!idea || reading.value) return;
    reading.value = true;
    history_error.value = false;
    try {
        const page = await map_call({ op: 'history', project, record: idea.id, before: before.value }, pending.signal);
        if (pending.signal.aborted) return;
        const records = page.records.filter((r): r is Idea => r.kind === 'idea' && r.id === idea.id);
        if (
            page.project.id !== project ||
            !records.length ||
            records.length !== page.records.length ||
            (before.value !== undefined && records[0].rev >= before.value)
        )
            throw new MapFailure('fault');
        versions.value = [...versions.value, ...records];
        before.value = page.next_before ?? undefined;
    } catch (error) {
        if (!pending.signal.aborted && !lost(error)) history_error.value = true;
    } finally {
        reading.value = false;
    }
}
onUnmounted(() => pending.abort());
</script>

<template>
    <div ref="panel" class="idea-actions">
        <a v-if="pinned" :href="link">Pinned · Open in IDEAS →</a>
        <form v-else-if="draft" @submit.prevent="save" @keydown.stop @keydown.esc.prevent="cancel">
            <strong>{{ labels[draft.action] }}{{ idea ? ' · r' + draft.rev : '' }}</strong>
            <fieldset :disabled="busy || !!draft.sent">
                <template v-if="editing">
                    <label v-for="name in ['title', 'detail', 'test', 'owner'] as const" :key="name">
                        {{ { title: 'Question', detail: 'Details', test: 'How to check', owner: 'Owner' }[name] }}
                        <input
                            v-if="name === 'title' || name === 'owner'"
                            :required="name === 'title'"
                            :maxlength="MAP_LINE_MAX"
                            v-marker
                            :value="draft.fields[name] ?? idea?.[name] ?? ''"
                            @input="draft.fields[name] = ($event.target as HTMLInputElement).value"
                        />
                        <textarea
                            v-else
                            :maxlength="MAP_TEXT_MAX"
                            v-marker
                            :value="draft.fields[name] ?? idea?.[name] ?? ''"
                            @input="draft.fields[name] = ($event.target as HTMLTextAreaElement).value"
                        />
                    </label>
                </template>
                <label v-if="!editing"
                    >Reason{{ deciding ? '' : ' (optional)'
                    }}<textarea v-model="draft.fields.reason" :required="deciding" :maxlength="MAP_TEXT_MAX" />
                </label>
                <label v-if="draft.action === 'settle'"
                    >Where it holds<textarea v-model="draft.fields.holds" required :maxlength="MAP_TEXT_MAX" />
                </label>
                <label v-if="editing || deciding"
                    >Revisit when
                    <textarea
                        :required="draft.action === 'park'"
                        :maxlength="MAP_TEXT_MAX"
                        v-marker
                        :value="draft.fields.revisit ?? idea?.revisit ?? ''"
                        @input="draft.fields.revisit = ($event.target as HTMLTextAreaElement).value"
                    />
                </label>
            </fieldset>
            <p v-if="changed" role="alert">Changed elsewhere. Review the current revision above. Your unsaved input is still here.</p>
            <p v-if="message || (draft.sent && !busy)" role="alert">
                {{ message || 'Save unconfirmed. Retry to check the original press.' }}
            </p>
            <div class="buttons">
                <button v-if="changed && actions.some((a) => a === draft?.action)" type="button" @click="draft.rev = idea?.rev">
                    Review against r{{ idea?.rev }}
                </button>
                <button v-else type="submit" :disabled="busy || changed">{{ busy ? 'Saving…' : draft.sent ? 'Retry' : 'Save' }}</button>
                <button type="button" :disabled="busy" @click="cancel">Cancel</button>
            </div>
        </form>
        <div v-else class="buttons">
            <button v-for="action in actions" :key="action" :data-action="action" @click="start(action)">{{ labels[action] }}</button>
            <a v-if="idea && !review" :href="link">Open in IDEAS →</a>
        </div>
        <details
            v-if="idea"
            class="lessons__fold"
            @toggle="($event.target as HTMLDetailsElement).open && !versions.length && history_page()"
        >
            <summary>History</summary>
            <EraseButton v-if="idea && versions.length" :project="project" :item="{ id: idea.id }" :related="versions" />
            <ol>
                <li v-for="version in versions" :key="version.rev">
                    <strong
                        >r{{ version.rev }} · {{ version.state }} ·
                        {{ version.actor.kind === 'session' ? version.actor.name : version.actor.kind }}</strong
                    >
                    <p>{{ new Date(version.observed_at * 1000).toLocaleString() }} · {{ version.title }}</p>
                    <p v-if="version.detail">{{ version.detail }}</p>
                    <p v-if="version.test">Check · {{ version.test }}</p>
                    <p v-if="version.owner">Owner · {{ version.owner }}</p>
                    <p v-if="version.scope">
                        Scope · {{ [...version.scope.paths, version.scope.conditions, version.scope.revision].filter(Boolean).join(' · ') }}
                    </p>
                    <p v-if="version.reason">Reason · {{ version.reason }}</p>
                    <p v-if="version.revisit">Revisit when · {{ version.revisit }}</p>
                </li>
            </ol>
            <p v-if="reading" role="status">Reading history…</p>
            <button v-else-if="history_error || before" @click="history_page">
                {{ history_error ? 'Retry history' : 'Older revisions' }}
            </button>
        </details>
    </div>
</template>

<style scoped>
.idea-actions {
    margin: 12px 0;
    overflow-wrap: anywhere;
    white-space: normal;
}
.buttons {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
}
fieldset {
    margin: 0;
    padding: 0;
    min-width: 0;
    border: none;
}
label {
    display: grid;
    gap: 4px;
    margin: 10px 0;
}
input,
textarea,
button {
    box-sizing: border-box;
    min-width: 0;
    min-height: 44px;
    padding: 8px 12px;
    border: 1px solid var(--rack-muted);
    border-radius: 4px;
    background: var(--rack-base);
    color: inherit;
    font: inherit;
}
textarea {
    resize: vertical;
    min-height: 5em;
}
button,
summary {
    cursor: pointer;
}
button:disabled {
    opacity: 0.6;
}
button[type='submit'] {
    font-weight: 700;
    color: var(--fui-accent);
}
details {
    margin-top: 14px;
    border-top: 1px solid var(--rack-muted);
}
summary {
    padding: 12px 0;
    font-weight: 600;
}
li {
    padding: 8px 0;
}
li p {
    white-space: pre-wrap;
    margin: 4px 0;
}
a {
    color: var(--fui-accent);
}
</style>
