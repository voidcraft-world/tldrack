<script setup lang="ts">
/** Every record beside one case, by what the operator made of it, with the way to each. */
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue';
import {
    MAP_CASE_GROUPS,
    MAP_CASE_VERDICTS,
    type MapCaseEvidence,
    type MapCaseEvidenceReply,
    type MapCaseGroup,
    type MapCaseVerdict,
} from '@tldrack/schemas/map-cases.ts';
import { MAP_LINE_MAX } from '@tldrack/schemas/project-map.ts';
import {
    case_words,
    coverage_words,
    GROUP_WORDS,
    is_map_lost,
    NEAR_WORDS,
    owner_page,
    read_case_evidence,
    reading_sender,
    STALE_WORDS,
    STATE_WORDS,
    type CasePlace,
} from './case-client.ts';
import { MapFailure } from './client.ts';
import EraseButton from './EraseButton.vue';
import { vMarker } from './marker-field.ts';

const props = defineProps<{ place: CasePlace; known_at: number | null; group: MapCaseGroup; citation?: { ref: string } }>();
const emit = defineEmits<{
    close: [];
    changed: [];
    select: [id: string];
    inspect: [source: string, event: MouseEvent];
    failed: [error: unknown];
}>();

const reply = shallowRef<MapCaseEvidenceReply>();
const notice = ref('');
const busy = ref(false);
const head = ref<HTMLElement>();
const status = ref<HTMLElement>();
/** The record that is being read, and what was typed of it so far. */
const draft = ref<{ ref: string; verdict: MapCaseVerdict | null; reason: string; conditions: string }>();
const controller = new AbortController();
const { signal } = controller;
const send = reading_sender();
const GOAL_CHANGED = 'The goal changed. Reading it again…';
const UNREAD = 'Could not read the evidence of this case.';

const groups = computed(() =>
    MAP_CASE_GROUPS.map((name) => ({ name, rows: reply.value?.evidence.filter((each) => each.group === name) ?? [] }))
);
const date = (at: number | null) => (at === null ? 'not dated' : new Date(at * 1000).toLocaleString());

function facts(row: MapCaseEvidence): Array<[string, string]> {
    const { scope, actor, standing, coverage } = row;
    const said: Array<[string, string | null | undefined | false]> = [
        ['The case asks for', reply.value?.case.conditions ?? 'no condition'],
        ['You read it as measured under', row.reading && (row.reading.conditions ?? 'not said')],
        ['Its own conditions', scope?.conditions ?? (row.kind === 'result' && row.title !== null && 'none recorded')],
        ['What came of it', row.said],
        ['Its limits', row.limits],
        ['Happened', row.title !== null && date(row.effective_at)],
        ['Last looked at', row.observed_at !== null && date(row.observed_at)],
        ['Stands as', row.state?.replaceAll('_', ' ')],
        ['From', actor && (actor.kind === 'session' ? actor.name : actor.kind)],
        ['Revision', scope?.revision],
        ['Paths', scope?.paths.join(', ')],
        ['Delivery', standing === 'stale' && 'an earlier revision than what was merged'],
        ['Source', coverage.state !== 'covered' && coverage_words(coverage)],
    ];
    return said.filter((each): each is [string, string] => !!each[1]);
}

async function read() {
    if (notice.value === UNREAD) notice.value = '';
    try {
        const found = await read_case_evidence(props.place, props.known_at, signal);
        if (!signal.aborted) reply.value = found;
    } catch (error) {
        if (signal.aborted) return;
        if (is_map_lost(error)) return emit('failed', error);
        reply.value = undefined;
        const stale = error instanceof MapFailure && error.code === 'stale_rev';
        if (!stale) notice.value = UNREAD;
        else notice.value ||= GOAL_CHANGED;
        if (stale) emit('changed');
    }
}

const gone = (row: MapCaseEvidence) => row.group === 'unavailable';
/** What may be said of a record: of one that cannot be read, no more than that an earlier reading was mistaken. */
const verdicts = (row: MapCaseEvidence) => (gone(row) ? MAP_CASE_VERDICTS.slice(-1) : MAP_CASE_VERDICTS);

function start(row: MapCaseEvidence) {
    const { ref: id, reading, scope } = row;
    notice.value = '';
    if (gone(row)) return void (draft.value = { ref: id, verdict: 'elsewhere', reason: '', conditions: '' });
    draft.value = {
        ref: id,
        verdict: reading?.verdict ?? null,
        reason: reading?.reason ?? '',
        conditions: reading ? (reading.conditions ?? '') : (scope?.conditions ?? '').replace(/\s+/g, ' ').trim().slice(0, MAP_LINE_MAX),
    };
}

async function save(row: MapCaseEvidence) {
    const said = draft.value;
    if (busy.value || !said?.verdict || !said.reason.trim()) return;
    busy.value = true;
    const if_read = row.reading?.rev ?? 0;
    const kept = { verdict: said.verdict, reason: said.reason.trim(), conditions: said.conditions.trim() || null };
    try {
        await send(props.place, { ref: row.ref, if_read, ...kept }, signal);
        if (signal.aborted) return;
        draft.value = undefined;
        notice.value = 'Reading saved.';
        emit('changed');
        await read();
    } catch (error) {
        if (signal.aborted) return;
        if (is_map_lost(error)) return emit('failed', error);
        const code = error instanceof MapFailure ? error.code : null;
        if (code === 'stale_rev') {
            notice.value = 'Changed elsewhere. Your words are kept: check what there is now, then save again.';
            emit('changed');
            await read();
        } else if (code === 'full') notice.value = 'This case, or the project, has all the readings that it may have.';
        else if (error instanceof MapFailure && error.erased) notice.value = error.erased;
        else if (code && code !== 'fault') notice.value = 'This record cannot be read against the case now.';
        else notice.value = 'Unconfirmed. Save again to repeat the same press.';
    } finally {
        busy.value = false;
        await nextTick();
        status.value?.focus();
    }
}

/** Escape leaves the reading that is being written, and then the case. */
function leave() {
    if (!draft.value) return emit('close');
    draft.value = undefined;
    head.value?.focus();
}

async function show(group: MapCaseGroup) {
    await nextTick();
    const record = props.citation && head.value?.querySelector<HTMLElement>(`[data-ref="${props.citation.ref}"]`);
    const at = record ?? head.value?.querySelector<HTMLElement>(`[data-group="${group}"]`) ?? head.value;
    at?.focus();
    at?.scrollIntoView?.({ block: 'nearest' });
}

onMounted(async () => {
    await read();
    await show(props.group);
});
watch([() => props.group, () => props.citation], ([group]) => show(group));
// The goal is at another revision: what was typed stays, and is said of the case as it reads now.
watch(
    () => props.place.goal_rev,
    () => {
        if (notice.value === GOAL_CHANGED) notice.value = '';
        void read();
    }
);
onUnmounted(() => controller.abort());
</script>

<template>
    <section ref="head" class="evidence" aria-label="Evidence of the case" tabindex="-1" @keydown.esc.stop="leave">
        <div class="bar">
            <h3>{{ reply ? case_words(reply.case) : 'Case' }}</h3>
            <button @click="emit('close')">Back to the table</button>
        </div>
        <p ref="status" role="status" tabindex="-1">{{ notice || (reply ? '' : 'Reading the evidence…') }}</p>
        <button v-if="notice === UNREAD" @click="read">Try again</button>
        <template v-if="reply">
            <p>
                <strong>{{ STATE_WORDS[reply.case.state] }}</strong>
                <template v-if="reply.case.excluded"> · left out of this goal: {{ reply.case.excluded }}</template>
                <template v-if="reply.case.conflicting"> · you read one record for it and one against it</template>
            </p>
            <EraseButton
                :project="place.project"
                :item="{ id: place.case }"
                :related="
                    reply.evidence.flatMap((row) =>
                        row.reading ? [{ ...row.reading, id: place.case, caption: row.title ?? row.ref }] : []
                    )
                "
            />
            <div v-for="{ name, rows } in groups" :key="name">
                <h4 :data-group="name" tabindex="-1">{{ GROUP_WORDS[name] }} · {{ reply.case.counts[name] }}</h4>
                <p v-if="!rows.length" class="quiet">None.</p>
                <article v-for="row in rows" :key="row.ref" :data-ref="row.ref" tabindex="-1">
                    <strong>{{ row.kind }}</strong>
                    <h5>{{ row.title ?? 'Cannot be shown now · ' + row.ref }}</h5>
                    <template v-if="row.reading">
                        <p>
                            <b>{{ GROUP_WORDS[row.reading.verdict] }}</b> · {{ row.reading.reason }}
                            <small>Read {{ date(row.reading.at) }}</small>
                        </p>
                        <p v-for="why in row.reading.stale" :key="why" class="stale">
                            Stale · {{ STALE_WORDS[why] }}
                            <template v-if="why === 'case'">It said: {{ case_words(row.reading.case) }}</template>
                        </p>
                    </template>
                    <p v-else>
                        Nobody has said whether it covers this case. It is here because
                        {{ row.near.map((why) => NEAR_WORDS[why]).join(', and ') }}.
                    </p>
                    <dl>
                        <template v-for="[fact, words] in facts(row)" :key="fact">
                            <dt>{{ fact }}</dt>
                            <dd>{{ words }}</dd>
                        </template>
                    </dl>
                    <div class="controls">
                        <button v-if="row.kind === 'result' && (row.title !== null || row.source)" @click="emit('select', row.ref)">
                            Open result
                        </button>
                        <button v-if="row.source" @click="emit('inspect', row.source, $event)">Inspect source</button>
                        <a v-if="row.title !== null && owner_page(row)" :href="owner_page(row)!">Open {{ row.kind }}</a>
                        <a v-if="row.link" :href="row.link" target="_blank" rel="noreferrer">Open pull request</a>
                        <template v-if="known_at === null && draft?.ref !== row.ref">
                            <button v-if="row.reading || !gone(row)" :disabled="busy" @click="start(row)">
                                {{ gone(row) ? 'Take back' : row.reading ? 'Change reading' : 'Read against this case' }}
                            </button>
                        </template>
                    </div>
                    <form v-if="draft?.ref === row.ref && known_at === null" @submit.prevent="save(row)">
                        <fieldset :disabled="busy">
                            <legend>What does it say of this case?</legend>
                            <label v-for="verdict in verdicts(row)" :key="verdict" class="choice">
                                <input v-model="draft.verdict" type="radio" name="verdict" :value="verdict" required />{{
                                    GROUP_WORDS[verdict]
                                }}
                            </label>
                            <label>Why<input class="map-field" v-model="draft.reason" v-marker :maxlength="MAP_LINE_MAX" required /></label>
                            <label v-if="!gone(row)"
                                >Measured under<input class="map-field" v-model="draft.conditions" v-marker :maxlength="MAP_LINE_MAX"
                            /></label>
                            <div class="controls">
                                <button type="submit">Save reading</button>
                                <button type="button" @click="draft = undefined">Cancel</button>
                            </div>
                        </fieldset>
                    </form>
                </article>
            </div>
            <p v-if="reply.more">{{ reply.more }} more near this case are not shown.</p>
        </template>
    </section>
</template>

<style scoped>
.evidence {
    margin-top: 14px;
    border-top: 3px solid var(--fui-accent);
    padding-top: 10px;
}
.bar,
.controls {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
}
h3 {
    margin: 0 auto 0 0;
}
h4,
h5 {
    margin: 12px 0 4px;
    font-size: 16px;
}
h4 {
    scroll-margin-top: 120px;
}
h5 {
    margin-top: 2px;
}
.quiet,
dt,
small {
    color: var(--rack-muted);
}
small {
    display: block;
}
article {
    margin-block: 10px;
    border-inline-start: 3px solid var(--rack-muted);
    padding: 4px 12px;
}
article > strong {
    font: 700 14px var(--fui-mono);
    text-transform: uppercase;
}
.stale {
    font-weight: 700;
}
dl {
    display: grid;
    grid-template-columns: minmax(8rem, 14rem) 1fr;
    gap: 2px 12px;
    margin: 8px 0;
}
dd {
    margin: 0;
    min-width: 0;
    white-space: pre-wrap;
}
a {
    display: inline-flex;
    align-items: center;
    min-height: 44px;
    color: var(--fui-accent);
}
.controls button {
    min-height: 44px;
}
fieldset {
    display: grid;
    gap: 8px;
    margin: 10px 0;
    border: 1px solid var(--line);
}
label {
    display: grid;
    gap: 4px;
}
.choice {
    display: flex;
    align-items: center;
    gap: 8px;
    min-height: 44px;
}
.map-field {
    min-height: 44px;
}
@container (max-width: 669px) {
    dl {
        grid-template-columns: 1fr;
    }
    dd {
        margin-bottom: 6px;
    }
}
</style>
