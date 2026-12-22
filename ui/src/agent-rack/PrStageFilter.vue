<script setup lang="ts">
// The rack's stage chips: NEEDS PR, FIX PR, MERGE, CLEAN, each with how many sessions stand there. A press shows only
// those; a second press shows every session again. What a stage is: owned by `engine/terminal/pr-stage.ts` — see the
// note there. A stage nobody stands in draws no chip, so a rack with no worktrees never grows this line.
import { PR_STAGES, STAGE_LABELS, stage_title, type PrStage, type StageCounts } from '../engine/terminal/pr-stage.ts';
const props = defineProps<{ counts: StageCounts }>();
const only = defineModel<PrStage | null>({ required: true });
const title = (stage: PrStage): string => stage_title(stage, props.counts[stage], only.value === stage, props.counts.ready);
</script>

<template>
    <div
        v-if="PR_STAGES.some((stage) => counts[stage])"
        class="pr-stages"
        role="group"
        aria-label="Sessions by the next step of their branch"
    >
        <template v-for="stage in PR_STAGES" :key="stage">
            <button
                v-if="counts[stage]"
                type="button"
                :class="['fui-btn', 'pr-stages__chip', `pr-stages__chip--${stage}`]"
                :aria-pressed="only === stage"
                :aria-label="title(stage)"
                :title="title(stage)"
                @click="only = only === stage ? null : stage"
            >
                {{ STAGE_LABELS[stage] }} <strong>{{ counts[stage] }}</strong>
            </button>
        </template>
    </div>
</template>

<style scoped>
.pr-stages {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    flex-shrink: 0;
}
/* Each stage in the hue its row's own button has: the work asks, is stuck, may go, or is over. Named with the group
   and the button's own class, because the rack restyles every `.fui-btn` inside it. */
.pr-stages .pr-stages__chip.fui-btn[aria-pressed] {
    --stage: #79c0ff;
    min-height: 26px;
    padding: 0 8px;
    font-size: 11px;
    white-space: nowrap;
    color: var(--stage);
    border-color: color-mix(in srgb, var(--stage) 40%, transparent);
    font-variant-numeric: tabular-nums;
}
.pr-stages .pr-stages__chip--fix.fui-btn[aria-pressed] {
    --stage: #ff7b72;
}
.pr-stages .pr-stages__chip--merge.fui-btn[aria-pressed] {
    --stage: #42ffa8;
}
.pr-stages .pr-stages__chip--clean.fui-btn[aria-pressed] {
    --stage: var(--rack-muted);
}
.pr-stages .pr-stages__chip.fui-btn[aria-pressed='true'] {
    border-color: var(--stage);
    background: color-mix(in srgb, var(--stage) 18%, transparent);
}
@media (pointer: coarse) {
    .pr-stages .pr-stages__chip.fui-btn[aria-pressed] {
        min-height: 44px;
        padding: 0 12px;
    }
}
</style>
