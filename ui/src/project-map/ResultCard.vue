<script setup lang="ts">
import { computed } from 'vue';
import type { MapRecord, MapSelectReply, SourceRef } from '@tldrack/schemas/project-map.ts';
import { revision_status, select_result, stale_source } from './selection.ts';

const props = defineProps<{ record: MapRecord; page: MapSelectReply; records?: MapRecord[]; checked: ReadonlyMap<string, SourceRef> }>();
defineEmits<{ inspect: [source: SourceRef, event: MouseEvent]; select: [id: string] }>();
const card = computed(() => select_result(props.record, props.page, props.records));
const proof = computed(() => (props.record.kind === 'result' ? props.record.proof : null));
const stale = computed(() => card.value.sources.some(({ source, id }) => source && stale_source(source, props.checked.get(id))));
const plan_area = computed(() => props.page.coverage.find(({ kind }) => kind === 'plan_step'));
</script>

<template>
    <article>
        <strong v-if="proof">{{ { report: 'Saved report', merge: 'Verified merge', claim: 'Unverified claim' }[proof.kind] }}</strong>
        <strong v-else-if="record.kind !== 'result'">{{ record.kind }} · {{ record.state }}</strong>
        <h2>{{ record.title }}</h2>
        <div v-if="record.kind === 'result'">
            <p v-if="record.card">Turn card · {{ record.card.standing }}</p>
            <p v-if="stale" class="conflict">Stale evidence · check the changed source before relying on this result.</p>
            <h3>Outcome</h3>
            <p>
                {{
                    record.outcome ??
                    (proof?.kind === 'merge' ? 'The change was merged. Its effect was not recorded.' : 'Unknown · no outcome recorded')
                }}
            </p>
            <div v-for="{ id, edge, label, other } in card.conflicts" :key="edge.id" class="conflict">
                <strong>{{ label }} · {{ edge.standing }}</strong>
                <button v-if="other" @click="$emit('select', id)">{{ other.title }} · r{{ other.rev }}</button>
                <p v-else>Related record unavailable</p>
                <p v-if="other?.kind === 'result'">{{ other.proof.kind }} · {{ other.outcome ?? 'Outcome unknown' }}</p>
                <p v-if="edge.reason">{{ edge.reason }}</p>
            </div>
            <p v-if="record.reason">Reason given · {{ record.reason }}</p>
            <h3>How</h3>
            <p>{{ record.card?.how ?? 'Unknown · no method recorded' }}</p>
            <h3>Weakest point</h3>
            <p>{{ record.limits ?? 'Unknown · no limits recorded' }}</p>
            <h3>Next decision</h3>
            <template v-if="record.card?.next">
                <p>{{ record.card.next.decision }}</p>
                <p v-if="record.card.next.changes">What would change · {{ record.card.next.changes }}</p>
                <p v-if="record.card.next.unless">Stop if · {{ record.card.next.unless }}</p>
            </template>
            <p v-else-if="record.card">Nothing left to decide.</p>
            <p v-else-if="!card.next.length">Unknown · no linked question</p>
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
        <h3>Sources</h3>
        <p v-if="!card.sources.length">No sources cited</p>
        <div v-for="{ id, source, record: cited, gap, plan } in card.sources" :key="id" class="citation">
            <span v-if="plan">Plan context · {{ plan.standing }}</span>
            <template v-if="source">
                <button @click="$emit('inspect', source, $event)">{{ source.locator.kind.replace('_', ' ') }} · {{ source.title }}</button>
                <span>{{ revision_status(source, checked.get(id)) }}</span>
            </template>
            <button v-else-if="cited" @click="$emit('select', id)">{{ cited.kind }} · {{ cited.title }}</button>
            <span v-else>Citation {{ gap?.state ?? 'unavailable' }} · {{ gap?.reason?.replaceAll('_', ' ') ?? id }}</span>
        </div>
        <p v-if="plan_area && plan_area.state !== 'covered'">Plan · {{ plan_area.state }} · {{ plan_area.reason?.replaceAll('_', ' ') }}</p>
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
