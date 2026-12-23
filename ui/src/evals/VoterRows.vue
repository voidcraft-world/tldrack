<script setup lang="ts">
import type { LegendColumn } from './evals-model.ts';

interface Entry {
    voter: { name: string; label: string; served?: boolean };
    color: string;
    focus: boolean;
}

defineProps<{ entries: Entry[]; columns: LegendColumn[]; rest?: boolean }>();
defineEmits<{ focus: [name: string] }>();
</script>
<template>
    <tbody>
        <tr v-for="{ voter, color, focus } in entries" :key="voter.name" :data-focus="rest ? undefined : focus">
            <th scope="row">
                <button
                    type="button"
                    :aria-pressed="!rest && focus"
                    :title="`Draw ${voter.label} bold`"
                    @click="$emit('focus', voter.name)"
                >
                    <span class="ev-legend__name"><i class="ev-swatch" :style="{ background: color }"></i>{{ voter.label }}</span>
                    <span v-if="!rest && voter.served" class="ev-tag" title="The model the rack serves">SERVED</span>
                </button>
            </th>
            <td v-for="column in columns" :key="column.head" class="ev-r ev-num">
                {{ column.cells[voter.name] ?? '—' }}
                <span v-if="column.under?.[voter.name]" class="ev-legend__under">{{ column.under[voter.name] }}</span>
            </td>
        </tr>
    </tbody>
</template>
