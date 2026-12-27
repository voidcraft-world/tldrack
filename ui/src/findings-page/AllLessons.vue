<script setup lang="ts">
/**
 * Every lesson, whatever became of it, and the runs that were read: what waits is a card already, so this is where an old one is
 * found. A search looks through what a lesson says, its evidence's reason, its repository, its links and its state. A press opens it as the
 * card. What is searched: owned by `lesson-cards.ts`.
 *
 * Runs that are over are read only once their part is opened (`agent-rack/lessons-client.ts`).
 */
import { computed, ref, watch } from 'vue';

import { closed_ago } from '../agent-rack/ago.ts';
import type { LessonsRuns } from '../agent-rack/lessons-client.ts';
import { recurring_text, run_reading } from '../agent-rack/lessons-view.ts';
import CodeText from './CodeText.vue';
import { repository_name } from './fix-rows.ts';
import { run_card, said_ago, search_cards, stage_counts, stage_word, type CardStage, type LessonCard } from './lesson-cards.ts';
import { at_least, one_line } from './problems-view.ts';

/** Rows drawn at once: a store holds up to two thousand lessons. */
const ROWS_STEP = 100;

const props = defineProps<{
    lessons: readonly LessonCard[];
    whole: boolean;
    current: string | null;
    /** Null until they are asked for. */
    runs: LessonsRuns | null;
}>();
const emit = defineEmits<{ open: [key: string]; read_runs: []; more_runs: [] }>();

const query = ref('');
/** One state, or null for all of them. */
const stage = ref<CardStage | null>(null);
const found = computed(() => search_cards(props.lessons, query.value));
const states = computed(() => stage_counts(found.value));
const listed = computed(() => found.value.filter((card) => stage.value === null || card.stage === stage.value));
const most = ref(ROWS_STEP);
watch([query, stage], () => (most.value = ROWS_STEP));

const ago = (at: number): string => said_ago(closed_ago(at, Date.now()));
const keys = computed(() => [...new Set(props.lessons.map(({ lesson }) => lesson.repository))]);
const rows = computed(() =>
    listed.value.slice(0, most.value).map((card) => ({
        card,
        line: one_line(card.line),
        meta: [recurring_text(card.lesson), repository_name(card.lesson.repository, keys.value), ago(card.lesson.updated_at)]
            .filter(Boolean)
            .join(' · '),
    }))
);
const run_rows = computed(() => (props.runs?.runs ?? []).map((run) => ({ card: run_card(run), run, reading: run_reading(run) })));
function toggle_runs(event: Event): void {
    if ((event.target as HTMLDetailsElement).open && props.runs === null) emit('read_runs');
}
</script>

<template>
    <details class="lessons__fold" data-fold="all">
        <summary>ALL LESSONS · {{ at_least(lessons.length, whole) }}</summary>
        <input
            v-model="query"
            class="all__search rack-panel-input"
            type="search"
            aria-label="Search the lessons"
            placeholder="Search the lessons"
            autocomplete="off"
            spellcheck="false"
        />
        <div class="lessons__acts all__states" role="group" aria-label="Which lessons">
            <button type="button" class="rack-panel-action" data-state="all" :aria-pressed="stage === null" @click="stage = null">
                ALL · {{ at_least(found.length, whole) }}
            </button>
            <button
                v-for="one in states"
                :key="one.stage"
                type="button"
                class="rack-panel-action"
                :data-state="one.stage"
                :aria-pressed="stage === one.stage"
                @click="stage = stage === one.stage ? null : one.stage"
            >
                {{ stage_word(one.stage).toUpperCase() }} · {{ one.count }}
            </button>
        </div>
        <p v-if="!rows.length" class="lessons__note" role="status">
            {{
                query.trim() || stage
                    ? 'No lesson here has all of these words.'
                    : 'No lessons yet. REFLECT on a finished run drafts one, when it has something to teach.'
            }}
        </p>
        <ul v-else class="all__rows">
            <li v-for="{ card, line, meta } in rows" :key="card.key">
                <button
                    type="button"
                    class="all__row"
                    :data-lesson="card.key"
                    :aria-current="card.key === current ? 'true' : undefined"
                    @click="emit('open', card.key)"
                >
                    <span class="lesson-state" :data-hue="card.hue">{{ card.word }}</span>
                    <span class="all__line"><CodeText :text="line" /></span>
                    <span class="lessons__meta all__meta">{{ meta }}</span>
                </button>
            </li>
        </ul>
        <button v-if="listed.length > most" type="button" class="rack-panel-action" data-act="more-lessons" @click="most += ROWS_STEP">
            SHOW MORE · {{ listed.length - most }} NOT SHOWN
        </button>
    </details>
    <details class="lessons__fold" data-fold="runs" @toggle="toggle_runs">
        <summary>ALL FINISHED RUNS</summary>
        <p v-if="!runs || runs.status === 'loading'" class="lessons__note">reading…</p>
        <p v-else-if="runs.status === 'failed'" class="lessons__note lessons__note--bad" role="status">
            Could not read them: {{ runs.error }}. Trying again.
        </p>
        <p v-else-if="!run_rows.length" class="lessons__note">No LEAD run has ended since lessons were switched on.</p>
        <ul class="all__rows">
            <li v-for="{ card, run, reading } in run_rows" :key="card.key">
                <button
                    type="button"
                    class="all__row"
                    :data-run="card.key"
                    :aria-current="card.key === current ? 'true' : undefined"
                    @click="emit('open', card.key)"
                >
                    <span class="lesson-state" :data-hue="card.hue">{{ card.word }}</span>
                    <span class="all__line"><CodeText :text="card.line" /></span>
                    <span class="lessons__meta all__meta">{{ run.run }} · ended {{ ago(run.ended_at) }} · {{ reading.text }}</span>
                </button>
            </li>
        </ul>
        <button
            v-if="runs?.more"
            type="button"
            class="rack-panel-action"
            data-act="more-runs"
            :disabled="runs.more_loading"
            @click="emit('more_runs')"
        >
            {{ runs.more_loading ? 'READING…' : 'OLDER RUNS' }}
        </button>
    </details>
</template>

<style scoped>
.all__search {
    max-width: 420px;
    min-height: 36px;
}
@media (prefers-color-scheme: light) {
    .all__search {
        border-color: color-mix(in srgb, var(--rack-muted) 60%, transparent);
        background: var(--rack-surface);
    }
}
.all__search::placeholder {
    color: var(--rack-muted);
    opacity: 1;
}
.all__states {
    margin: 10px 0;
}
.all__states [aria-pressed='true'] {
    border-color: var(--fui-accent);
    background: color-mix(in srgb, var(--fui-accent) 16%, transparent);
}
.all__rows {
    margin: 0 0 8px;
    padding: 0;
    list-style: none;
}
.all__rows > li {
    border-bottom: 1px solid color-mix(in srgb, var(--rack-muted) 25%, transparent);
}
.all__row {
    display: grid;
    grid-template-columns: 116px minmax(0, 1fr);
    gap: 2px 12px;
    align-items: start;
    width: 100%;
    padding: 10px 4px;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.all__row:hover .all__line {
    text-decoration: underline;
}
.all__row[aria-current] {
    background: var(--rack-raised);
}
.all__line {
    display: -webkit-box;
    overflow: hidden;
    overflow-wrap: anywhere;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
}
.all__meta {
    grid-column: 2;
    font-size: 13px;
}
@media (max-width: 599.98px) {
    .all__search {
        max-width: none;
    }
    .all__row {
        grid-template-columns: minmax(0, 1fr);
    }
    .all__meta {
        grid-column: auto;
    }
}
</style>
