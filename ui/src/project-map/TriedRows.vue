<script setup lang="ts">
import type { MapTriedRow } from '@tldrack/schemas/map-tried.ts';
import type { SourceRef } from '@tldrack/schemas/project-map.ts';
import { source_label } from './tree-layout.ts';

defineProps<{ rows: MapTriedRow[]; sources: ReadonlyMap<string, SourceRef> }>();
const standing = {
    current: 'Delivered revision',
    stale: 'Earlier revision only · does not cover what was merged',
    unknown: 'Revision match unknown',
};
</script>

<template>
    <div v-for="(row, index) in rows" :key="index" class="tried-row">
        <strong>{{ row.kind }} · {{ row.verdict.replaceAll('_', ' ') }}</strong>
        <span :class="{ stale: row.standing === 'stale' }">{{ standing[row.standing] }}</span>
        <code v-if="row.revision">{{ row.revision }}</code>
        <b>{{ row.what }}</b>
        <span>Reason · {{ row.reason ?? 'None recorded' }}</span>
        <span v-if="!row.citations.length">No citations recorded</span>
        <div v-for="(citation, i) in row.citations" :key="i" class="citation">
            <b>{{ citation.label }}</b>
            <span v-if="citation.source">{{ source_label(sources.get(citation.source)!) }}</span>
            <span v-if="citation.text">{{ citation.text }}</span>
            <span v-if="citation.cut">Excerpt shortened</span>
            <span v-if="citation.link">{{ citation.link }}</span>
        </div>
    </div>
</template>

<style scoped>
.tried-row,
.citation {
    display: grid;
    gap: 4px;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
.tried-row {
    border-top: 1px solid var(--line);
    padding: 12px 0;
}
.tried-row strong {
    font: 700 14px var(--fui-mono);
    text-transform: uppercase;
}
.stale {
    font-weight: 700;
}
.citation {
    border-left: 2px solid var(--rack-muted);
    margin-top: 4px;
    padding-left: 10px;
}
.tried-row code,
.citation {
    color: var(--rack-muted);
    font-size: 14px;
}
</style>
