<script setup lang="ts">
/**
 * What FIX would start, above the list (`FixDesk.vue`): how many agents, where, how many at once, and that they use the
 * operator's plan. START is the one press that starts them. What is ticked and what is sent: owned by `fix-rows.ts`. What an
 * answer means, and why a lost one is only sent again by a press: owned by `fix-jobs.ts`. Where a problem and a lesson differ:
 * `fix-words.ts`.
 *
 * WHERE is asked once, when the box opens. One whose repository the bridge cannot tell is left out until the operator
 * chooses one, and any other choice is theirs too.
 *
 * THEN MERGE AND RESOLVE is one switch for every job of the press, and START says it. It is there for problems, with a bridge that
 * can. What it means for these repositories is said before START can be pressed, so GitHub is asked first whether they have checks,
 * and only while the switch is on. The last START's choice is the next one's.
 *
 * Every text here is from some session: interpolated, never bound as HTML.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';

import type { FixLimitReply, FixStart } from '@tldrack/schemas/fixes.ts';

import { new_press, send_starts, sent_text, type FixJobs, type SentStarts, type Suggested } from './fix-jobs.ts';
import {
    pick_start,
    read_picks,
    repository_name,
    start_presses,
    start_rows,
    start_text,
    type FixSubject,
    type StartPicks,
    type StartRow,
    type SubjectFix,
} from './fix-rows.ts';
import { finish_text, keep_then_merge, read_then_merge, type RepositoryChecks } from './fix-finish.ts';
import type { FixWords } from './fix-words.ts';
import FixLimit from './FixLimit.vue';
import { counted, one_line } from './problems-view.ts';

const props = defineProps<{
    words: FixWords;
    /** The subjects that FIX was pressed for. */
    ids: readonly string[];
    subjects: readonly FixSubject[];
    fixes: ReadonlyMap<string, SubjectFix>;
    /** What is said beside each pull request, by its link. */
    landed: ReadonlyMap<string, string>;
    /** Null while the bridge has not said. */
    limit: FixLimitReply['limit'] | null;
    /** A press is out, from here or from elsewhere on the page. */
    acting: boolean;
    start: FixJobs['start'];
    suggest: FixJobs['suggest'];
    checks: FixJobs['checks'];
}>();
const emit = defineEmits<{ close: []; limit: [limit: number]; queued: [ids: readonly string[]]; done: [text: string] }>();

let gone = false;
onBeforeUnmount(() => (gone = true));

// ── where ────────────────────────────────────────────────────────────────────

const NOWHERE: Suggested = { repositories: [], by_id: new Map(), can_finish: false };
const suggested = shallowRef(NOWHERE);
const asking = ref(true);
const ask_error = ref('');
async function ask(): Promise<void> {
    asking.value = true;
    ask_error.value = '';
    const answer = await props.suggest(props.ids);
    if (gone) return;
    asking.value = false;
    if (answer.ok) suggested.value = answer.suggested;
    else ask_error.value = answer.error;
}
const title = ref<HTMLElement | null>(null);
onMounted(() => {
    // The next press is to be a new one, so the focus is not put on START.
    title.value?.focus();
    void ask();
});
const repositories = computed(() => suggested.value.repositories);
const name_of = (key: string): string => repository_name(key, repositories.value);

// ── the list ─────────────────────────────────────────────────────────────────

const picks = shallowRef<StartPicks>(new Map());
const rows = computed(() =>
    start_rows(props.ids, props.subjects, props.fixes, suggested.value.by_id, picks.value, props.words, props.landed)
);
const ticked = computed(() => rows.value.filter((row) => row.ticked));
const nowhere = computed(() => rows.value.filter((row) => row.taken === null && row.repository === null));
// What is drawn is what the operator reads, so a tick is about that.
watch(
    () => rows.value.map(({ id }) => id).join(),
    () => (picks.value = read_picks(props.ids, props.subjects, picks.value)),
    { immediate: true }
);
function tick(row: StartRow, event: Event): void {
    picks.value = pick_start(row, { on: (event.target as HTMLInputElement).checked }, picks.value);
}
function choose(chosen: readonly StartRow[], event: Event): void {
    const repository = (event.target as HTMLSelectElement).value;
    if (repository) picks.value = chosen.reduce((held, row) => pick_start(row, { repository }, held), picks.value);
}

// ── then merge ───────────────────────────────────────────────────────────────

const wanted = ref(read_then_merge());
const can_finish = computed(() => props.words.kind === 'problem' && suggested.value.can_finish);
const then_merge = computed(() => can_finish.value && wanted.value);
const places = computed(() => [...new Set(ticked.value.flatMap(({ repository }) => repository ?? []))]);
const known_checks = shallowRef<RepositoryChecks>(new Map());
/** Repositories that nobody has asked about yet, or whose answer is still out. */
const unasked = computed(() => (then_merge.value ? places.value.filter((key) => !known_checks.value.has(key)) : []));
const asking_checks = ref(false);
async function ask_checks(): Promise<void> {
    if (asking_checks.value) return;
    asking_checks.value = true;
    while (unasked.value.length && !gone) known_checks.value = new Map([...known_checks.value, ...(await props.checks(unasked.value))]);
    asking_checks.value = false;
}
watch(unasked, (keys) => {
    if (keys.length) void ask_checks();
});

// ── START ────────────────────────────────────────────────────────────────────

const sending = ref(false);
const sent = shallowRef<SentStarts | null>(null);
const rest = computed(() => sent.value?.stopped?.rest ?? []);
/** A press that was not answered whole is ended before another is made. */
const locked = computed(() => sending.value || rest.value.length > 0);
const line_of = (id: string): string => props.subjects.find((subject) => subject.id === id)?.line ?? id;

async function send(presses: readonly FixStart[], before?: SentStarts): Promise<void> {
    if (sending.value || props.acting || !presses.length) return;
    sending.value = true;
    const now = await send_starts(presses, async (press) => (gone ? null : props.start(press)), before);
    if (gone) return;
    sending.value = false;
    sent.value = now;
    emit('queued', now.queued);
    if (!now.stopped && !now.left.length) return emit('done', `${counted(now.queued.length, props.words.job)} queued.`);
    // The button was disabled meanwhile.
    await nextTick();
    if (document.activeElement === document.body) title.value?.focus();
}
function start_ticked(): Promise<void> {
    if (can_finish.value) keep_then_merge(wanted.value);
    return send(start_presses(rows.value, new_press, then_merge.value));
}
const send_again = (): Promise<void> => send(rest.value, sent.value ?? undefined);
</script>

<template>
    <section class="start problems__box" :aria-label="`Start: ${words.go}`">
        <header class="start__head problems__acts">
            <h3 ref="title" class="start__title" tabindex="-1">{{ words.go }} {{ counted(ids.length, words.kind) }}</h3>
            <button type="button" class="rack-panel-action" data-act="close-start" :disabled="sending" @click="emit('close')">CLOSE</button>
        </header>
        <p class="start__what">
            {{ asking ? 'Looking for the repository of each…' : start_text(rows, limit, repositories) }}
            Each agent is a session of its own and uses your plan. {{ words.does }}
            {{ then_merge ? '' : words.leaves }}
        </p>
        <p v-if="ask_error" class="start__note--warn" role="status">
            Could not ask where these would be fixed: {{ ask_error }}.
            <button type="button" class="rack-panel-action" data-act="ask-where" @click="ask">ASK AGAIN</button>
        </p>
        <p v-else-if="!asking && !repositories.length" class="start__note--warn" role="status">
            The rack serves no repository that a job can work in. The worktree plugin has them.
        </p>
        <div v-if="can_finish" class="start__merge">
            <label class="start__line">
                <input v-model="wanted" type="checkbox" data-act="then-merge" :disabled="locked" aria-describedby="start-merge" />
                <span>Then merge and resolve</span>
            </label>
            <p id="start-merge" class="start__meta" role="status">
                <template v-if="then_merge">
                    {{
                        unasked.length
                            ? 'Asking GitHub whether pull requests there get checks…'
                            : finish_text(places, known_checks, name_of)
                    }}
                </template>
            </p>
        </div>
        <div class="problems__acts">
            <button
                v-if="rest.length"
                type="button"
                class="rack-panel-action start__go"
                data-act="send-again"
                :disabled="sending || acting"
                @click="send_again"
            >
                SEND AGAIN
            </button>
            <button
                v-else
                type="button"
                class="rack-panel-action start__go"
                data-act="start-fixes"
                :disabled="sending || acting || asking || !ticked.length || unasked.length > 0"
                @click="start_ticked"
            >
                {{ sending ? 'STARTING…' : `START ${ticked.length}${then_merge ? ' · THEN MERGE' : ''}` }}
            </button>
            <FixLimit v-if="limit !== null" :limit="limit" :disabled="sending || acting" @limit="emit('limit', $event)" />
            <label v-if="nowhere.length > 1 && repositories.length" class="start__where">
                {{ counted(nowhere.length, words.kind) }} without a repository:
                <select class="rack-panel-input" data-act="where-all" :disabled="locked" @change="choose(nowhere, $event)">
                    <option value="">choose one for all</option>
                    <option v-for="key in repositories" :key="key" :value="key">{{ name_of(key) }}</option>
                </select>
            </label>
        </div>
        <p v-if="sent" class="start__said" :class="{ 'start__note--warn': sent.stopped || sent.left.length }" role="status">
            {{ sent_text(sent, line_of, words) }}
        </p>
        <ul class="start__rows">
            <li v-for="row in rows" :key="row.id" class="start__row" :data-start="row.id">
                <label class="start__line">
                    <input
                        type="checkbox"
                        :checked="row.ticked"
                        :disabled="locked || row.taken !== null || row.repository === null"
                        @change="tick(row, $event)"
                    />
                    <span>{{ row.subject.line }}</span>
                </label>
                <span v-if="row.taken" class="start__meta">{{ row.taken }}</span>
                <select
                    v-else-if="repositories.length"
                    class="rack-panel-input start__pick"
                    :class="{ 'start__note--warn': row.repository === null }"
                    :aria-label="`Repository: ${one_line(row.subject.line, 80)}`"
                    :value="row.repository ?? ''"
                    :disabled="locked"
                    @change="choose([row], $event)"
                >
                    <option v-if="row.repository === null" value="">choose a repository</option>
                    <option v-for="key in repositories" :key="key" :value="key">{{ name_of(key) }}</option>
                </select>
                <span v-if="row.waits" class="start__meta">{{ row.waits }}</span>
                <span v-if="row.changed" class="start__meta start__note--warn">
                    Changed since you opened this list: {{ row.changed }}. Tick it to fix it as it is now.
                </span>
            </li>
        </ul>
    </section>
</template>

<style scoped>
.start__head {
    justify-content: space-between;
}
.start__title {
    margin: 0;
    font-size: 1em;
    font-weight: 600;
}
.start__what {
    margin: 6px 0 10px;
}
.start__go {
    border-color: var(--fui-accent);
    color: var(--rack-text);
}
.start__said,
.start__meta {
    overflow-wrap: anywhere;
}
.start__meta {
    color: var(--rack-muted);
    font-size: 0.85em;
}
.start__merge {
    margin: 0 0 10px;
}
.start__merge .start__meta {
    margin: 2px 0 0 24px;
}
.start .start__note--warn {
    color: var(--fui-warn);
}
.start__where {
    display: inline-flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
}
.start select {
    width: auto;
    max-width: 100%;
}
.start__rows {
    max-height: 50vh;
    margin: 8px 0 0;
    padding: 0;
    overflow: auto;
    list-style: none;
}
.start__row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 12px;
    padding: 6px 0;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 25%, transparent);
}
.start__line {
    display: flex;
    flex: 1 1 320px;
    gap: 8px;
    min-width: 0;
    line-height: 1.4;
    overflow-wrap: anywhere;
}
.start__line input {
    flex: none;
    width: 16px;
    margin: 3px 0 0;
    align-self: flex-start;
    accent-color: var(--fui-accent);
}
@media (max-width: 599.98px) {
    .start__line {
        flex-basis: 100%;
        align-items: center;
        min-height: 44px;
    }
    .start__line input {
        width: 20px;
        height: 20px;
        margin: 0;
        align-self: center;
    }
    .start__pick {
        flex: 1 1 100%;
    }
}
</style>
