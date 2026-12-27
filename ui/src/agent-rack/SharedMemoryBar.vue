<script setup lang="ts">
/**
 * MEMORY, under the rack's session list: the rack scope of shared memory, newest first. It starts folded, and a
 * folded section asks the bridge nothing. When it reads, and why a late answer is dropped: owned by
 * `shared-memory-client.ts` — see the note there.
 *
 * EVERY VALUE IS TEXT. A record is whatever some session wrote, so the key, the author, the preview and the whole
 * value are interpolated, never bound as HTML: markup in a value is shown as the characters it is.
 */
import './rack-panel-action.css';
import { computed, nextTick, ref, watch } from 'vue';

import { closed_ago } from './ago.ts';
import SectionHead from './SectionHead.vue';
// Types only: owned by `shared-memory-client.ts` — see OFF THE FIRST PAINT there.
import type { FindingsView } from './findings-client.ts';
import type { MemoryAction, MemoryRow, MemoryView } from './shared-memory-client.ts';

const props = defineProps<{
    memory: MemoryView;
    disabled?: boolean;
    /** A key another section asked to see (SCRIPT RUNS: a key a script touched). The host opens the section on ALL;
     *  this opens the key's row once a read lists it, and scrolls to it. `at` makes a second ask for one key news. */
    reveal?: { key: string; at: number } | null;
    /** Where a note can be kept as a finding, and what came of the last one. Absent: no FINDINGS, so no PROMOTE. */
    findings?: FindingsView;
    /** Drawn on a page of its own, always open: owned by `SectionHead.vue` — see the note there. */
    always_open?: boolean;
}>();
const emit = defineEmits<{ act: [action: MemoryAction]; promote: [key: string, rev: number]; show_finding: [id: string] }>();

/** The rows opened to their whole value. A row keeps its place by key, so a newer rev stays open. */
const expanded = ref<ReadonlySet<string>>(new Set());

// Folding forgets what was opened; so does a listing change, which shows other keys. Two sources, compared one by
// one: a getter that built one array would be a new value on every payload, and every poll would fold the rows.
watch([() => props.memory.open, () => props.memory.listing], () => {
    expanded.value = new Set();
});

const rows = computed(() => {
    // Ages are read when the payload arrives, which is at least every poll while open.
    const now = Date.now();
    return props.memory.rows.map((row) => ({
        ...row,
        // The rack's age shorthand, as on ↺ CLOSED: `now`, `12m`, `3h`, `2d`.
        age: closed_ago(row.updated_at, now),
        title: `${row.key} · rev ${row.rev} · written by ${row.author} · ${new Date(row.updated_at * 1000).toLocaleString()}`,
    }));
});

const count = computed(() => (props.memory.rows.length ? `${props.memory.rows.length}${props.memory.more ? '+' : ''}` : ''));

const empty_text = computed(() =>
    props.memory.listing === 'observations' ? 'No observations yet. ALL shows every key.' : 'Nothing in rack memory yet.'
);

/** The key asked for by `reveal`, until a read lists it. */
const pending = ref<string | null>(null);
const root = ref<HTMLElement | null>(null);
watch(
    () => props.reveal,
    (reveal) => (pending.value = reveal?.key ?? null)
);
watch([pending, () => props.memory.rows], async ([key]) => {
    if (key === null || !props.memory.rows.some((row) => row.key === key)) return;
    pending.value = null;
    expanded.value = new Set([...expanded.value, key]);
    await nextTick();
    root.value?.querySelector(`[data-key="${CSS.escape(key)}"]`)?.scrollIntoView({ block: 'nearest' });
});

// ── PROMOTE: keep an observation as a finding ────────────────────────────────
// Offered inside the opened row, at the rev on screen: what is kept is what the operator read. An observation stays a
// note until then, and stays one after it.

/** The only keys a finding is made from (`schemas/src/findings.ts` `FINDING_NOTE_PREFIX`; a value import would load it here). */
const can_promote = (row: MemoryRow): boolean =>
    props.findings !== undefined && props.findings.count.status !== 'missing' && row.key.startsWith('observations/');

const promoting = computed(() => props.findings?.outcome?.status === 'sending');

/** What came of the last PROMOTE, on its own row. */
function promoted(row: MemoryRow): { text: string; id?: string } | null {
    const outcome = props.findings?.outcome;
    if (!outcome || outcome.action !== 'promote' || outcome.target !== row.key) return null;
    switch (outcome.status) {
        case 'sending':
            return { text: 'Sending…' };
        case 'done':
            return { text: `r${outcome.rev} is kept as a finding.`, id: outcome.id };
        case 'note_conflict':
            return {
                text: outcome.current
                    ? `Not kept: this note is now r${outcome.current.rev}. Read it, then promote that.`
                    : 'Not kept: this note was removed.',
            };
        case 'unknown':
            // Promoting one rev twice makes one finding (`bridge/tldrack/findings.py`), so a second press is safe.
            return { text: 'Not confirmed: no answer. Promoting this rev again is safe.' };
        default:
            return { text: `Not kept: ${outcome.error}` };
    }
}

function toggle_row(key: string): void {
    const next = new Set(expanded.value);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    expanded.value = next;
}
</script>

<template>
    <section ref="root" class="memory" @click.stop @contextmenu.stop>
        <SectionHead
            class="memory__head"
            name="MEMORY"
            :facts="memory.open && count ? `${count}${always_open ? ' shown' : ''}` : ''"
            :open="memory.open"
            :disabled="disabled"
            :title="memory.open ? 'Hide shared memory (stops reading it)' : 'Show what the sessions on this rack recorded in shared memory'"
            :always_open="always_open"
            @toggle="emit('act', memory.open ? 'close' : 'open')"
        />
        <template v-if="memory.open">
            <div class="memory__listings" role="group" aria-label="Which keys">
                <button
                    type="button"
                    class="memory__listing rack-panel-action"
                    :aria-pressed="memory.listing === 'observations'"
                    :disabled="disabled"
                    title="Keys under observations/: what sessions noticed"
                    @click="emit('act', 'observations')"
                >
                    OBSERVATIONS
                </button>
                <button
                    type="button"
                    class="memory__listing rack-panel-action"
                    :aria-pressed="memory.listing === 'all'"
                    :disabled="disabled"
                    title="Every key in rack memory"
                    @click="emit('act', 'all')"
                >
                    ALL KEYS
                </button>
            </div>
            <p v-if="memory.status === 'loading'" class="memory__note">reading…</p>
            <p v-else-if="memory.status === 'missing'" class="memory__note">
                This bridge has no shared memory route. Update it to read memory here.
            </p>
            <p v-else-if="memory.status === 'failed'" class="memory__note memory__note--bad" role="status">
                Could not read memory: {{ memory.error }}. Trying again.
            </p>
            <p v-else-if="memory.status === 'ready' && !rows.length" class="memory__note">{{ empty_text }}</p>
            <ul v-if="rows.length" class="memory__list">
                <li v-for="row in rows" :key="row.key" class="memory__row" :data-key="row.key">
                    <button
                        type="button"
                        class="memory__summary"
                        :aria-expanded="expanded.has(row.key)"
                        :title="row.title"
                        @click="toggle_row(row.key)"
                    >
                        <span class="memory__key">{{ row.label }}</span>
                        <span class="memory__meta">{{ row.author }} · {{ row.age }} · r{{ row.rev }}</span>
                        <span v-if="!expanded.has(row.key)" class="memory__preview">{{ row.preview }}</span>
                    </button>
                    <pre v-if="expanded.has(row.key)" class="memory__text">{{ row.text }}</pre>
                    <div v-if="expanded.has(row.key) && can_promote(row)" class="memory__promote">
                        <button
                            type="button"
                            class="rack-panel-action"
                            :disabled="disabled || promoting"
                            title="Keep this note, exactly as it stands at this rev, as an open finding"
                            @click="emit('promote', row.key, row.rev)"
                        >
                            PROMOTE r{{ row.rev }}
                        </button>
                        <span v-if="promoted(row)" role="status">{{ promoted(row)?.text }}</span>
                        <button
                            v-if="promoted(row)?.id"
                            type="button"
                            class="rack-panel-action"
                            :disabled="disabled"
                            @click="emit('show_finding', promoted(row)!.id!)"
                        >
                            SHOW FINDING
                        </button>
                    </div>
                </li>
            </ul>
            <button
                v-if="memory.more"
                type="button"
                class="memory__more rack-panel-action"
                :disabled="disabled || memory.more_loading"
                title="Read the next, older page"
                @click="emit('act', 'more')"
            >
                {{ memory.more_loading ? 'READING…' : 'MORE' }}
            </button>
        </template>
    </section>
</template>

<style scoped>
/* Its limit and its scroll are the band's: owned by `section-band.ts` — see the note there. */
.memory {
    display: flex;
    flex-direction: column;
    gap: 4px;
    /* Its top rule and the head's bottom rule: owned by AgentRackComponent.vue — see ONE RULE PER BOUNDARY there. */
}
/* `.memory__head`'s look: owned by AgentRackComponent.vue — see the DEVICES head there. Opaque so rows scroll under it;
   the child combinator outranks that shared rule whichever stylesheet loads last. */
.memory > .memory__head {
    position: sticky;
    top: 0;
    z-index: 1;
    flex: 0 0 auto;
    background: var(--rack-surface);
}
.memory__listings {
    display: flex;
    gap: 4px;
    padding: 0 6px;
}
.memory__listing[aria-pressed='true'] {
    color: var(--rack-text);
    background: var(--rack-raised);
}
.memory__more {
    align-self: flex-start;
    margin: 0 6px 4px;
}
.memory__note {
    margin: 0;
    padding: 0 6px;
    font-size: 11.5px;
    opacity: 0.6;
}
.memory__note--bad {
    color: var(--fui-bad, #ff7b72);
    opacity: 1;
}
.memory__list {
    list-style: none;
    margin: 0;
    padding: 0 6px;
    display: flex;
    flex-direction: column;
    gap: 4px;
}
.memory__summary {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 0 8px;
    width: 100%;
    padding: 2px 0;
    background: transparent;
    border: 0;
    color: inherit;
    font: inherit;
    font-size: 12.5px;
    text-align: left;
    cursor: pointer;
}
.memory__key {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--color-accent-green, #93ffd4);
}
.memory__meta {
    opacity: 0.55;
    font-size: 11.5px;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
}
.memory__preview {
    grid-column: 1 / -1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    opacity: 0.8;
}
.memory__promote {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    margin-bottom: 4px;
    font-size: 11.5px;
}
.memory__promote button {
    min-height: 24px;
}
@media (pointer: coarse) {
    .memory__promote button {
        min-height: 40px;
    }
}
.memory__text {
    margin: 2px 0 4px;
    padding: 4px 6px;
    max-height: 240px;
    overflow: auto;
    background: rgba(244, 247, 255, 0.05);
    border-radius: 4px;
    font-size: 11.5px;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
</style>
