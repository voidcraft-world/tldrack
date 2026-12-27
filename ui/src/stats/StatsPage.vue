<script setup lang="ts">
/**
 * STATS: what TLDRack itself uses, on one page: the model calls it makes for itself, how often it asks Laya, and the
 * CPU and memory of its own processes. Beside them, for scale, what the operator's sessions cost.
 *
 * It reads one route, `GET /stats`, when it opens and once a minute while it is looked at: the bridge samples itself
 * once a minute, so a faster poll would only add to the load it draws. What each number counts, and what it leaves out:
 * owned by `bridge/tldrack/rack_stats.py` and `rack_load.py` — see the notes there.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { STATS_ROUTE, stats_schema, type Stats } from '@tldrack/schemas/stats.ts';

import { RACK_PAGE, SETTINGS_PAGE } from '../config/pages.ts';
import { bridge_read, type BridgeFailure } from '../settings/bridge-call.ts';
import { format_bytes } from '../utils/format-bytes.ts';
import StatsChart from './StatsChart.vue';
import {
    account_lines,
    call_chart,
    call_lines,
    call_totals,
    CALL_METRICS,
    fmt_compact,
    fmt_count,
    fmt_mb,
    fmt_percent,
    fmt_seconds,
    fmt_usd,
    laya_chart,
    laya_totals,
    load_chart,
    load_now,
    PART_LABELS,
    session_cost,
    type CallMetric,
} from './stats-model.ts';

const POLL_MS = 60_000;
/** Laya's ledger is counted on the way, which can take a few seconds over a long range. */
const TIMEOUT_MS = 20_000;
const RANGES = [7, 30, 90];

const page = (name: string): string => new URL(name, window.location.href).href;

const days = ref(RANGES[0]);
const metric = ref<CallMetric>('calls');
const stats = ref<Stats | null>(null);
const failure = ref<BridgeFailure | null>(null);

let asked = 0;
async function read(): Promise<void> {
    const mine = ++asked;
    const result = await bridge_read(`${STATS_ROUTE}?days=${days.value}`, stats_schema, 'stats', TIMEOUT_MS);
    if (mine !== asked) return; // the range changed on the way: a newer read answers for it
    failure.value = result.ok ? null : result;
    if (result.ok) stats.value = result.data;
}
watch(days, () => void read());

let timer: number | null = null;
function on_visible(): void {
    if (!document.hidden) void read();
}
onMounted(() => {
    void read();
    timer = window.setInterval(on_visible, POLL_MS);
    document.addEventListener('visibilitychange', on_visible);
});
onBeforeUnmount(() => {
    if (timer !== null) window.clearInterval(timer);
    document.removeEventListener('visibilitychange', on_visible);
});

const failed_line = computed(() => {
    if (failure.value === null) return '';
    if (failure.value.kind === 'missing') return 'The running bridge is older than this page. Restart it to start counting.';
    if (failure.value.kind === 'unreachable') return 'The bridge is not answering. This page tries again every minute.';
    return failure.value.error;
});

const FAMILIES: Record<string, string> = { haiku: 'Haiku', sonnet: 'Sonnet', opus: 'Opus', fable: 'Fable' };
const view = computed(() => {
    const read_stats = stats.value;
    if (read_stats === null) return null;
    return {
        totals: call_totals(read_stats.calls),
        sessions: session_cost(read_stats),
        laya: laya_totals(read_stats),
        now: load_now(read_stats),
        parts: read_stats.load.now?.parts ?? [],
        lines: call_lines(read_stats),
        accounts: account_lines(read_stats),
        laya_chart: laya_chart(read_stats),
        cpu_chart: load_chart(read_stats, 'cpu'),
        memory_chart: load_chart(read_stats, 'memory'),
        namer: read_stats.namer === null ? 'off' : (FAMILIES[read_stats.namer] ?? read_stats.namer),
        since:
            read_stats.since === null
                ? null
                : new Date(read_stats.since * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }),
    };
});
const calls_chart = computed(() => (stats.value ? call_chart(stats.value, metric.value) : { stops: [], series: [] }));
const used = (window: { used_percentage: number } | undefined): string => (window ? fmt_percent(window.used_percentage) : '–');
</script>

<template>
    <div class="nv-board stats">
        <header class="nv-head fui-panel">
            <span class="fui-corner tl"></span><span class="fui-corner br"></span>
            <h1 class="fui-techtext stats__title">STATS</h1>
            <div class="stats__pick" role="group" aria-label="Range">
                <button v-for="range in RANGES" :key="range" type="button" :aria-pressed="days === range" @click="days = range">
                    {{ range }} days
                </button>
            </div>
            <span class="stats__grow"></span>
            <a class="board-btn" :href="page(RACK_PAGE)" title="Back to the rack"
                ><span class="fui-corner tl"></span><span class="fui-corner br"></span>RACK</a
            >
        </header>

        <p v-if="failure" class="fui-callout fui-callout--warn stats__line" role="alert">
            {{ failed_line }} <template v-if="stats">What is below is the last answer.</template>
        </p>
        <p v-else-if="stats === null" class="st-empty" role="status">Reading…</p>
        <p v-if="stats && !stats.recording" class="fui-callout stats__line">
            Nothing new is being counted. Switch on <b>Rack stats</b> in
            <a :href="`${page(SETTINGS_PAGE)}#features`">Settings → Features</a>.
        </p>

        <main v-if="stats && view" class="stats__body">
            <dl class="st-tiles">
                <div class="st-tile">
                    <dt>TLDRack’s own model calls</dt>
                    <dd>
                        <b>{{ fmt_count(view.totals.calls) }}</b>
                        <span>{{ fmt_compact(view.totals.tokens) }} tokens · {{ fmt_count(view.totals.failed) }} failed</span>
                    </dd>
                </div>
                <div
                    class="st-tile"
                    title="What these calls would cost at list price. They run on your subscription, so this is not a charge."
                >
                    <dt>At list price</dt>
                    <dd>
                        <b>{{ fmt_usd(view.totals.list_usd) }}</b>
                        <span v-if="view.sessions"
                            >your sessions: {{ fmt_usd(view.sessions.list_usd) }} over {{ view.sessions.days }}
                            {{ view.sessions.days === 1 ? 'day' : 'days' }}</span
                        >
                        <span v-else>no session cost on record</span>
                    </dd>
                </div>
                <div class="st-tile">
                    <dt>Laya calls</dt>
                    <dd>
                        <b>{{ view.laya ? fmt_count(view.laya.calls) : '–' }}</b>
                        <span v-if="!view.laya">Laya is not mounted</span>
                        <span v-else-if="view.laya.mean_ms !== null"
                            >{{ fmt_seconds(view.laya.mean_ms) }} on average, on this computer</span
                        >
                        <span v-else>none in this range</span>
                    </dd>
                </div>
                <div class="st-tile" title="100% is one core kept busy for the whole minute.">
                    <dt>CPU, last minute</dt>
                    <dd>
                        <b>{{ view.now ? fmt_percent(view.now.cpu_percent) : '–' }}</b>
                        <span v-if="!view.now">ready a minute after the bridge starts</span>
                        <span v-else-if="view.now.cpu_share !== null"
                            >of one core · {{ fmt_percent(view.now.cpu_share) }} of this computer</span
                        >
                        <span v-else>of one core</span>
                    </dd>
                </div>
                <div class="st-tile">
                    <dt>Memory now</dt>
                    <dd>
                        <b>{{ view.now ? format_bytes(view.now.rss_bytes) : '–' }}</b>
                        <span v-if="view.now && view.now.memory_share !== null"
                            >{{ fmt_percent(view.now.memory_share) }} of this computer</span
                        >
                    </dd>
                </div>
            </dl>

            <StatsChart
                title="TLDRack’s own model calls, by day"
                kind="bars"
                :data="calls_chart"
                :format="CALL_METRICS[metric].format"
                empty="No call in this range yet. Session names, reviews and branch briefs are counted here as they run."
            >
                <template #controls>
                    <div class="stats__pick" role="group" aria-label="Measure">
                        <button
                            v-for="(entry, key) in CALL_METRICS"
                            :key="key"
                            type="button"
                            :aria-pressed="metric === key"
                            @click="metric = key"
                        >
                            {{ entry.label }}
                        </button>
                    </div>
                </template>
            </StatsChart>

            <div class="stats__pair">
                <section class="st-chart" aria-label="Accounts">
                    <header class="st-chart__head"><h2>Accounts</h2></header>
                    <div class="st-scroll" tabindex="0" role="region" aria-label="Accounts, as a table">
                        <table class="st-table">
                            <thead>
                                <tr>
                                    <th scope="col">Account</th>
                                    <th scope="col" class="st-num">TLDRack’s calls</th>
                                    <th scope="col" class="st-num">List price</th>
                                    <th scope="col" class="st-num" title="Of the account’s 5-hour limit, by everything that uses it">
                                        5 h used
                                    </th>
                                    <th scope="col" class="st-num" title="Of the account’s weekly limit, by everything that uses it">
                                        Week used
                                    </th>
                                </tr>
                            </thead>
                            <tbody>
                                <tr v-for="{ account, totals } in view.accounts" :key="account.id">
                                    <th scope="row">{{ account.label }}</th>
                                    <td class="st-num">{{ fmt_count(totals.calls) }}</td>
                                    <td class="st-num">{{ fmt_usd(totals.list_usd) }}</td>
                                    <td class="st-num">{{ used(account.usage?.five_hour) }}</td>
                                    <td class="st-num">{{ used(account.usage?.seven_day) }}</td>
                                </tr>
                            </tbody>
                        </table>
                    </div>
                </section>
                <section class="st-chart" aria-label="Calls by model">
                    <header class="st-chart__head">
                        <h2>Calls by model</h2>
                        <span class="stats__aside" title='settings.json, `session_namer`: true is Haiku, or name a family such as "opus"'
                            >Session names: {{ view.namer }}</span
                        >
                    </header>
                    <p v-if="view.lines.length === 0" class="st-empty">No call in this range.</p>
                    <div v-else class="st-scroll" tabindex="0" role="region" aria-label="Calls by model, as a table">
                        <table class="st-table">
                            <thead>
                                <tr>
                                    <th scope="col">For</th>
                                    <th scope="col">Model</th>
                                    <th scope="col" class="st-num">Calls</th>
                                    <th scope="col" class="st-num">Tokens</th>
                                    <th scope="col" class="st-num">List price</th>
                                    <th scope="col" class="st-num">Average</th>
                                </tr>
                            </thead>
                            <tbody>
                                <tr v-for="line in view.lines" :key="`${line.feature} ${line.model}`">
                                    <th scope="row">{{ line.feature }}</th>
                                    <td>{{ line.model }}</td>
                                    <td class="st-num">{{ fmt_count(line.calls) }}</td>
                                    <td class="st-num">{{ fmt_compact(line.tokens) }}</td>
                                    <td class="st-num">{{ fmt_usd(line.list_usd) }}</td>
                                    <td class="st-num">{{ fmt_seconds(line.ms / line.calls) }}</td>
                                </tr>
                            </tbody>
                        </table>
                    </div>
                </section>
            </div>

            <StatsChart
                title="Laya calls, by day"
                kind="bars"
                :data="view.laya_chart"
                :format="fmt_count"
                :empty="view.laya ? 'Laya was not asked in this range.' : 'Laya is not mounted on this bridge.'"
            />

            <div class="stats__pair">
                <StatsChart
                    title="CPU, in percent of one core"
                    kind="lines"
                    :data="view.cpu_chart"
                    :format="fmt_percent"
                    :step="stats.load.step"
                    empty="The first reading comes a minute after the bridge starts."
                />
                <StatsChart
                    title="Memory"
                    kind="lines"
                    :data="view.memory_chart"
                    :format="fmt_mb"
                    :step="stats.load.step"
                    empty="The first reading comes a minute after the bridge starts."
                />
            </div>

            <footer class="stats__notes">
                <p v-if="view.parts.length > 0">
                    Processes now:
                    <template v-for="(part, i) in view.parts" :key="part.part"
                        >{{ i > 0 ? ' · ' : '' }}{{ PART_LABELS[part.part] }} {{ part.processes }}</template
                    >. Terminals are the panes you have open here; helpers are the short commands the bridge runs, such as git.
                </p>
                <p>
                    Your agents’ own CPU and memory are not in these numbers, and neither is this browser tab. Memory shared by two
                    processes is counted in both, so the total reads a little high.
                </p>
                <p v-if="view.since">Counting since {{ view.since }}. Kept for 90 days, on this computer only.</p>
            </footer>
        </main>
    </div>
</template>
