<script setup lang="ts">
import { computed } from 'vue';
import type { PlaybookRun } from '@tldrack/schemas/playbooks';
import { format_age } from '../engine/terminal/rack-board-logic.ts';
import { loop_of, step_rounds } from './board-model.ts';

const props = defineProps<{ run: PlaybookRun; now: number; picked?: string }>();
const emit = defineEmits<{ select: [id: string] }>();

const elapsed = computed(() => Math.max(0, (props.run.ended_at ?? props.now) - props.run.started_at));
const rows = computed(() => {
    const { run } = props;
    // The bridge records the latest attempt, in a loop that of every round. Keep each interval on the run clock so concurrent
    // steps overlap, and the rounds of one follow each other.
    const offset = (at: number) => Math.min(elapsed.value, Math.max(0, at - run.started_at));
    const percent = (seconds: number) => (elapsed.value ? (seconds / elapsed.value) * 100 : 0);
    return run.steps.map((progress, index) => {
        const { step, state, needs, attempt } = progress;
        const title = run.body.steps[index].title;
        const status = needs === 'you' ? 'You' : (needs ?? state);
        const label = [title, status];
        const loop = loop_of(step, run);
        if (attempt > 1) label.push(loop ? attempt + ' sessions' : 'attempt ' + attempt);
        const rounds = loop ? step_rounds(loop, progress).reverse() : [{ round: 0, stood: progress }];
        let total = 0;
        const bars = rounds.flatMap(({ round, stood: { started_at, ended_at } }) => {
            if (started_at === null) return [];
            const start = offset(started_at);
            const end = Math.max(start, ended_at === null ? elapsed.value : offset(ended_at));
            total += end - start;
            label.push((round ? `round ${round}: ` : '') + format_age(start) + ' – ' + format_age(end));
            return {
                round,
                active: ended_at === null && run.state === 'open',
                style: { '--start': percent(start) + '%', width: percent(end - start) + '%' },
            };
        });
        if (bars.length) label.push(format_age(total));
        return { step, title, bars, label: label.join(' · '), text: bars.length ? format_age(total) : status };
    });
});
</script>

<template>
    <div class="timing" role="group" aria-label="Run timing">
        <div class="heading">
            <h2>Run timing</h2>
            <span>{{ format_age(elapsed) }}</span>
        </div>
        <button
            v-for="row in rows"
            :key="row.step"
            type="button"
            :aria-pressed="row.step === picked"
            :title="row.label"
            :aria-label="row.label"
            @click="emit('select', row.step)"
        >
            <span class="name">{{ row.title }}</span>
            <span class="track" aria-hidden="true">
                <span v-for="bar in row.bars" :key="bar.round" class="interval" :class="{ active: bar.active }" :style="bar.style"></span>
            </span>
            <span class="duration">{{ row.text }}</span>
        </button>
    </div>
</template>

<style scoped>
.timing {
    min-width: 0;
    border-top: 1px solid var(--line);
    padding-top: 16px;
}
.heading,
.duration {
    font: 12px var(--fui-mono);
    color: var(--muted);
}
.heading {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 10px;
}
button {
    display: grid;
    grid-template-columns: minmax(0, 36%) 1fr 56px;
    align-items: center;
    gap: 8px;
    width: 100%;
    min-height: 32px;
    padding: 5px 4px;
    background: transparent;
    border: 0;
    color: var(--ink);
    font: inherit;
    text-align: left;
    cursor: pointer;
    border-radius: 4px;
}
button:hover {
    color: var(--accent);
}
button[aria-pressed='true'] {
    background: var(--tint);
    color: var(--accent);
    font-weight: 600;
}
.name {
    overflow: hidden;
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
}
.duration {
    text-align: right;
}
.track {
    position: relative;
    height: 8px;
    background: var(--tint);
    border-radius: 3px;
}
.interval {
    position: absolute;
    height: 100%;
    left: min(var(--start), 100% - 3px);
    min-width: 3px;
    border-radius: inherit;
    background: var(--good);
}
.interval.active {
    background: var(--accent);
}
</style>
