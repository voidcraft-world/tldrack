<script setup lang="ts">
import './study.css';
import { computed, ref } from 'vue';
import { file, raw } from 'virtual:bench-study';

import EvalsPanel from './EvalsPanel.vue';
import StudyChart from './StudyChart.vue';
import { fmt_day } from './evals-model.ts';
import { block_label, parse_study } from './study-model.ts';
import type { StudyFigure } from './study-figures.ts';

defineProps<{ offset: number }>();
const result = file ? parse_study(raw) : null;
const fixture = file === 'fixture.json' || result?.study?.fixture === true;
const selected = ref<Record<string, number>>(Object.fromEntries((result?.panels ?? []).map(({ figure }) => [figure, 0])));
const panels = computed(() => result?.panels?.map((p) => ({ ...p, block: p.blocks[selected.value[p.figure]] })));
const ledes: Record<StudyFigure, string> = {
    'missed-work':
        'A check on open work is a miss. Aim for the upper left. To qualify, a system must miss at most 5 per 100 open turns and no more NEEDS YOU turns than served Laya.',
    gap: 'How well each model ranks open work above finished turns. Higher is better. Whiskers show 95% intervals from resampling conversations.',
    'learning-curve':
        'Each line follows one training run from its released model at zero rows. Fewer misses come first, then more checks on skippable turns.',
    questions:
        'How often a search kept each question when adding questions one at a time or trimming the full set. AUC measures how well the question alone finds its target.',
    resources:
        'AUC measures how well the model ranks open work first. Shorter latency and memory bars mean a lower cost. Each cost uses its own scale.',
};
</script>

<template>
    <section v-if="result?.issues" class="ev-refused">
        <strong>Cannot read study {{ file }}.</strong>
        <p>{{ result.issues.join(', ') }}</p>
    </section>
    <section v-else-if="result?.study" class="ev-study">
        <h2 class="ev-title">Which turns can you skip?</h2>
        <p class="ev-lede">
            A check means the rack thinks a turn needs no more work. A system is proven inside the limit only when the one-sided 95% upper
            bound also stays at or below 5 misses per 100 open turns.
        </p>
        <ul class="ev-provenance">
            <li><b>study</b> bench/studies/{{ file }}</li>
            <li><b>run</b> {{ fmt_day(result.study.generated_at) }}</li>
            <li v-if="result.study.commit"><b>commit</b> {{ result.study.commit.slice(0, 7) }}</li>
        </ul>
        <p v-if="fixture" class="ev-banner" role="note">
            <span><strong>These study numbers are invented.</strong> Even the operator-graded examples use invented scores.</span>
        </p>
        <div class="ev-panels">
            <EvalsPanel
                v-for="({ figure, title, blocks, block }, i) in panels"
                :key="figure"
                :num="offset + i + 1"
                :figure="figure"
                :title="title"
                :lede="ledes[figure]"
                :fixture="fixture"
                span
            >
                <div v-if="blocks.length > 1" class="ev-filter">
                    <label class="ev-label" :for="`set-${figure}`">Comparison</label>
                    <select :id="`set-${figure}`" v-model="selected[figure]">
                        <option v-for="(option, j) in blocks" :key="j" :value="j">
                            {{ block_label(option) }} · {{ option.protocol.study }} · {{ option.protocol.id }}
                        </option>
                    </select>
                </div>

                <p class="ev-label">{{ block_label(block) }}</p>
                <StudyChart :key="selected[figure]" :study="result.study" :block="block" />
                <p class="ev-note">{{ block.protocol.study }} · {{ block.protocol.id }} · {{ block.protocol.description }}</p>
            </EvalsPanel>
        </div>
    </section>
</template>
