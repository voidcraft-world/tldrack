<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef } from 'vue';
import {
    MAP_TRIAL_OPENS_MAX,
    type MapPilotSummary,
    type MapTrialBatchReply,
    type MapTrialPlace,
    type MapTrialRating,
    type MapTrialReply,
    type MapTrialRequest,
} from '@tldrack/schemas/map-trial.ts';
import type { MapRecord } from '@tldrack/schemas/project-map.ts';
import { session_address } from '../agent-rack/rack-focus.ts';
import { RACK_PAGE } from '../config/pages.ts';
import { is_valid_session_name } from '../engine/terminal/session-name.ts';
import { new_press } from '../utils/new-press.ts';
import { MapFailure } from './client.ts';
import { map_hash } from './address.ts';
import { matched_sets, mixed_sets, why_unmatched } from './pilot-sets.ts';
import { use_visit } from './pilot-visit.ts';
import { pilot_call } from './pilot-client.ts';

const props = defineProps<{ project: string; standalone?: boolean; selected?: MapRecord | null }>();
const emit = defineEmits<{ recap: [id: string, button: HTMLElement] }>();
const { project } = props;
const visit = use_visit(project);
const controller = new AbortController();
const { signal } = controller;
const state = shallowRef<MapTrialReply>();
const batch = shallowRef<MapTrialBatchReply>();
const summary = shallowRef<MapPilotSummary>();
const inventory = computed(() => batch.value?.inventory ?? state.value?.batch);
const busy = ref('');
const notice = ref('');
const error = ref('');
const confirm = ref(false);
const heading = ref<HTMLElement>();
const position = ref(0);
const turn = computed(() => inventory.value?.reading[position.value]);
function case_ids(id: string) {
    const decision = inventory.value?.decisions.find((item) => item.id === id);
    return decision ? [id, ...decision.investigations.map(([ref]) => ref), ...decision.outcomes.map(([ref]) => ref)] : [id];
}
const exposed = computed(() => new Set(inventory.value?.reading.map((item) => item.case).filter(visit.may_know)));
// Three decisions, one in each view, and the quiet cases. The order is owned by bridge/tldrack/project_map/trial.py, see the note there.
const first_block = computed(() => {
    const decisions = inventory.value?.decisions.filter((item) => item.counts).length ?? 0;
    return Math.min(decisions, state.value?.rules?.views.length ?? 0) + (inventory.value?.quiet.length ?? 0);
});
const mixed = computed(() => {
    const { rules, began_rev } = state.value ?? {};
    return inventory.value && rules && typeof began_rev === 'number' ? mixed_sets(inventory.value, rules.views.length, began_rev) : [];
});
const sets = computed(() => {
    const count = (replay: boolean) => matched_sets(summary.value?.views ?? [], state.value?.rules?.views ?? [], replay);
    return { replay: count(true), fresh: count(false) };
});

function choose_case(event: Event) {
    position.value = (event.target as HTMLSelectElement).selectedIndex;
    if (turn.value) visit.choose(turn.value.case);
    reset_inputs();
}

function toggle_evidence() {
    evidence.value = !evidence.value;
    if (evidence.value && turn.value) visit.mark([turn.value.case]);
}

function show_later(event: Event) {
    if (!(event.target as HTMLDetailsElement).open) return;
    const ids = new Set(batch.value?.later.map((change) => change.id));
    visit.mark(inventory.value?.reading.map((item) => item.case).filter((id) => case_ids(id).some((ref) => ids.has(ref))) ?? []);
}

const result_links = computed(() => {
    const id = turn.value?.case;
    const decision = inventory.value?.decisions.find((item) => item.id === id);
    // A quiet case is itself a result.
    const results = decision?.outcomes ?? inventory.value?.quiet.filter(([ref]) => ref === id) ?? [];
    return results
        .filter(([ref]) => !batch.value?.later.some((change) => change.id === ref && change.what === 'gone'))
        .map(([ref]) => ({ id: ref, href: map_hash({ project, ref, known_at: null, reading: turn.value?.view === 'card' }) }));
});
const places = computed(() => state.value?.places ?? batch.value?.places ?? {});
const case_place = computed(() => turn.value && places.value[turn.value.case]);
const place = computed(() => (case_place.value === 'multiple' ? undefined : case_place.value));
const session_link = computed(() => {
    const session = place.value?.session;
    return session && is_valid_session_name(session) ? session_address(RACK_PAGE, session) : null;
});
const evidence = ref(false);
const show_results = computed(() => !turn.value || evidence.value);
const seconds = ref<number | ''>('');
const opens = ref<number | ''>('');
const chosen = ref<number | ''>('');
const rating = ref<MapTrialRating | ''>('');
const changed = ref('');
const rate_selection = ref(false);
const target = computed(() => (rate_selection.value || !turn.value ? props.selected?.id : turn.value?.case));
const views = { close: 'Ordinary close', card: 'Result card', return: 'Project recap' };
const arms = { brief: 'Ordinary brief', excerpt: 'Assigned excerpt' };
const lacks = {
    choice: 'withdrawn or dismissed',
    investigation: 'no prior investigation',
    outcome: 'no verifiable outcome',
    own_outcome: 'outcome already counted',
};
const later = {
    gone: 'no longer visible',
    decided: 'decided',
    changed: 'changed',
    asked: 'now has a question',
    contradicted: 'contradicted',
    replaced: 'replaced',
};
const omissions = computed(() => {
    const rows = inventory.value?.decisions ?? [];
    return Object.entries(lacks)
        .map(([key, label]) => ({
            label,
            count: rows.filter((row) => row.missing.some((missing) => missing === key)).length,
        }))
        .filter((item) => item.count);
});
const repeated = computed(() => inventory.value?.decisions.filter((row) => row.same_as !== null).length);
const points = (value: number) => (value / 100).toFixed(2);

function short_place(where: MapTrialPlace | 'multiple' | undefined) {
    if (where === 'multiple') return 'Place unknown';
    const name = where?.run ? [where.run, where.step].join(' ').trim() : where?.session;
    if (!name) return 'Place unknown';
    return name.length > 15 ? name.slice(0, 7) + '…' + name.slice(-7) : name;
}

function counted(n: number, one: string, many = one + 's') {
    return n + ' ' + (n === 1 ? one : many);
}

function average_time(total: number, count: number, unit: string) {
    const mean = total / count;
    const seconds = Math.round(mean);
    const minutes = Math.round(mean / 60);
    const hours = Math.floor(minutes / 60);
    let time = seconds < 60 ? `${seconds} s` : `${minutes} min`;
    if (hours) time = `${hours} h` + (minutes % 60 ? ` ${minutes % 60} min` : '');
    return `${time} average across ${counted(count, unit)}`;
}

function context() {
    if (!state.value) throw new Error('Pilot settings are unavailable.');
    return { project, begun: state.value.begun };
}

async function run(wait: string, action: () => Promise<void>, focus = false) {
    if (busy.value) return;
    const opener = document.activeElement;
    busy.value = wait;
    error.value = notice.value = '';
    confirm.value = false;
    summary.value = undefined;
    try {
        await action();
    } catch (failure) {
        if (signal.aborted) return;
        // The pilot's settings could be read, so this bridge knows pilots. It is the rules that it no longer draws by.
        const outdated = failure instanceof MapFailure && failure.code === 'unsupported' && !!state.value?.rules;
        batch.value = state.value = undefined;
        error.value =
            failure instanceof MapFailure && failure.code === 'full'
                ? 'Collection is full. No older entries were removed.'
                : outdated
                  ? 'This pilot began under earlier rules. Reload it, then withdraw it to start again.'
                  : 'Could not confirm the pilot settings or results. Check access and reload before trying again.';
    } finally {
        busy.value = '';
        await nextTick();
        if (!signal.aborted && (focus || error.value)) heading.value?.focus();
        else if (!signal.aborted && opener instanceof HTMLButtonElement && opener.isConnected && document.activeElement === document.body)
            opener.focus({ preventScroll: true });
    }
}

let previous_start: number | undefined;
async function load() {
    const current = await pilot_call({ op: 'trial', project }, signal);
    if (signal.aborted) return;
    const saved = visit.restore(current);
    if (current.begun !== previous_start || !current.rules) {
        reset_inputs();
        pending = undefined;
        position.value = saved;
    }
    previous_start = current.begun;
    if (current.begun !== batch.value?.begun || !current.rules) batch.value = undefined;
    state.value = current;
}

function review(start: boolean) {
    return run(
        'Checking every run in this project…',
        async () => {
            batch.value = await pilot_call({ op: start ? 'begin_trial' : 'trial_batch', ...context() }, signal);
            await load();
            if (batch.value) summary.value = await pilot_call({ op: 'pilot_summary', ...context() }, signal);
        },
        start
    );
}

function toggle(op: 'allow_replies' | 'compare_briefs', on: boolean) {
    return run('Saving the choice…', async () => {
        await pilot_call({ op, on, ...context() }, signal);
        await load();
        notice.value = 'Settings updated. Check evidence for current results.';
    });
}

function sample() {
    return run('Sampling eligible turns…', async () => {
        const result = await pilot_call({ op: 'sample_followup', ...context() }, signal);
        await load();
        notice.value = `Ledger ${result.coverage.state}. Drew ${counted(result.drawn, 'turn')} and found ${counted(result.new_replies, 'new reply', 'new replies')}.`;
    });
}

function withdraw() {
    return run(
        'Removing pilot data…',
        async () => {
            await pilot_call({ op: 'withdraw_trial', ...context() }, signal);
            await load();
            notice.value = state.value?.rules
                ? 'Another pilot has started. Review its settings.'
                : 'Pilot withdrawn. Only the start count remains.';
        },
        true
    );
}

function reset_inputs() {
    seconds.value = opens.value = chosen.value = rating.value = changed.value = '';
    rate_selection.value = false;
    evidence.value = false;
    notice.value = '';
}

// A retry after a lost receipt must reuse the same press.
let pending: MapTrialRequest | undefined;
function save(request: Extract<MapTrialRequest, { op: 'record_exposure' | 'rate_result' }>) {
    return run('Saving locally…', async () => {
        if (pending && 'press' in pending && JSON.stringify({ ...pending, press: request.press }) === JSON.stringify(request))
            request.press = pending.press;
        pending = request;
        const result = await pilot_call(request, signal);
        if ('sampled' in result) {
            notice.value = result.sampled ? 'Reading counted.' : 'Visit saved outside the comparison.';
            seconds.value = opens.value = chosen.value = '';
            visit.finish(result.case);
        } else {
            notice.value = 'Rating updated.';
            rating.value = changed.value = '';
        }
        await load();
        pending = undefined;
    });
}

function record() {
    if (!turn.value || seconds.value === '' || opens.value === '') return;
    void save({
        op: 'record_exposure',
        ...context(),
        press: new_press(),
        ...turn.value,
        seconds: seconds.value,
        opens: opens.value,
        chosen_after: chosen.value === '' ? null : chosen.value,
    });
}
function rate() {
    if (!target.value) return;
    void save({
        op: 'rate_result',
        ...context(),
        press: new_press(),
        record: target.value,
        rating: rating.value || null,
        changed: changed.value === '' ? null : changed.value === 'yes',
    });
}

onMounted(() => run('Reading pilot settings…', load));
onUnmounted(() => controller.abort());
</script>

<template>
    <div class="pilot">
        <h2 ref="heading" tabindex="-1">
            {{ state?.project.label ?? 'Local pilot' }} · {{ state ? (state.rules ? 'On' : 'Off') : 'Settings' }}
        </h2>
        <p role="status">{{ busy || notice }}</p>
        <template v-if="error">
            <p role="alert">{{ error }}</p>
            <button :disabled="!!busy" @click="run('Reading pilot settings…', load, true)">Reload pilot</button>
        </template>
        <template v-if="state">
            <p>
                Only this project on this machine. The rack keeps case IDs, reading times, source counts and optional feedback. Only you see
                the comparison.
            </p>
            <p>Starts so far · {{ state.begun }}. Withdrawing erases the batch and all pilot data except this count.</p>
            <fieldset :disabled="!!busy">
                <legend>Collection</legend>
                <button v-if="!state.rules" @click="review(true)">Start local pilot</button>
                <template v-else>
                    <button @click="review(false)">Check evidence</button>
                    <button v-if="!confirm" @click="confirm = true">Withdraw pilot</button>
                    <template v-else>
                        <button @click="withdraw">Confirm withdrawal and erase data</button>
                        <button @click="confirm = false">Cancel</button>
                    </template>
                </template>
                <p>Starting or checking reads all project runs. Both options below start off.</p>
                <div class="grid">
                    <div>
                        <button
                            role="switch"
                            :aria-checked="state.comparing"
                            :disabled="!state.rules"
                            @click="toggle('compare_briefs', !state.comparing)"
                        >
                            Compare worker briefs · {{ state.comparing ? 'On' : 'Off' }}
                        </button>
                        <p>
                            For eligible changes, randomly assign ordinary briefs or a short map excerpt. Switching off stops new draws and
                            keeps earlier ones.
                        </p>
                    </div>
                    <div>
                        <button
                            role="switch"
                            :aria-checked="state.replies_since !== null"
                            :disabled="!state.rules"
                            @click="toggle('allow_replies', state.replies_since === null)"
                        >
                            Look at later replies · {{ state.replies_since !== null ? 'On' : 'Off' }}
                        </button>
                        <p>
                            On a sample press, draw about half of eligible turns since consent, flagged or not. Classify your next prompt
                            locally from the ledger. Keep a category and turn gap, never its words. Switching off erases these samples.
                        </p>
                        <button v-if="state.replies_since !== null" @click="sample">Sample turns</button>
                    </div>
                </div>
            </fieldset>
            <template v-if="state.rules">
                <p>
                    {{ counted(state.kept.readings, 'reading') }} ·
                    {{ counted(state.kept.ratings, 'feedback entry', 'feedback entries') }} ·
                    {{ counted(state.kept.replied, 'reply', 'replies') }} to
                    {{ counted(state.kept.drawn, 'sampled turn') }}
                </p>
                <p v-if="!batch">Check evidence to refresh the inventory and see the results.</p>
                <section v-if="inventory" aria-label="Decision evidence">
                    <h3>{{ inventory.reading.length ? 'Fixed batch' : 'More evidence needed' }} · revision {{ inventory.rev }}</h3>
                    <p>
                        {{ counted(inventory.found.decisions, 'distinct decision') }} · {{ counted(inventory.found.quiet, 'quiet case') }} ·
                        {{ inventory.workers.counted }} of {{ counted(inventory.workers.recorded, 'worker') }} represented
                    </p>
                    <p v-for="lack in inventory.missing" :key="lack.what">
                        {{ lack.what === 'quiet' ? 'Quiet cases' : 'Decisions' }} · {{ lack.have }} of {{ lack.need }} needed
                    </p>
                    <p v-if="inventory.gap">Some project history is missing.</p>
                    <p v-if="inventory.left_out">{{ counted(inventory.left_out, 'decision') }} omitted from the list.</p>
                    <p v-if="repeated">Duplicate decisions counted with an earlier case · {{ repeated }}</p>
                    <p v-for="item in show_results ? omissions : []" :key="item.label">{{ item.count }} · {{ item.label }}</p>
                    <p v-if="!inventory.reading.length || omissions.some((item) => item.label === lacks.investigation)">
                        Work before the map was enabled has no turn cards. If little work has happened since, decisions may lack an earlier
                        investigation.
                    </p>
                </section>
                <details v-if="turn || props.selected">
                    <summary>Manual feedback</summary>
                    <fieldset :disabled="!!busy">
                        <legend>{{ turn ? 'Comparison reading' : 'Rate a next question' }}</legend>
                        <template v-if="turn && inventory">
                            <p>
                                Read cases in order in the assigned view. Decide whether to pursue, defer or stop and why. Log only readings
                                made for this comparison, and save each before the next case. Leave a skipped case blank.
                            </p>
                            <p v-if="mixed[0]" role="note" class="warning">
                                The first {{ state.rules.views.length }} decisions mix work from before this pilot began (replay) with work
                                since (fresh), so {{ mixed.includes(false) ? 'the first block' : 'this batch' }} cannot give a matched set
                                to compare the views.
                            </p>
                            <p v-if="exposed.size">• marks a case this browser may have given away.</p>
                            <label
                                >Case and view
                                <select :value="position" class="cases" @change="choose_case">
                                    <option v-for="(item, i) in inventory.reading" :key="item.case" :value="i">
                                        {{ exposed.has(item.case) ? '• ' : '' }}{{ i + 1 }} · {{ views[item.view] }} ·
                                        {{ short_place(places[item.case]) }}
                                    </option>
                                </select>
                            </label>
                            <p class="identity">{{ turn.case }}</p>
                            <p v-if="exposed.has(turn.case)" role="note" class="warning">
                                Maybe already shown in this browser. Skip this case if you saw how it ended before deciding.
                            </p>
                            <p v-if="position >= first_block - 1">
                                The first block ends after case {{ first_block
                                }}{{ inventory.reading.length > first_block ? '. Later cases may have been given away' : '' }}.
                            </p>
                            <div v-if="place" class="place">
                                <div v-if="place.run">
                                    <strong>{{ place.run }}</strong>
                                    <span v-if="evidence"> · {{ place.title ?? 'Run title unknown' }}</span>
                                </div>
                                <div v-if="place.step">
                                    <strong>{{ place.step }}</strong>
                                    <span v-if="evidence"> · {{ place.name }}</span>
                                </div>
                                <div v-else-if="place.run">Step unknown</div>
                                <div v-if="place.session">Session · {{ place.session }}</div>
                                {{ new Date(place.at * 1000).toLocaleString() }}
                            </div>
                            <p v-else-if="case_place === 'multiple'">Place unknown. The work spans several steps.</p>
                            <p v-else>Place unknown. No visible step or session identifies this case.</p>
                            <p v-if="turn.view === 'close'">
                                <template v-if="place">
                                    Read the ordinary close in the rack for
                                    {{ place.step ? place.run + ' · ' + place.step : (place.session ?? place.run) }}.
                                    <a v-if="session_link" :href="session_link" target="_blank" rel="noopener">Open session if live</a>
                                </template>
                                <template v-else>Skip this reading if you cannot locate the ordinary close in the rack.</template>
                            </p>
                            <p v-else-if="turn.view === 'return'">
                                <template v-if="standalone">
                                    <span class="recap-note">The recap may reveal other cases.</span>
                                    <button type="button" @click="emit('recap', turn.case, $event.currentTarget as HTMLElement)">
                                        Open project recap
                                    </button>
                                </template>
                                <template v-else>Use the project recap above.</template>
                            </p>
                            <p v-else-if="result_links.length">
                                Read the result card for this case before checking the decision.
                                <a v-for="{ id, href } in result_links" :key="id" target="_blank" rel="noopener" :href="href"
                                    >Result · {{ id }}</a
                                >
                            </p>
                            <p v-else>No result card is available for this case. Skip this reading.</p>
                            <form @submit.prevent="record">
                                <label
                                    >Reading seconds (up to {{ state.rules.seconds }})
                                    <input v-model.number="seconds" type="number" required min="0" :max="state.rules.seconds"
                                /></label>
                                <label
                                    >Sources opened <input v-model.number="opens" type="number" required min="0" :max="MAP_TRIAL_OPENS_MAX"
                                /></label>
                                <label
                                    >Seconds to a justified choice, if any
                                    <input v-model.number="chosen" type="number" min="0" :max="seconds"
                                /></label>
                                <button>Save reading</button>
                            </form>
                            <button :aria-expanded="evidence" @click="toggle_evidence">
                                {{ evidence ? 'Hide evidence' : 'Open the evidence after deciding' }}
                            </button>
                            <p v-if="evidence">
                                These links open the full map and may reveal other cases.
                                <template v-if="turn.view !== 'card'">
                                    <a v-for="{ id, href } in result_links" :key="id" target="_blank" rel="noopener" :href="href"
                                        >Result · {{ id }}</a
                                    >
                                </template>
                                <a target="_blank" rel="noopener" :href="map_hash({ project, ref: turn.case, known_at: null })"
                                    >Check case · {{ turn.case }}</a
                                >
                            </p>
                        </template>
                        <label v-if="props.selected && turn && evidence"
                            ><input v-model="rate_selection" type="checkbox" /> Rate the current selection instead</label
                        >
                        <form v-if="show_results" @submit.prevent="rate">
                            <p>
                                Rate {{ rate_selection || !turn ? props.selected?.title : turn.case }}. A new rating replaces the last one.
                                Saving both fields blank removes it.
                            </p>
                            <label
                                >Next question
                                <select v-model="rating">
                                    <option value="">No rating</option>
                                    <option value="useful">Useful, including a reason to stop</option>
                                    <option value="already_answered">Already answered</option>
                                    <option value="too_vague">Too vague</option>
                                    <option value="missed">Missed something important</option>
                                </select>
                            </label>
                            <label
                                >Did the proposed check change your choice?
                                <select v-model="changed">
                                    <option value="">No answer</option>
                                    <option value="yes">Yes</option>
                                    <option value="no">No</option>
                                </select>
                            </label>
                            <button>Save rating</button>
                        </form>
                    </fieldset>
                </details>
                <template v-if="batch && show_results">
                    <p v-if="!batch.later.length">No later changes recorded.</p>
                    <details v-else :key="turn?.case" @toggle="show_later">
                        <summary>Later changes across all cases · {{ batch.later.length }}</summary>
                        <p v-for="(change, index) in batch.later" :key="index">
                            {{ change.id }} · {{ later[change.what] }} {{ change.rev === null ? '' : '· revision ' + change.rev }}
                        </p>
                    </details>
                </template>
                <template v-if="summary && show_results">
                    <section aria-label="Reading comparison">
                        <h3>{{ counted(summary.reviewed, 'distinct decision') }} reviewed</h3>
                        <p>
                            <strong>Matched sets of decisions · {{ sets.replay }} replay · {{ sets.fresh }} fresh</strong>
                        </p>
                        <p v-if="!sets.replay && !sets.fresh">
                            The views cannot be compared yet: {{ why_unmatched(mixed, summary.over > 0) }}.
                        </p>
                        <p v-else>
                            Compare the views only by the matched readings{{
                                sets.replay && sets.fresh ? ', replay and fresh apart' : sets.replay ? ' in Replay' : ' in Fresh'
                            }}.
                        </p>
                        <p>
                            {{ counted(summary.repeats, 'repeat visit') }} · {{ counted(summary.other, 'other visit') }} ·
                            {{ summary.over }} over the reading limit. All three are excluded.
                        </p>
                        <p>
                            Only first readings in the assigned view count. A matched set is three decisions, all replay or all fresh, with
                            one read in each view. Difficulty may differ. Small batches are inconclusive.
                        </p>
                        <p v-if="state.rules.version > 1">
                            The project recap is always read last in its set, so practice or tiredness can count for or against it. No quiet
                            case is read in it.
                        </p>
                        <div class="grid">
                            <div v-for="row in summary.views" :key="row.view + row.quiet + row.replay">
                                <strong
                                    >{{ views[row.view] }} · {{ row.replay ? 'Replay' : 'Fresh' }} ·
                                    {{ row.quiet ? 'Quiet' : 'Decision' }}</strong
                                >
                                <p>{{ row.read }} of {{ row.assigned }} read · {{ row.assigned - row.read }} missing</p>
                                <template v-if="row.read">
                                    <p v-if="row.read > row.matched">
                                        {{ counted(row.read - row.matched, 'single reading') }} outside a matched set. Not a comparison.
                                    </p>
                                    <p>{{ average_time(row.seconds, row.read, 'reading') }} · {{ counted(row.opens, 'source') }} opened</p>
                                    <p v-if="row.chosen">{{ average_time(row.choice_seconds, row.chosen, 'justified choice') }}</p>
                                    <p v-else>0 justified choices</p>
                                    <p v-if="row.matched">
                                        {{ average_time(row.matched_seconds, row.matched, 'matched reading') }} ·
                                        {{ counted(row.matched_choices, 'justified choice') }}
                                    </p>
                                </template>
                            </div>
                        </div>
                        <h3>Next questions</h3>
                        <p>
                            {{ summary.ratings.useful }} useful (including useful stops) · {{ summary.ratings.already_answered }} already
                            answered · {{ summary.ratings.too_vague }} too vague · {{ summary.ratings.missed }} missed ·
                            {{ counted(summary.ratings.unrated, 'reading') }} without a rating
                        </p>
                        <p v-if="summary.ratings.answered">
                            {{ summary.ratings.changed }} of {{ counted(summary.ratings.answered, 'check') }} changed a choice.
                        </p>
                        <p v-else>No answers about changed choices.</p>
                        <template v-if="state.replies_since !== null">
                            <h3>Later replies · clues only</h3>
                            <p>
                                {{ counted(summary.replies.continuation, 'continuation') }} ·
                                {{ counted(summary.replies.doubt, 'doubt') }} · {{ counted(summary.replies.correction, 'correction') }} ·
                                {{ counted(summary.replies.direction, 'direction') }} · {{ summary.replies.unknown }} unclear ·
                                {{ summary.replies.missing }} no reply yet
                            </p>
                            <p>These guesses can be wrong. Silence carries no verdict.</p>
                        </template>
                    </section>
                    <section aria-label="Worker comparison">
                        <h3>Worker briefs</h3>
                        <p>
                            {{ summary.no_match }} without a match, including unopened projects ·
                            {{ counted(summary.failed, 'failed or slow lookup') }}. Both are outside the comparison.
                        </p>
                        <div class="grid">
                            <div v-for="(label, arm) in arms" :key="arm">
                                <strong>{{ label }} · {{ summary[arm].assigned }} assigned</strong>
                                <p v-if="!summary[arm].exposure">Excerpt delivery and map lookups are unknown.</p>
                                <template v-else>
                                    <p>
                                        Steps with a map lookup{{ arm === 'brief' ? ' (crossover)' : '' }} ·
                                        {{ summary[arm].exposure.lookup }}
                                    </p>
                                    <p v-if="summary[arm].exposure.sized">
                                        Measured first deliveries · {{ summary[arm].exposure.sized }} ·
                                        {{ counted(summary[arm].exposure.bytes, 'UTF-8 byte') }} total
                                    </p>
                                    <p v-if="arm === 'excerpt' && summary[arm].assigned > summary[arm].exposure.sized">
                                        Delivery unconfirmed for {{ summary[arm].assigned - summary[arm].exposure.sized }} of
                                        {{ counted(summary[arm].assigned, 'assignment') }} without a recorded size.
                                    </p>
                                </template>
                                <p>
                                    {{ counted(summary[arm].questions, 'question') }} in
                                    {{ counted(summary[arm].observed, 'observed step') }}
                                </p>
                                <p>{{ counted(summary[arm].missing, 'missing outcome') }}</p>
                                <p v-if="summary[arm].known">
                                    {{ counted(summary[arm].corrected, 'correction') }} after first ready in
                                    {{ counted(summary[arm].known, 'known outcome') }}
                                </p>
                                <p>
                                    {{ counted(summary[arm].checked, 'step') }} with CI results · {{ summary[arm].repeated }} failed on
                                    multiple commits
                                </p>
                                <p v-if="summary[arm].timed">
                                    Spawn to verification · {{ average_time(summary[arm].seconds, summary[arm].timed, 'step') }}
                                </p>
                                <p v-else>No verified times</p>
                                <p v-if="summary.findings_on">
                                    {{ counted(summary[arm].problems, 'repeated problem') }} reported across steps
                                </p>
                                <p v-if="summary.reviews_on">
                                    {{ summary[arm].priced ? '$' + (summary[arm].micro_usd / 1e6).toFixed(4) : 'Unknown cost' }} · list
                                    price available for {{ summary[arm].priced }} of
                                    {{ counted(summary[arm].reviews, 'visible step review') }}
                                </p>
                            </div>
                        </div>
                        <p v-if="!summary.findings_on">Repeat reports unavailable while shared memory is off.</p>
                        <p v-if="!summary.reviews_on">Review costs unavailable while reviews are off.</p>
                        <p>Worker session costs are unknown. Unequal check coverage can hide problems.</p>
                        <p v-if="!summary.difference">Inconclusive. A correction rate needs known outcomes on both sides.</p>
                        <template v-else>
                            <p>
                                Correction rate difference (excerpt minus ordinary) · {{ points(summary.difference.points) }} percentage
                                points. Approximate 95% interval from {{ points(summary.difference.low) }} to
                                {{ points(summary.difference.high) }} points, treating steps as independent.
                            </p>
                            <p v-if="summary.difference.least !== null && summary.difference.most !== null">
                                Leaving out one run at a time gives {{ points(summary.difference.least) }} to
                                {{ points(summary.difference.most) }} points across {{ summary.difference.usable }} of
                                {{ counted(summary.difference.runs, 'omission') }}.
                            </p>
                            <p v-else>Too few runs to check sensitivity.</p>
                            <p v-if="summary.difference.low <= 0 && summary.difference.high >= 0">
                                Inconclusive. The interval includes zero. That does not establish no effect.
                            </p>
                            <p v-else>Exploratory difference only. Missing outcomes and shared runs can change this result.</p>
                        </template>
                    </section>
                </template>
            </template>
        </template>
    </div>
</template>

<style scoped>
.pilot {
    margin: 8px 14px;
    padding: 16px;
    border: 1px solid var(--line);
    background: var(--rack-base);
    overflow-wrap: anywhere;
}
/* A closed select cuts what does not fit, and its text ends in the step. The system font can be a wide one (DejaVu Sans needs 267 px
   for a usual case), so on a phone it takes the padding of its fieldset too, 10 px on each side. */
.pilot select.cases {
    display: block;
    width: calc(100% + 20px);
    max-width: none;
    margin-inline: -10px;
    padding-inline: 6px;
    font:
        500 14px/1.4 system-ui,
        sans-serif;
}
.recap-note {
    display: block;
}
.warning {
    border-left: 3px solid var(--fui-accent);
    padding: 10px;
    background: var(--lit);
}
.identity {
    margin-top: 0;
    font: 14px var(--fui-mono);
}
.place {
    padding: 10px;
    background: var(--rack-surface);
    border-left: 2px solid var(--fui-accent);
}
.pilot p {
    max-width: 80ch;
}
.grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 19rem), 1fr));
    gap: 10px;
}
.grid > div {
    padding: 12px;
    background: var(--rack-surface);
    border-left: 2px solid var(--line);
}
fieldset {
    margin: 12px 0;
    padding: 10px;
    border: 1px solid var(--line);
    min-width: 0;
}
h3,
legend {
    color: var(--fui-accent);
    font-weight: 700;
    margin: 12px 0 4px;
}
button,
summary,
select,
input {
    min-height: 44px;
    margin: 4px 6px 4px 0;
    max-width: 100%;
}
summary {
    cursor: pointer;
    padding: 10px 0;
}
button[aria-checked='true'] {
    background: var(--lit);
    border-color: var(--fui-accent);
}
button:disabled,
fieldset:disabled button {
    cursor: default;
    opacity: 0.7;
}
label {
    display: block;
}
.pilot a {
    display: block;
    color: var(--fui-accent);
    padding: 8px 0;
}
input {
    color: inherit;
    background: var(--rack-surface);
    border: 1px solid var(--line);
    vertical-align: middle;
}
</style>
