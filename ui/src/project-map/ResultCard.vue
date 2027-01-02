<script setup lang="ts">
import { computed } from 'vue';
import type { MapRecord, MapSelectReply, SourceRef } from '@tldrack/schemas/project-map.ts';
import { next_as_idea } from './card-client.ts';
import { revision_status, select_result, stale_source } from './evidence.ts';
import IdeaActions from './IdeaActions.vue';
import SessionSource from './SessionSource.vue';
import EraseButton from './EraseButton.vue';

const props = defineProps<{
    reading?: boolean;
    record: MapRecord;
    page: MapSelectReply;
    records?: MapRecord[];
    checked: ReadonlyMap<string, SourceRef>;
}>();
defineEmits<{ inspect: [source: SourceRef, event: MouseEvent]; select: [id: string]; refresh: []; failed: [error: unknown] }>();
const card = computed(() => {
    const details = select_result(props.record, props.page, props.records);
    if (!props.reading) return details;
    return { conflicts: [], next: [], sources: details.sources.filter(({ source }) => source?.locator.kind === 'report') };
});
const proof = computed(() => (props.record.kind === 'result' ? props.record.proof : null));

function can_open(source: SourceRef): boolean {
    const current = props.checked.get(source.id) ?? source;
    return source.locator.kind !== 'report' || !['missing', 'unavailable'].includes(current.coverage.state);
}

const report = computed(() => {
    const result = props.record;
    if (result.kind !== 'result') return undefined;
    const { proof } = result;
    // A removed report leaves a claim with the report as its first citation (run_sources.py).
    const source = card.value.sources.find(({ source, id }) => {
        if (source?.locator.kind !== 'report') return false;
        if (proof.kind === 'report') return source.revision === proof.digest;
        return proof.kind === 'claim' && id === result.evidence[0] && !can_open(source);
    })?.source;
    if (!source && proof.kind !== 'report') return undefined;
    const fields = [
        !result.outcome && 'outcome',
        !result.card && 'method',
        !result.limits && 'limits',
        !result.card && !card.value.next.length && 'next question',
    ];
    const missing = fields.filter(Boolean);
    return { source, empty: missing.length === fields.length, missing: missing.join(', ') };
});
const citations = computed(() => card.value.sources.filter(({ id }) => id !== report.value?.source?.id));
const stale = computed(() => card.value.sources.some(({ source, id }) => source && stale_source(source, props.checked.get(id))));
// A view of the past shows what was known then. Only the present one is checked again, and only from there is anything drafted.
const live = computed(() => !props.reading && props.page.selection.known_at === null);
// The turn that wrote a card is its first evidence.
const turn = computed(() => (props.record.kind === 'result' && props.record.card ? props.record.evidence[0] : undefined));
const pinned = computed(() => props.page.records.filter((item) => item.kind === 'idea' && item.origin === turn.value));
const plan_area = computed(() => props.page.coverage.find(({ kind }) => kind === 'plan_step'));
</script>

<template>
    <article>
        <strong v-if="proof">{{ { report: 'Saved report', merge: 'Verified merge', claim: 'Unverified claim' }[proof.kind] }}</strong>
        <strong v-else-if="record.kind !== 'result'">{{ record.kind }} · {{ record.state }}</strong>
        <h2>{{ record.title }}</h2>
        <div v-if="record.kind === 'result'">
            <SessionSource
                v-if="record.card && live"
                :key="record.id + record.rev"
                :record="record"
                @inspect="(source, event) => $emit('inspect', source, event)"
                @select="$emit('select', $event)"
                @refresh="$emit('refresh')"
                @failed="$emit('failed', $event)"
            />
            <p v-else-if="record.card">Turn card · {{ record.card.standing }}{{ reading ? '' : ' at that time' }}</p>
            <p v-if="stale" class="conflict">Stale evidence · check the changed source before relying on this result.</p>
            <div v-if="report" class="citation">
                <span v-if="!report.empty && report.missing">Not recorded on this card · {{ report.missing }}</span>
                <template v-if="report.source && can_open(report.source)">
                    <span v-if="report.empty">The result is in the saved report.</span>
                    <button @click="$emit('inspect', report.source, $event)">Open report</button>
                </template>
                <span v-else>The saved report is unavailable.</span>
                <span v-if="report.source">{{ revision_status(report.source, checked.get(report.source.id)) }}</span>
            </div>
            <template v-if="!report || record.outcome">
                <h3>Outcome</h3>
                <p>
                    {{
                        record.outcome ??
                        (proof?.kind === 'merge' ? 'The change was merged. Its effect was not recorded.' : 'Unknown · no outcome recorded')
                    }}
                </p>
            </template>
            <div v-for="{ id, edge, label, other } in card.conflicts" :key="edge.id" class="conflict">
                <strong>{{ label }} · {{ edge.standing }}</strong>
                <button v-if="other" @click="$emit('select', id)">{{ other.title }} · r{{ other.rev }}</button>
                <p v-else>Related record unavailable</p>
                <p v-if="other?.kind === 'result'">{{ other.proof.kind }} · {{ other.outcome ?? 'Outcome unknown' }}</p>
                <p v-if="edge.reason">{{ edge.reason }}</p>
            </div>
            <p v-if="record.reason">Reason given · {{ record.reason }}</p>
            <template v-if="!report || record.card">
                <h3>How</h3>
                <p>{{ record.card?.how ?? 'Unknown · no method recorded' }}</p>
            </template>
            <template v-if="!report || record.limits">
                <h3>Weakest point</h3>
                <p>{{ record.limits ?? 'Unknown · no limits recorded' }}</p>
            </template>
            <h3 v-if="!report || record.card || card.next.length">Next decision</h3>
            <template v-if="record.card?.next">
                <p>{{ record.card.next.decision }}</p>
                <p v-if="record.card.next.changes">What would change · {{ record.card.next.changes }}</p>
                <p v-if="record.card.next.unless">Stop if · {{ record.card.next.unless }}</p>
                <template v-if="live && turn">
                    <p class="note">The session's recommendation. It is in no plan, and becomes an idea only when you save it.</p>
                    <IdeaActions
                        :key="record.id"
                        :project="record.project"
                        :origin="turn"
                        :result="record.id"
                        about="next"
                        :suggestion="next_as_idea(record)"
                        @failed="$emit('failed', $event)"
                    />
                </template>
            </template>
            <p v-else-if="record.card">Nothing left to decide.</p>
            <p v-else-if="!report && !card.next.length">Unknown · no linked question</p>
            <button v-for="idea in turn && !reading ? pinned : []" :key="idea.id" @click="$emit('select', idea.id)">
                Pinned from this turn · {{ idea.title }}
            </button>
            <template v-for="{ id, edge, other } in card.next" :key="edge.id">
                <button v-if="other && other.kind !== 'result'" @click="$emit('select', id)">
                    {{ edge.standing }} · {{ other.kind }} · {{ other.state }} · {{ other.title }}
                </button>
                <p v-else>Linked question unavailable</p>
            </template>
        </div>
        <template v-else>
            <p v-if="record.detail">{{ record.detail }}</p>
            <p v-if="record.kind === 'decision' && record.answer">{{ record.answer }}</p>
            <p v-if="record.reason">{{ record.reason }}</p>
        </template>
        <p v-if="record.revisit">Revisit when · {{ record.revisit }}</p>
        <p v-if="record.scope">
            Scope · {{ [...record.scope.paths, record.scope.conditions, record.scope.revision].filter(Boolean).join(' · ') }}
        </p>
        <template v-if="!reading">
            <h3 v-if="citations.length || !report">Sources</h3>
            <p v-if="!card.sources.length">No sources cited</p>
            <div v-for="{ id, source, record: cited, gap, plan } in citations" :key="id" class="citation">
                <span v-if="plan">Plan context · {{ plan.standing }}</span>
                <template v-if="source">
                    <button v-if="can_open(source)" @click="$emit('inspect', source, $event)">
                        {{ source.locator.kind.replace('_', ' ') }} · {{ source.title }}
                    </button>
                    <span v-else>Report · {{ source.title }}</span>
                    <span>{{ revision_status(source, checked.get(id)) }}</span>
                </template>
                <button v-else-if="cited" @click="$emit('select', id)">{{ cited.kind }} · {{ cited.title }}</button>
                <span v-else>Citation {{ gap?.state ?? 'unavailable' }} · {{ gap?.reason?.replaceAll('_', ' ') ?? id }}</span>
            </div>
            <p v-if="plan_area && plan_area.state !== 'covered'">
                Plan · {{ plan_area.state }} · {{ plan_area.reason?.replaceAll('_', ' ') }}
            </p>
        </template>
        <EraseButton v-if="!reading" :project="record.project" :item="record" :related="card.conflicts.map((row) => row.edge)" />
    </article>
</template>

<style scoped>
h3 {
    font-size: 1rem;
    margin: 1em 0 0;
    color: var(--fui-accent);
}
p {
    white-space: pre-wrap;
}
.note {
    color: var(--rack-muted);
}
.citation,
.conflict {
    display: grid;
    gap: 4px;
    margin-top: 8px;
}
.citation button,
.conflict button {
    text-align: left;
}
.conflict {
    border-inline-start: 3px solid currentColor;
    padding: 8px 12px;
    background: var(--rack-base);
}
</style>
