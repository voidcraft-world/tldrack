<script setup lang="ts">
/**
 * Where an open lesson comes from: the LEAD run or the reported problem that taught it, what taught it again, and the problem that
 * was reported once more after the lesson became code. A run and a problem are counted apart: owned by `schemas/src/lessons.ts` —
 * see the note there. A problem is a press that opens it, when who hosts this shows the findings too.
 */
import type { LessonRecord } from '@tldrack/schemas/lessons.ts';

import { closed_ago } from './ago.ts';
import { plural } from './review-basics.ts';

defineProps<{
    lesson: LessonRecord;
    has_findings?: boolean;
    disabled?: boolean;
}>();
const emit = defineEmits<{ show_finding: [id: string] }>();

const ago = (at: number): string => closed_ago(at, Date.now());
const when = (at: number): string => new Date(at * 1000).toLocaleString();
</script>

<template>
    <div class="origin">
        <p class="origin__line" :title="when(lesson.at)">
            From {{ lesson.run ?? `the reported problem ${lesson.problem}` }} in {{ lesson.repository }} · {{ ago(lesson.at) }} · rests on
            {{ lesson.evidence.join(', ') }}{{ lesson.again ? ` · seen again in ${plural(lesson.again, 'later run')}` : ''
            }}{{ lesson.again_problems ? ` · taught again by ${plural(lesson.again_problems.problems, 'reported problem')}` : '' }}
        </p>
        <p v-if="lesson.came_back_problems" class="origin__line origin__line--bad" :title="when(lesson.came_back_problems.at)">
            Reported again {{ ago(lesson.came_back_problems.at) }}, after it became code: the change did not stop
            {{ lesson.came_back_problems.problems === 1 ? 'it' : `${lesson.came_back_problems.problems} problems` }}.
        </p>
        <template v-if="has_findings">
            <button
                v-if="lesson.problem"
                type="button"
                class="lessons__press rack-panel-action"
                data-act="show-problem"
                :disabled="disabled"
                @click="emit('show_finding', lesson.problem)"
            >
                OPEN ITS PROBLEM
            </button>
            <button
                v-if="lesson.again_problems"
                type="button"
                class="lessons__press rack-panel-action"
                data-act="show-again"
                :disabled="disabled"
                @click="emit('show_finding', lesson.again_problems.problem)"
            >
                OPEN {{ lesson.again_problems.problems === 1 ? 'THE PROBLEM' : 'THE NEWEST PROBLEM' }} THAT TAUGHT IT AGAIN
            </button>
            <button
                v-if="lesson.came_back_problems && lesson.came_back_problems.problem !== lesson.problem"
                type="button"
                class="lessons__press rack-panel-action"
                data-act="show-came-back"
                :disabled="disabled"
                @click="emit('show_finding', lesson.came_back_problems.problem)"
            >
                OPEN THE PROBLEM THAT CAME BACK
            </button>
        </template>
    </div>
</template>

<style scoped>
.origin {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
}
.origin__line {
    flex: 1 1 100%;
    margin: 0;
    color: var(--rack-muted);
    font-variant-numeric: tabular-nums;
    overflow-wrap: anywhere;
}
.origin__line--bad {
    color: var(--fui-bad, #ff7b72);
}
</style>
