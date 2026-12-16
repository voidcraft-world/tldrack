import { computed } from 'vue';
import type { BenchSetResult, BenchVoter } from '@tldrack/schemas/bench-results.ts';
import { focused_voter, scored_voters } from './evals-model.ts';

export interface VoterChartProps {
    result: BenchSetResult;
    voters: BenchVoter[];
    slots: Record<string, number | null>;
    focus: string;
    set_label: string;
    level: number;
}

export function use_voters(props: VoterChartProps) {
    const scored = computed(() => scored_voters(props.result, props.voters, props.slots, props.focus));
    const focused = computed(() => focused_voter(scored.value));
    return { scored, focused };
}
