<script setup lang="ts">
/**
 * What an open lesson rests on, closed until it is asked for: how sure it is, where it fits, what was tried, the evidence, the steps
 * that got it or went without, and its history. Another card starts with all of it closed. The words: owned by
 * `agent-rack/lessons-view.ts`.
 *
 * Every text here is a model's or a session's: interpolated, never bound as HTML.
 */
import { computed } from 'vue';

import type { LessonRecord } from '@tldrack/schemas/lessons.ts';

import { closed_ago } from '../agent-rack/ago.ts';
import ExpandableText from '../agent-rack/ExpandableText.vue';
import LessonOrigin from '../agent-rack/LessonOrigin.vue';
import type { LessonsDetail } from '../agent-rack/lessons-client.ts';
import {
    CONFIDENCE_WORDS,
    VERDICT_WORDS,
    entry_text,
    lesson_uses,
    match_text,
    older_reports_text,
    preview_text,
    recurring_text,
    scope_text,
} from '../agent-rack/lessons-view.ts';
import CodeText from './CodeText.vue';
import { said_ago } from './lesson-cards.ts';
import type { LessonForm } from './lesson-form.ts';
import { fix_text } from './problems-view.ts';
import SafeLink from './SafeLink.vue';

const props = defineProps<{ lesson: LessonRecord; detail: LessonsDetail | null; form: LessonForm; has_findings: boolean }>();
const emit = defineEmits<{ show_finding: [id: string]; more_history: [] }>();

const ago = (at: number): string => said_ago(closed_ago(at, Date.now()));
const when = (at: number): string => new Date(at * 1000).toLocaleString();

const { tried: preview, try_scope } = props.form;
const fits = computed(() => (preview.value?.status === 'ready' ? preview.value.reply : null));

const source = computed(() => props.detail?.source ?? null);
const no_source = computed(() => (props.detail?.status === 'failed' ? 'Its evidence was not read.' : 'reading its evidence…'));
const tried_facts = computed(() => {
    if (!source.value) return '';
    const { tried } = source.value;
    const count = (verdict: string): number => tried.filter((one) => one.verdict === verdict).length;
    return [` · ${tried.length}`, count('hurt') ? `${count('hurt')} HURT` : '', count('helped') ? `${count('helped')} HELPED` : '']
        .filter(Boolean)
        .join(' · ');
});

const history = computed(() => props.detail?.history ?? []);
/** Only a lesson that was kept can reach a step, and only that has a date. Null until its own read lands. */
const uses = computed(() => {
    const steps = props.detail?.steps;
    return steps && props.lesson.expires_at !== null ? lesson_uses(props.lesson.id, steps, history.value) : null;
});
const uses_text = computed(() => {
    const { given = 0, held_out = 0 } = props.detail?.steps ?? {};
    return `GIVEN TO ${given} STEP${given === 1 ? '' : 'S'} · HELD BACK FROM ${held_out}`;
});
const older_reports = computed(() => (uses.value?.length ? older_reports_text(props.lesson, history.value) : null));
</script>

<template>
    <details class="lessons__fold" data-fold="sure">
        <summary>HOW SURE · {{ lesson.confidence.toUpperCase() }}</summary>
        <p class="lessons__text">{{ CONFIDENCE_WORDS[lesson.confidence] }}. <CodeText :text="lesson.why" /></p>
        <p v-if="recurring_text(lesson)" class="lessons__text">{{ recurring_text(lesson) }}</p>
        <LessonOrigin :lesson="lesson" :has_findings="has_findings" @show_finding="emit('show_finding', $event)" />
    </details>
    <details class="lessons__fold" data-fold="fits">
        <summary>WHERE IT FITS{{ fits?.steps ? ` · ${fits.matched} OF ${fits.steps} PAST STEPS` : '' }}</summary>
        <p class="lessons__text">Fits {{ scope_text(lesson.scope) }}</p>
        <p class="lessons__note" role="status">
            <template v-if="fits">{{ preview_text(fits).text }}</template>
            <template v-else-if="preview?.status === 'loading'">Trying it on past steps…</template>
            <template v-else-if="preview?.status === 'failed'">Could not try it on past steps: {{ preview.error }}</template>
            <template v-else>Not tried on past steps yet</template>
        </p>
        <button v-if="!fits && preview?.status !== 'loading'" type="button" class="rack-panel-action" data-act="try-scope" @click="try_scope">
            TRY SCOPE
        </button>
        <template v-if="fits?.shown.length">
            <h4 class="lessons__sub">
                PAST STEPS IT FITS{{ fits.matched > fits.shown.length ? ` · THE NEWEST ${fits.shown.length}` : '' }}
            </h4>
            <ul class="lessons__list">
                <li v-for="one in fits.shown" :key="`${one.run} ${one.step}`">
                    <p class="lessons__text">{{ one.title }}</p>
                    <p class="lessons__meta">{{ one.run }} {{ one.step }} · {{ match_text(one.match) }}</p>
                </li>
            </ul>
        </template>
    </details>
    <details class="lessons__fold" data-fold="tried">
        <summary>{{ lesson.run === null ? 'WHAT WAS TRIED' : 'WHAT THE RUN TRIED' }}{{ tried_facts }}</summary>
        <p v-if="!source" class="lessons__note">{{ no_source }}</p>
        <ul v-else class="lessons__list">
            <li v-for="(row, i) in source.tried" :key="i">
                <p class="lessons__text">
                    <strong :class="`folds__verdict--${row.verdict}`">{{ VERDICT_WORDS[row.verdict] }}</strong> · <CodeText :text="row.what" />
                </p>
                <p class="lessons__text lessons__meta"><CodeText :text="row.why" /> ({{ row.evidence.join(', ') }})</p>
            </li>
        </ul>
    </details>
    <details class="lessons__fold" data-fold="evidence">
        <summary>EVIDENCE{{ source ? ` · ${source.cited.length}` : '' }}</summary>
        <p v-if="!source" class="lessons__note">{{ no_source }}</p>
        <ul v-else class="lessons__list">
            <li v-for="cited in source.cited" :key="cited.id">
                <p class="lessons__meta" :title="when(cited.at)">
                    {{ cited.id }} · {{ cited.kind }}{{ cited.step ? ` · ${cited.step}` : ''
                    }}{{ lesson.evidence.includes(cited.id) ? ' · the lesson rests on it' : '' }}{{ cited.cut ? ' · its start' : '' }}
                </p>
                <ExpandableText class="lessons__text" :text="cited.text" :lines="8" />
            </li>
        </ul>
    </details>
    <details v-if="uses" class="lessons__fold" data-fold="given">
        <summary>{{ uses_text }}</summary>
        <p v-if="!uses.length" class="lessons__note">No step was given it, and none was held back.</p>
        <template v-for="group in uses" :key="group.arm">
            <h4 class="lessons__sub">{{ group.heading }}</h4>
            <ul class="lessons__list" :data-arm="group.arm">
                <li v-for="{ step, rev, why, reports } in group.uses" :key="`${step.run} ${step.step}`">
                    <p class="lessons__text">{{ step.title }}</p>
                    <p class="lessons__meta" :title="when(step.at)">{{ step.run }} {{ step.step }} · started {{ ago(step.at) }} · r{{ rev }}</p>
                    <p class="lessons__meta">Matched: {{ why }}</p>
                    <p v-if="group.arm === 'given'" class="lessons__meta" :title="step.read_at === null ? '' : when(step.read_at)">
                        {{ step.read_at === null ? 'Brief not read' : `Brief read ${ago(step.read_at)}` }}
                    </p>
                    <p v-if="reports.length" class="lessons__note lessons__note--warn">
                        Reported it wrong: {{ reports.map((at) => `r${at}`).join(', ') }}
                    </p>
                </li>
            </ul>
        </template>
        <p v-if="older_reports" class="lessons__note">{{ older_reports }}</p>
    </details>
    <details class="lessons__fold" data-fold="history">
        <summary>HISTORY · {{ lesson.rev }}</summary>
        <p class="lessons__meta">{{ lesson.id }} · rev {{ lesson.rev }} · {{ lesson.repository }}</p>
        <p v-if="!history.length" class="lessons__note">{{ detail?.status === 'failed' ? 'not read yet' : 'reading…' }}</p>
        <ol class="lessons__list">
            <li v-for="entry in history" :key="entry.rev">
                <p class="lessons__meta" :title="when(entry.at)">r{{ entry.rev }} · {{ entry_text(entry) }} · {{ ago(entry.at) }}</p>
                <SafeLink v-if="'link' in entry && entry.link" :text="entry.link" :label="fix_text(entry.link)" />
                <p v-if="'reason' in entry && entry.reason" class="lessons__text">{{ entry.reason }}</p>
                <p v-if="'words' in entry && entry.words" class="lessons__text">
                    When <CodeText :text="entry.words.cue" />: <CodeText :text="entry.words.lesson" /> (fits {{ scope_text(entry.words.scope) }})
                </p>
            </li>
        </ol>
        <button
            v-if="detail?.more"
            type="button"
            class="rack-panel-action folds__older"
            data-act="more-history"
            :disabled="detail.more_loading"
            @click="emit('more_history')"
        >
            {{ detail.more_loading ? 'READING…' : 'OLDER HISTORY' }}
        </button>
    </details>
</template>

<style scoped>
.folds__verdict--hurt {
    color: var(--fui-bad, #ff7b72);
}
.folds__verdict--helped {
    color: var(--color-accent-green, #93ffd4);
}
.folds__older {
    margin-top: 10px;
}
</style>
