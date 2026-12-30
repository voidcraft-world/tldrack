<template>
    <button
        v-for="v in RECENT_VERDICTS"
        :key="v.verdict"
        type="button"
        class="board-btn lr-grade"
        :class="{ 'is-on': operator_verdict(row) === v.verdict }"
        :data-verdict="v.verdict"
        :aria-pressed="operator_verdict(row) === v.verdict"
        :disabled="disabled || row.reference_open === null"
        :title="row.reference_open === null ? 'No current card holds this text' : v.title"
        @click.stop="emit('grade', v.verdict)"
    >
        <span class="fui-corner tl"></span><span class="fui-corner br"></span>
        <span class="lr-grade__label"
            >{{ v.label }}<kbd class="fui-key">{{ v.key }}</kbd></span
        >
        <span v-if="explain" class="lr-grade__cap">{{ v.caption }}</span>
    </button>
</template>

<script setup lang="ts">
/** The five grades of one listed turn, as RECENT and MODELS DISAGREE draw them inside a `.lr-grades` group (laya-review.css). */
import type { ReviewRecentRow } from '@tldrack/schemas/laya-review.ts';

import { RECENT_VERDICTS, operator_verdict, type RecentVerdict } from './recent-model.ts';

defineProps<{ row: Pick<ReviewRecentRow, 'operator' | 'reference_open'>; disabled: boolean; explain: boolean }>();
const emit = defineEmits<{ grade: [verdict: RecentVerdict] }>();
</script>
