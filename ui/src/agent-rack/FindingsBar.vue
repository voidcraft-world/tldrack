<script setup lang="ts">
/**
 * FINDINGS, beside MEMORY: the bugs sessions noticed beside their work, until the operator decides about each. Folded
 * it draws counts and nothing else; open, it lists one state at a time and reads one finding whole, with its history.
 * When it reads, and what an outcome is worth: owned by `findings-client.ts` — see the note there. What it says and
 * sends: owned by `findings-view.ts`.
 *
 * EVERY VALUE IS TEXT. A finding is whatever some session wrote, its labels included: interpolated, never bound as HTML.
 * Only `link_href` makes an address.
 *
 * A DECISION IS WRITTEN AGAINST THE REV IT WAS OPENED AT. The finding is reread while the operator writes, so one that
 * moved meanwhile, here or by a refused send, stops the form until they say they have read what stands now.
 *
 * NOTHING HERE STARTS WORK. A finding opens no session, ticks no checklist and types into no pane: its source link
 * selects a live row, and what to do next stays the operator's.
 */
import './rack-panel-action.css';
import { computed, nextTick, ref, watch } from 'vue';

import type { FindingDecision, FindingRecord, FindingState } from '@tldrack/schemas/findings.ts';

import { closed_ago } from './closed-client.ts';
// Types only: owned by `shared-memory-client.ts` — see OFF THE FIRST PAINT there.
import type { FindingsCommand, FindingsView } from './findings-client.ts';
import {
    STATE_WORDS,
    actor_text,
    count_text,
    decisions_for,
    entry_text,
    link_href,
    link_text,
    make_decision,
    make_fix,
    outcome_text,
    progress_text,
    source_summary,
    state_count,
    type FindingsSources,
} from './findings-view.ts';

const props = defineProps<{
    findings: FindingsView;
    /** The live rows, by lineage. */
    sources: FindingsSources;
    disabled?: boolean;
}>();
const emit = defineEmits<{ act: [command: FindingsCommand]; select: [session: string] }>();

const TABS: readonly (FindingState | undefined)[] = ['open', 'deferred', 'resolved', 'dismissed', undefined];

const list = computed(() => props.findings.list);
const detail = computed(() => list.value?.detail ?? null);
const finding = computed(() => detail.value?.finding ?? null);
const sending = computed(() => props.findings.outcome?.status === 'sending');
const locked = computed(() => props.disabled || sending.value);

// Ages are read when the payload arrives, which is at least every poll while open.
function ago(at: number): string {
    return closed_ago(at, Date.now());
}
const when = (at: number): string => new Date(at * 1000).toLocaleString();

const rows = computed(() =>
    (list.value?.findings ?? []).map((row) => ({
        id: row.id,
        source: row.source,
        live: props.sources[row.source.lineage],
        line: row.description.replace(/\s+/g, ' ').slice(0, 200),
        meta: [
            list.value?.state === undefined ? STATE_WORDS[row.state] : '',
            row.repeats ? `seen ×${row.repeats + 1}` : '',
            ago(row.updated_at),
        ]
            .filter(Boolean)
            .join(' · '),
    }))
);

/** The filtered session's name: its live row's, else the one it had when it was seen. */
const filtered_label = computed(() => {
    const lineage = list.value?.lineage;
    if (lineage === undefined) return '';
    return props.sources[lineage]?.label ?? list.value?.findings[0]?.source.label ?? 'one closed session';
});

const empty_text = computed(() => {
    const state = list.value?.state;
    const what = state === undefined ? 'No findings' : `No ${state} findings`;
    return `${what}${list.value?.lineage === undefined ? '' : ' from this session'}.`;
});

// ── where the keyboard goes ──────────────────────────────────────────────────
// A press here replaces what was pressed, so the focus is moved to what replaced it. A poll never moves it.

const root = ref<HTMLElement | null>(null);
let focus_wanted: 'detail' | { row: string } | null = null;

async function focus_on(selector: string, fallback = '.findings__head'): Promise<void> {
    await nextTick();
    const target = root.value?.querySelector<HTMLElement>(selector) ?? root.value?.querySelector<HTMLElement>(fallback);
    target?.focus();
}
watch(
    () => detail.value?.id,
    () => {
        const wanted = focus_wanted;
        focus_wanted = null;
        if (wanted === 'detail') void focus_on('.findings__title');
        else if (wanted !== null) void focus_on(`[data-finding="${wanted.row}"]`);
    }
);

// ── reading ──────────────────────────────────────────────────────────────────

function open_state(state: FindingState | undefined): void {
    emit('act', { do: 'open', lineage: list.value?.lineage, state });
}
function open_lineage(lineage: string | undefined): void {
    void focus_on('.findings__head');
    emit('act', { do: 'open', lineage, state: lineage === undefined ? 'open' : undefined });
}
function read_finding(id: string): void {
    focus_wanted = 'detail';
    emit('act', { do: 'read', id });
}
function leave_finding(id: string): void {
    focus_wanted = { row: id };
    emit('act', { do: 'unread' });
}

/** Select the row a finding came from. By lineage: a closed session has no row, whoever wears its name now. */
function open_source(source: FindingRecord['source']): void {
    const live = props.sources[source.lineage];
    if (live) emit('select', live.session);
}

// ── deciding ─────────────────────────────────────────────────────────────────

/** What the operator is writing, and the rev they read when they began. */
const draft = ref<{ id: string; act: FindingDecision | 'link'; rev: number; text: string; error: string } | null>(null);
/** The draft of the finding on screen; another finding's waits until it is read again. */
const writing = computed(() => (draft.value !== null && draft.value.id === finding.value?.id ? draft.value : null));
const moved = computed(() => writing.value !== null && writing.value.rev !== finding.value?.rev);
const decisions = computed(() => (finding.value ? decisions_for(finding.value.state) : []));
const applies = computed(() => writing.value?.act === 'link' || decisions.value.some((decision) => decision === writing.value?.act));
const said = computed(() => (finding.value ? outcome_text(props.findings.outcome, finding.value) : null));

function begin(act: FindingDecision | 'link'): void {
    if (!finding.value) return;
    draft.value = { id: finding.value.id, act, rev: finding.value.rev, text: '', error: '' };
    emit('act', { do: 'clear' });
    void focus_on('.findings__input');
}
function cancel(): void {
    const act = writing.value?.act;
    draft.value = null;
    void focus_on(`[data-act="${act}"]`, '.findings__title');
}
/** The operator read what stands now. */
function accept_rev(): void {
    if (!writing.value || !finding.value) return;
    writing.value.rev = finding.value.rev;
    emit('act', { do: 'clear' });
    void focus_on('.findings__input');
}
function submit_decision(): void {
    const now = writing.value;
    if (!now || locked.value || moved.value || !applies.value) return;
    const made = now.act === 'link' ? make_fix(now.id, now.rev, now.text) : make_decision(now.id, now.rev, now.act, now.text);
    now.error = made.ok ? '' : made.error;
    if (made.ok) emit('act', { do: 'send', action: made.action });
    else void focus_on('.findings__input');
}

// By what it says, not by reference: every payload is a new object, and a settled outcome stays in it.
watch(
    () => {
        const { outcome } = props.findings;
        return outcome && `${outcome.action} ${outcome.target} ${outcome.rev} ${outcome.status}`;
    },
    () => {
        const { outcome } = props.findings;
        if (!outcome || outcome.status === 'sending' || draft.value?.id !== outcome.target) return;
        const here = writing.value !== null;
        if (outcome.status === 'done') draft.value = null;
        // The pressed button was locked while it was out, which drops the focus in some browsers.
        if (here) void focus_on('.findings__said');
    }
);
</script>

<template>
    <section ref="root" class="findings" @click.stop @contextmenu.stop>
        <button
            type="button"
            class="findings__head"
            :aria-expanded="list !== null"
            :disabled="disabled"
            :title="list ? 'Hide findings' : 'Show the bugs sessions noticed beside their work'"
            @click="emit('act', list ? { do: 'fold' } : { do: 'open', state: 'open' })"
        >
            <span>FINDINGS · {{ count_text(findings.count) }}</span>
            <span aria-hidden="true">{{ list ? '▾' : '▸' }}</span>
        </button>
        <template v-if="list">
            <div v-if="list.lineage !== undefined" class="findings__filter">
                <span class="findings__label" :title="list.lineage">{{ filtered_label }}</span>
                <span class="findings__summary">{{ source_summary(list.progress, list.lineage_count) }}</span>
                <button type="button" class="findings__press rack-panel-action" :disabled="disabled" @click="open_lineage(undefined)">
                    EVERY SESSION
                </button>
            </div>
            <div class="findings__acts" role="group" aria-label="Which findings">
                <button
                    v-for="state in TABS"
                    :key="state ?? 'all'"
                    type="button"
                    class="findings__press findings__tab rack-panel-action"
                    :aria-pressed="list.state === state"
                    :disabled="disabled"
                    @click="open_state(state)"
                >
                    {{ state ?? 'all'
                    }}{{ state ? state_count(list.lineage === undefined ? findings.count : list.lineage_count, state) : '' }}
                </button>
            </div>
            <p v-if="list.status === 'loading'" class="findings__note">reading…</p>
            <p v-else-if="list.status === 'missing'" class="findings__note">
                This bridge has no findings route. Update it to read findings here.
            </p>
            <p v-else-if="list.status === 'failed'" class="findings__note findings__note--bad" role="status">
                Could not read findings: {{ list.error }}. Trying again.
            </p>

            <article v-if="detail" class="findings__detail">
                <button
                    type="button"
                    class="findings__press findings__back rack-panel-action"
                    :disabled="disabled"
                    @click="leave_finding(detail.id)"
                >
                    ← LIST
                </button>
                <p v-if="detail.status === 'gone'" class="findings__title findings__note" tabindex="-1">
                    This finding is not in the store.
                </p>
                <p v-else-if="!finding" class="findings__title findings__note" tabindex="-1">
                    {{ detail.status === 'failed' ? `Could not read it: ${detail.error}. Trying again.` : 'reading…' }}
                </p>
                <template v-else>
                    <h3 class="findings__title" tabindex="-1">{{ STATE_WORDS[finding.state] }} · rev {{ finding.rev }}</h3>
                    <p v-if="detail.status === 'failed'" class="findings__note findings__note--bad" role="status">
                        Could not reread it: {{ detail.error }}. Trying again.
                    </p>
                    <p class="findings__text">{{ finding.description }}</p>
                    <dl class="findings__facts">
                        <dt>SEEN IN</dt>
                        <dd>
                            <button
                                v-if="sources[finding.source.lineage]"
                                type="button"
                                class="findings__source"
                                :disabled="disabled"
                                :title="`Select this session's row (${finding.source.lineage})`"
                                @click="open_source(finding.source)"
                            >
                                {{ sources[finding.source.lineage]?.label }}
                            </button>
                            <span v-else :title="finding.source.lineage">{{ finding.source.label }} (closed)</span>
                            · {{ progress_text(detail.progress) }}
                            <button
                                v-if="list.lineage === undefined"
                                type="button"
                                class="findings__press rack-panel-action"
                                :disabled="disabled"
                                title="Every finding from this session, beside its checklist"
                                @click="open_lineage(finding.source.lineage)"
                            >
                                ITS FINDINGS
                            </button>
                        </dd>
                        <dt>REPORTED BY</dt>
                        <dd :title="when(finding.created_at)">
                            {{ actor_text(finding.author) }} · {{ ago(finding.created_at)
                            }}<template v-if="finding.run">
                                · run {{ finding.run.id }}{{ finding.run.step ? ` ${finding.run.step}` : '' }}</template
                            ><template v-if="finding.revision"> · at {{ finding.revision }}</template>
                        </dd>
                        <template v-if="finding.note">
                            <dt>FROM THE NOTE</dt>
                            <dd>{{ finding.note.key }} r{{ finding.note.rev }}</dd>
                        </template>
                        <template v-if="finding.impact !== null">
                            <dt>IMPACT</dt>
                            <dd class="findings__text">{{ finding.impact }}</dd>
                        </template>
                        <template v-if="finding.next_check !== null">
                            <dt>NEXT CHECK</dt>
                            <dd class="findings__text">{{ finding.next_check }}</dd>
                        </template>
                        <dt>EVIDENCE</dt>
                        <dd v-if="!finding.evidence.length">none recorded</dd>
                        <dd v-for="(item, i) in finding.evidence" :key="i" class="findings__text">
                            {{ item.text }}
                            <a v-if="link_href(item.link)" :href="link_href(item.link)!" target="_blank" rel="noopener noreferrer">{{
                                item.link
                            }}</a>
                        </dd>
                    </dl>

                    <form v-if="writing" class="findings__form" @submit.prevent="submit_decision" @keydown.esc.stop.prevent="cancel">
                        <p v-if="moved" class="findings__note findings__note--warn" role="status">
                            This finding changed while you were deciding. It is now {{ STATE_WORDS[finding.state] }} at rev
                            {{ finding.rev }}: read its history below.
                            <button type="button" class="findings__press rack-panel-action" :disabled="locked" @click="accept_rev">
                                I READ REV {{ finding.rev }}
                            </button>
                        </p>
                        <p v-else-if="!applies" class="findings__note findings__note--warn" role="status">
                            {{ writing.act }} does not apply to a finding that is {{ STATE_WORDS[finding.state] }}.
                        </p>
                        <label class="findings__field">
                            {{
                                writing.act === 'link'
                                    ? 'Proposed fix: an https:// link or a full commit. It resolves nothing.'
                                    : `Why ${writing.act} it?`
                            }}
                            <input
                                v-if="writing.act === 'link'"
                                v-model="writing.text"
                                class="findings__input"
                                autocomplete="off"
                                spellcheck="false"
                                :aria-invalid="writing.error !== ''"
                            />
                            <textarea
                                v-else
                                v-model="writing.text"
                                class="findings__input"
                                rows="3"
                                :aria-invalid="writing.error !== ''"
                            ></textarea>
                        </label>
                        <p v-if="writing.error" class="findings__note findings__note--bad" role="alert">{{ writing.error }}</p>
                        <div class="findings__acts">
                            <button type="submit" class="findings__press rack-panel-action" :disabled="locked || moved || !applies">
                                {{ writing.act === 'link' ? 'LINK FIX' : `${writing.act} FINDING` }}
                            </button>
                            <button type="button" class="findings__press rack-panel-action" :disabled="sending" @click="cancel">
                                CANCEL
                            </button>
                        </div>
                    </form>
                    <div v-else class="findings__acts" role="group" aria-label="Decide">
                        <button
                            v-for="decision in decisions"
                            :key="decision"
                            type="button"
                            class="findings__press rack-panel-action"
                            :data-act="decision"
                            :disabled="locked"
                            @click="begin(decision)"
                        >
                            {{ decision }}
                        </button>
                        <button
                            type="button"
                            class="findings__press rack-panel-action"
                            data-act="link"
                            :disabled="locked"
                            @click="begin('link')"
                        >
                            LINK A FIX
                        </button>
                    </div>
                    <p
                        v-if="said"
                        class="findings__said findings__note"
                        :class="{ 'findings__note--warn': findings.outcome?.status !== 'done' && !sending }"
                        role="status"
                        tabindex="-1"
                    >
                        {{ said }}
                    </p>

                    <h4 class="findings__sub">HISTORY</h4>
                    <p v-if="!detail.history.length" class="findings__note">
                        {{ detail.status === 'loading' ? 'reading…' : 'not read yet' }}
                    </p>
                    <ol class="findings__history">
                        <li v-for="entry in detail.history" :key="entry.rev">
                            <span class="findings__meta" :title="when(entry.at)"
                                >r{{ entry.rev }} · {{ entry_text(entry) }} · {{ actor_text(entry.actor) }} · {{ ago(entry.at) }}</span
                            >
                            <p v-if="entry.kind === 'decided'" class="findings__text">{{ entry.reason }}</p>
                            <template v-else-if="entry.kind === 'linked'">
                                <a
                                    v-if="link_href(link_text(entry.link))"
                                    :href="link_href(link_text(entry.link))!"
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    >{{ link_text(entry.link) }}</a
                                >
                                <span v-else class="findings__text">{{ link_text(entry.link) }}</span>
                            </template>
                            <template v-else-if="entry.kind === 'repeated'">
                                <p class="findings__text">{{ entry.description }}</p>
                                <p v-for="(item, i) in entry.evidence" :key="i" class="findings__text">
                                    {{ item.text }}
                                    <a
                                        v-if="link_href(item.link)"
                                        :href="link_href(item.link)!"
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        >{{ item.link }}</a
                                    >
                                </p>
                            </template>
                        </li>
                    </ol>
                    <button
                        v-if="detail.more"
                        type="button"
                        class="findings__press findings__more rack-panel-action"
                        :disabled="disabled || detail.more_loading"
                        @click="emit('act', { do: 'more_history' })"
                    >
                        {{ detail.more_loading ? 'READING…' : 'OLDER HISTORY' }}
                    </button>
                </template>
            </article>

            <template v-else>
                <p v-if="list.status === 'ready' && !rows.length" class="findings__note">{{ empty_text }}</p>
                <ul v-if="rows.length" class="findings__list">
                    <li v-for="row in rows" :key="row.id" class="findings__row">
                        <button
                            type="button"
                            class="findings__open"
                            :data-finding="row.id"
                            :disabled="disabled"
                            @click="read_finding(row.id)"
                        >
                            <span class="findings__line">{{ row.line }}</span>
                            <span class="findings__meta">{{ row.meta }}</span>
                        </button>
                        <button
                            v-if="row.live"
                            type="button"
                            class="findings__source"
                            :disabled="disabled"
                            :title="`Select this session's row (${row.source.lineage})`"
                            @click="open_source(row.source)"
                        >
                            {{ row.live.label }}
                        </button>
                        <span v-else class="findings__meta" :title="row.source.lineage">{{ row.source.label }} (closed)</span>
                    </li>
                </ul>
                <button
                    v-if="list.more"
                    type="button"
                    class="findings__press findings__more rack-panel-action"
                    :disabled="disabled || list.more_loading"
                    title="Read the next, older page"
                    @click="emit('act', { do: 'more' })"
                >
                    {{ list.more_loading ? 'READING…' : 'MORE' }}
                </button>
            </template>
        </template>
    </section>
</template>

<style scoped>
/* MEMORY's shape: owned by SharedMemoryBar.vue. Capped, with its own scroll. */
.findings {
    flex: 0 0 auto;
    max-height: 60%;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 6px;
    font-size: 12.5px;
    /* Its top rule and the head's bottom rule: owned by AgentRackComponent.vue — see ONE RULE PER BOUNDARY there. */
}
/* `.findings__head`'s look: owned by AgentRackComponent.vue — see the DEVICES head there. */
.findings > .findings__head {
    position: sticky;
    top: 0;
    z-index: 1;
    flex: 0 0 auto;
    background: var(--rack-surface);
}
.findings__filter,
.findings__acts {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px;
    padding: 0 6px;
}
.findings__press {
    min-height: 24px;
    text-transform: uppercase;
}
.findings__press:disabled {
    cursor: not-allowed;
    opacity: 0.45;
}
.findings__tab[aria-pressed='true'] {
    color: var(--rack-text);
    background: var(--rack-raised);
}
.findings__back,
.findings__more {
    align-self: flex-start;
}
.findings__more {
    margin: 0 6px 4px;
}
.findings__label {
    color: var(--color-accent-green, #93ffd4);
    overflow-wrap: anywhere;
}
.findings__summary {
    font-variant-numeric: tabular-nums;
}
.findings__note {
    margin: 0;
    padding: 0 6px;
    font-size: 11.5px;
    color: var(--rack-muted);
}
.findings__note--warn {
    color: var(--fui-warn, #f8c146);
}
.findings__note--bad {
    color: var(--fui-bad, #ff7b72);
}
.findings__list,
.findings__history {
    list-style: none;
    margin: 0;
    padding: 0 6px;
    display: flex;
    flex-direction: column;
    gap: 6px;
}
.findings__open,
.findings__source {
    padding: 2px 0;
    background: transparent;
    border: 0;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.findings__open {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 0 8px;
    width: 100%;
}
.findings__source {
    color: var(--color-accent-green, #93ffd4);
    font-size: 11.5px;
    text-decoration: underline;
    overflow-wrap: anywhere;
}
.findings__line {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.findings__meta {
    font-size: 11.5px;
    color: var(--rack-muted);
    font-variant-numeric: tabular-nums;
    overflow-wrap: anywhere;
}
.findings__detail {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 0 6px 6px;
}
.findings__detail .findings__acts,
.findings__detail .findings__note,
.findings__detail .findings__history {
    padding: 0;
}
.findings__title,
.findings__sub {
    margin: 0;
    font-size: 12.5px;
    font-weight: 600;
}
.findings__sub,
.findings__facts dt {
    font-size: 10.5px;
    font-weight: normal;
    letter-spacing: 0.08em;
    color: var(--rack-muted);
}
.findings__text {
    margin: 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
.findings__facts {
    margin: 0;
}
.findings__facts dd {
    margin: 0 0 4px;
    overflow-wrap: anywhere;
}
.findings a {
    color: var(--color-accent-green, #93ffd4);
    overflow-wrap: anywhere;
}
.findings__form,
.findings__field {
    display: flex;
    flex-direction: column;
    gap: 4px;
}
.findings__input {
    box-sizing: border-box;
    width: 100%;
    min-width: 0;
    padding: 4px;
    background: rgba(244, 247, 255, 0.05);
    border: 1px solid rgba(244, 247, 255, 0.14);
    color: inherit;
    font: inherit;
    resize: vertical;
}
.findings :focus-visible {
    outline: 1px solid var(--color-accent-green, #93ffd4);
    outline-offset: 1px;
}
/* The section scrolls, so an outline outside a full-width control is cut. */
.findings__head:focus-visible,
.findings__input:focus-visible {
    outline-offset: -1px;
}
@media (pointer: coarse) {
    .findings__press,
    .findings__open,
    .findings__source {
        min-height: 40px;
    }
    /* Under 16px iOS zooms the page to the field. */
    .findings__input {
        font-size: 16px;
    }
}
</style>
