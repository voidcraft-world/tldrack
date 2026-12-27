<script setup lang="ts">
/**
 * TRIAL, beside MEMORY: the script runner trial's two arms side by side, from the session ledger. It starts folded,
 * and a folded section asks the bridge nothing; when it reads, and why a late answer is dropped: owned by
 * `trial-arms-client.ts` — see the note there. What every number counts and leaves out: owned by
 * `bridge/tldrack/ledger/trial_arms.py` — see the note there.
 *
 * A MISSING FIGURE IS DRAWN AS MISSING. A figure the bridge had none for (no conversation in the arm, no cost
 * reported) is `—`, never `0`, and every count of what was not measured (UNMATCHED calls, MISSING costs, missing
 * transcripts, ids the ledger has not read) is drawn beside the figure it leaves out.
 */
import './rack-panel-action.css';
import { computed } from 'vue';

import { closed_ago } from './ago.ts';
import SectionHead from './SectionHead.vue';
// Types and constants only: owned by `trial-arms-client.ts` — see OFF THE FIRST PAINT there.
import type { Figure, TrialAction, TrialArm, TrialArmsView, TrialSample } from './trial-arms-client.ts';

const props = defineProps<{
    trial: TrialArmsView;
    disabled?: boolean;
    /** Drawn on a page of its own, always open: owned by `SectionHead.vue` — see the note there. */
    always_open?: boolean;
}>();
const emit = defineEmits<{ act: [action: TrialAction] }>();

/** Drawn in this order; the client's `TRIAL_SAMPLES` names the same two (a value import would load it on first paint). */
const SAMPLES: { name: TrialSample; label: string }[] = [
    { name: 'phase2', label: 'PHASE 2' },
    { name: 'all', label: 'ALL' },
];

const MISSING = '—';
const num = (value: Figure, digits = 1): string =>
    value === null ? MISSING : value.toLocaleString(undefined, { maximumFractionDigits: digits });
const pct = (value: Figure): string => (value === null ? MISSING : `${(value * 100).toFixed(1)}%`);
const usd = (value: Figure): string => (value === null ? MISSING : `$${value.toFixed(2)}`);
function bytes(value: Figure): string {
    if (value === null) return MISSING;
    if (value >= 1e6) return `${(value / 1e6).toFixed(2)} MB`;
    if (value >= 1e3) return `${(value / 1e3).toFixed(1)} kB`;
    return `${Math.round(value)} B`;
}

interface Row {
    label: string;
    title: string;
    cells: [string, string];
    /** Under each cell: what this figure leaves out, or what it is made of. */
    notes: [string, string];
    /** A cell whose note names something not measured. */
    short: [boolean, boolean];
}

function row(label: string, title: string, cell: (arm: TrialArm) => [string, string, boolean]): (arms: [TrialArm, TrialArm]) => Row {
    return (arms) => {
        const [on, off] = arms.map(cell);
        return { label, title, cells: [on[0], off[0]], notes: [on[1], off[1]], short: [on[2], off[2]] };
    };
}

const ROWS = [
    row('CONVERSATIONS', 'Conversations in the arm and the sample, by cohort', (a) => [
        String(a.conversations),
        `coordinator ${a.by_cohort.lead} · worker ${a.by_cohort.worker} · plain ${a.by_cohort.plain}`,
        false,
    ]),
    row('RACK CALLS', 'Rack calls per conversation; total, and calls whose output was never seen', (a) => [
        num(a.per_conversation.rack_calls),
        `${a.calls} in all · coverage ${pct(a.coverage)}${a.unmatched ? ` · ${a.unmatched} UNMATCHED` : ''}`,
        a.unmatched > 0,
    ]),
    row('RETURNED', 'Rack call output per conversation (estimate); its share of observed context, and the lower to upper range', (a) => [
        bytes(a.per_conversation.rack_bytes),
        // A mixed call makes the figure a range (`rack_calls.py` § mixed); with none, lower and upper are the same.
        `${pct(a.share)} of context${a.rack_bytes.lower === a.rack_bytes.upper ? '' : ` · ${bytes(a.rack_bytes.lower)}–${bytes(a.rack_bytes.upper)}`}`,
        false,
    ]),
    row('TURNS', 'Turns per conversation; total', (a) => [num(a.per_conversation.turns), `${a.turns} in all`, false]),
    row('COST', 'Cost per conversation with a reported cost; total, and conversations with none', (a) => [
        usd(a.per_conversation.usd),
        [
            a.cost.costed ? `${usd(a.cost.usd)} over ${a.cost.costed}` : 'none reported',
            a.cost.missing ? `${a.cost.missing} MISSING` : '',
            a.cost.partial ? `${a.cost.partial} partial` : '',
        ]
            .filter(Boolean)
            .join(' · '),
        a.cost.missing + a.cost.partial > 0,
    ]),
    row('RUNNER', 'Conversations that ran `tldrack run` at least once; the calls', (a) => [
        String(a.runner.conversations),
        `${a.runner.calls} ${a.runner.calls === 1 ? 'call' : 'calls'}`,
        false,
    ]),
    row(
        'NOT COUNTED',
        'Outside the sample, transcripts gone, and logged conversation ids the ledger has not read or that started outside the window',
        (a) => {
            const gaps = a.transcripts_missing + a.ids_not_in_ledger + a.ids_outside_window;
            return [
                String(a.outside_sample + gaps),
                `outside sample ${a.outside_sample} · no transcript ${a.transcripts_missing} · not read ${a.ids_not_in_ledger} · outside window ${a.ids_outside_window}`,
                gaps > 0,
            ];
        }
    ),
];

const report = computed(() => props.trial.report);
const rows = computed<Row[]>(() => {
    const arms = report.value?.arms;
    return arms ? ROWS.map((build) => build([arms.on, arms.off])) : [];
});

const facts = computed(() => {
    const arms = props.trial.open ? report.value?.arms : null;
    return arms ? `${arms.on.conversations} on · ${arms.off.conversations} off` : '';
});

const day = (seconds: number): string => new Date(seconds * 1000).toISOString().slice(0, 10);
const window_text = computed(() => {
    const window = report.value?.window;
    return window ? `${day(window.start)} → ${day(window.end)}` : '';
});
const read_text = computed(() => {
    const at = report.value?.indexed_at;
    if (at === null || at === undefined) return 'ledger never ingested';
    const ago = closed_ago(at, Date.now());
    return ago === 'now' ? 'ledger ingested just now' : `ledger ingested ${ago} ago`;
});
</script>

<template>
    <section class="trial" @click.stop @contextmenu.stop>
        <SectionHead
            class="trial__head"
            name="TRIAL"
            :facts="facts"
            :open="trial.open"
            :disabled="disabled"
            :title="trial.open ? 'Hide the runner trial' : 'Compare the runner trial\'s two arms, read from the session ledger'"
            :always_open="always_open"
            @toggle="emit('act', trial.open ? 'close' : 'open')"
        />
        <template v-if="trial.open">
            <div class="trial__tools" role="group" aria-label="Which sample">
                <button
                    v-for="sample in SAMPLES"
                    :key="sample.name"
                    type="button"
                    class="trial__tool rack-panel-action"
                    :aria-pressed="trial.sample === sample.name"
                    :disabled="disabled"
                    :title="
                        sample.name === 'phase2'
                            ? 'The rule set before the baseline: every coordinator and worker conversation, plain ones with a rack call'
                            : 'Every conversation an arm was logged for'
                    "
                    @click="emit('act', sample.name)"
                >
                    {{ sample.label }}
                </button>
                <button
                    type="button"
                    class="trial__tool rack-panel-action"
                    :disabled="disabled || trial.status === 'loading'"
                    title="Read the comparison again (it changes when the ledger's next ingest lands)"
                    @click="emit('act', 'refresh')"
                >
                    REFRESH
                </button>
            </div>
            <p v-if="trial.status === 'loading'" class="trial__note">reading the ledger…</p>
            <p v-else-if="trial.status === 'missing'" class="trial__note">
                This bridge has no trial comparison. Update it to read the trial here.
            </p>
            <p v-if="trial.status === 'failed'" class="trial__note trial__note--bad" role="status">
                Could not read the trial: {{ trial.error }}
            </p>
            <template v-if="report">
                <p class="trial__note">
                    <template v-if="report.trial_start === null"
                        >No arm logged yet: a Claude or Codex prompt logs one while the runner is on.</template
                    >
                    <template v-else>{{ report.logged_conversations }} conversations logged since {{ day(report.trial_start) }}</template>
                    <template v-if="window_text"> · window {{ window_text }}</template> · {{ read_text }}
                </p>
                <table v-if="rows.length" class="trial__table">
                    <thead>
                        <tr>
                            <th scope="col"></th>
                            <th scope="col">ARM ON</th>
                            <th scope="col">ARM OFF</th>
                        </tr>
                    </thead>
                    <tbody>
                        <tr v-for="r in rows" :key="r.label" :title="r.title">
                            <th scope="row">{{ r.label }}</th>
                            <td v-for="(cell, i) in r.cells" :key="i">
                                <span class="trial__figure">{{ cell }}</span>
                                <span class="trial__detail" :class="{ 'trial__detail--short': r.short[i] }">{{ r.notes[i] }}</span>
                            </td>
                        </tr>
                    </tbody>
                </table>
                <p v-if="report.arms" class="trial__note">
                    in neither arm · pre-trial {{ report.pre_trial }} · unassigned {{ report.unassigned }} · crossed {{ report.crossed }}
                </p>
                <p
                    v-if="report.reconcile"
                    class="trial__note"
                    :class="{ 'trial__note--bad': !report.reconcile.ok }"
                    title="Every conversation in the window is in exactly one place: an arm, outside the sample, or neither arm"
                >
                    {{ report.reconcile.accounted }} of {{ report.reconcile.conversations }} conversations accounted for{{
                        report.reconcile.ok ? '' : ' · MISMATCH'
                    }}
                </p>
            </template>
        </template>
    </section>
</template>

<style scoped>
/* Its limit and its scroll are the band's: owned by `section-band.ts` — see the note there. */
.trial {
    display: flex;
    flex-direction: column;
    gap: 4px;
    /* Its top rule and the head's bottom rule: owned by AgentRackComponent.vue — see ONE RULE PER BOUNDARY there. */
}
/* `.trial__head`'s look: owned by AgentRackComponent.vue — see the DEVICES head there. */
.trial > .trial__head {
    position: sticky;
    top: 0;
    z-index: 1;
    flex: 0 0 auto;
    background: var(--rack-surface);
}
.trial__tools {
    display: flex;
    gap: 4px;
    padding: 0 6px;
}
.trial__tool[aria-pressed='true'] {
    color: var(--rack-text);
    background: var(--rack-raised);
}
.trial__note {
    margin: 0;
    padding: 0 6px;
    font-size: 11.5px;
    opacity: 0.6;
}
.trial__note--bad {
    color: var(--fui-bad, #ff7b72);
    opacity: 1;
}
.trial__table {
    margin: 0 6px;
    border-collapse: collapse;
    font-size: 12px;
    font-variant-numeric: tabular-nums;
}
.trial__table th,
.trial__table td {
    padding: 2px 6px 2px 0;
    text-align: left;
    vertical-align: top;
}
.trial__table thead th {
    font-size: 10.5px;
    letter-spacing: 0.08em;
    opacity: 0.6;
    font-weight: normal;
}
.trial__table tbody th {
    font-size: 10.5px;
    letter-spacing: 0.08em;
    opacity: 0.7;
    font-weight: normal;
    white-space: nowrap;
}
.trial__figure {
    display: block;
    color: var(--color-accent-green, #93ffd4);
}
.trial__detail {
    display: block;
    font-size: 10.5px;
    opacity: 0.55;
}
.trial__detail--short {
    color: var(--fui-warn, #e3b341);
    opacity: 0.9;
}
</style>
