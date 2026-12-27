<script setup lang="ts">
/**
 * What goes on in LESSONS without the operator: the fix jobs that run or wait for their turn, and the runs that are being read, each with
 * its session. A press on the text opens it as the card. The state of a job, its session and STOP: `FixState.vue`.
 */
import type { FixJob } from '@tldrack/schemas/fixes.ts';

import { run_reading } from '../agent-rack/lessons-view.ts';
import CodeText from './CodeText.vue';
import { LESSON_WORDS } from './fix-words.ts';
import FixState from './FixState.vue';
import type { Card } from './lesson-cards.ts';
import { one_line } from './problems-view.ts';
import type { LiveRow } from './use-section.ts';

defineProps<{
    cards: readonly Card[];
    live: readonly LiveRow[] | null;
    landed: ReadonlyMap<string, string>;
    /** The press on a job that is out. */
    acting: string | null;
}>();
const emit = defineEmits<{ open: [key: string]; stop: [key: string, job: FixJob]; show_session: [session: string, label?: string] }>();
</script>

<template>
    <section class="work" aria-label="At work">
        <h3 class="work__title">AT WORK · {{ cards.length }}</h3>
        <ul class="work__rows">
            <li v-for="card in cards" :key="card.key" class="work__row" :data-work="card.key">
                <span class="lesson-state" :data-hue="card.hue">{{ card.word }}</span>
                <button type="button" class="work__open" @click="emit('open', card.key)"><CodeText :text="one_line(card.line)" /></button>
                <FixState
                    v-if="card.kind === 'lesson' && card.fix"
                    :words="LESSON_WORDS"
                    :fix="card.fix"
                    :line="one_line(card.line, 80)"
                    :acting="acting"
                    :live="live"
                    :landed="landed"
                    @stop="(job) => emit('stop', card.key, job)"
                    @show_session="(session, label) => emit('show_session', session, label)"
                />
                <span v-else-if="card.kind === 'run'" class="lessons__acts">
                    <button
                        v-if="card.run.session"
                        type="button"
                        class="rack-panel-action"
                        data-act="session"
                        @click="emit('show_session', card.run.session)"
                    >
                        SHOW SESSION
                    </button>
                    <span class="lessons__meta">{{ run_reading(card.run).text }}</span>
                </span>
            </li>
        </ul>
    </section>
</template>

<style scoped>
.work {
    margin: 22px 0;
}
.work__title {
    margin: 0 0 4px;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.02em;
}
.work__rows {
    margin: 0;
    padding: 0;
    list-style: none;
}
.work__row {
    display: grid;
    grid-template-columns: 116px minmax(0, 1fr);
    gap: 4px 12px;
    align-items: baseline;
    padding: 10px 4px;
    border-bottom: 1px solid color-mix(in srgb, var(--rack-muted) 25%, transparent);
}
.work__row > :nth-child(3) {
    grid-column: 2;
    font-size: 14px;
}
.work__open {
    padding: 0;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    overflow-wrap: anywhere;
    cursor: pointer;
}
.work__open:hover {
    text-decoration: underline;
}
@media (max-width: 599.98px) {
    .work__row {
        grid-template-columns: minmax(0, 1fr);
    }
    .work__row > :nth-child(3) {
        grid-column: auto;
    }
    .work__open {
        min-height: 44px;
    }
}
</style>
