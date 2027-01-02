<script setup lang="ts">
import { computed, inject } from 'vue';
import type { Target } from './erase-client.ts';
import { FIELD_NAMES, is_marker } from './erase-fields.ts';
import { ERASE, type Choice } from './erase-page.ts';

type Fields = Partial<Record<Target['field'], string | null>>;
interface Item extends Fields {
    id: string;
    rev?: number;
    caption?: string;
    abandoned?: Fields;
    scope?: Fields | null;
    card?: (Fields & { next?: Fields | null }) | null;
    cases?: (Fields & { id: string })[];
    exclusions?: Fields[];
    outcomes?: Fields[];
}
const props = defineProps<{ project: string; item: Item; related?: Item[]; version?: number }>();
const open = inject(ERASE, null);
const choices = computed(() => {
    const rows: Choice[] = [];
    for (const item of [props.item, ...(props.related ?? [])]) {
        const rev = item.rev ?? props.version ?? null;
        const add = (fields: Fields, prefix = '', part: string | null = null) => {
            for (const field of Object.keys(FIELD_NAMES) as Target['field'][]) {
                const words = fields[field];
                if (typeof words !== 'string' || is_marker(words)) continue;
                rows.push({
                    target: { project: props.project, ref: item.id, rev, field, part },
                    label: prefix + FIELD_NAMES[field],
                    words,
                });
            }
        };
        add(
            { ...item, ...item.abandoned, ...item.scope, ...item.card, ...item.card?.next },
            item === props.item ? '' : (item.caption ?? item.id.split('-')[0]) + ' r' + rev + ' · '
        );
        item.cases?.forEach((row, i) => add(row, 'Case ' + (i + 1) + ' · ', row.id));
        item.exclusions?.forEach((row, i) => add(row, 'Exclusion ' + (i + 1) + ' · ', 'exclusion-' + i));
        item.outcomes?.forEach((row, i) => add(row, 'Outcome ' + (i + 1) + ' · ', 'outcome-' + i));
    }
    return rows;
});
// A thing with no words now can have older ones. The dialog asks for those, so here only what rules them out counts: a first
// version, or a case that nobody has read.
const subject = computed(() => {
    const { project, item, related, version } = props;
    const refs = [...new Set([item, ...(related ?? [])].map(({ id }) => id))];
    const older = version === undefined ? item.rev !== undefined || !related || related.length > 0 : version > 1;
    return choices.value.length || older ? { project, refs, choices: choices.value } : undefined;
});
</script>

<template>
    <button v-if="open && subject" class="erase" type="button" aria-haspopup="dialog" @click="open(subject)">Erase text…</button>
</template>

<style scoped>
.project-map button.erase {
    display: block;
    min-height: 44px;
    padding-inline: 4px;
    border-color: transparent;
    background: transparent;
    font-weight: 400;
    color: var(--rack-muted);
}
</style>
