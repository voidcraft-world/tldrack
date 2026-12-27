<script setup lang="ts">
/**
 * RESOLVE ALL FIXED, above the list (`ProblemsTab.vue`): the first press shows every problem that waits with a fix, and the
 * second resolves the ticked ones. What is ticked, when GitHub is asked and what is sent: owned by `resolve-fixed.ts` — see
 * the notes there.
 *
 * A bridge that cannot say what has landed gets no button, and the rows are as they were.
 *
 * Every text here is from some session: interpolated, never bound as HTML. Only `SafeLink.vue` makes an address.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';

import { FIXES_LANDED_ROUTE, fix_landed_reply_schema } from '@tldrack/schemas/fixes.ts';

import { watch_page_return } from '../agent-rack/page-return.ts';
import { posting, read_checked } from '../agent-rack/paged-reads.ts';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import { at_least, counted, fix_text, type Problem } from './problems-view.ts';
import {
    LANDED_TIMEOUT_MS,
    create_landed_reader,
    fixed_rows,
    fixes_drawn,
    landed_word,
    pick_row,
    read_rows,
    resolve_ticked,
    resolved_line,
    type FixedPicks,
    type FixedRow,
    type LandedView,
} from './resolve-fixed.ts';
import SafeLink from './SafeLink.vue';
import type { SendSettled, SentInTurn } from './send-in-turn.ts';
import { base_url } from './use-section.ts';

const props = defineProps<{
    problems: readonly Problem[];
    /** Pull requests to ask about beside theirs: those of fix jobs whose session is still open. */
    also: readonly string[];
    /** Every finding was read, so every problem here is whole. */
    whole: boolean;
    /** A press is out, from here or from elsewhere on the page. */
    sending: boolean;
    send: SendSettled;
}>();
/** What to say beside each fix in the list, by its `ref`. */
const emit = defineEmits<{ landed: [words: ReadonlyMap<string, string>] }>();

let gone = false;
let stop_return = (): void => {};

// ── what has landed ──────────────────────────────────────────────────────────

const landed = shallowRef<LandedView>({ fixes: new Map(), asking: false, failed: null });
const reader = create_landed_reader({
    ask: (request) =>
        read_checked(
            base_url(FIXES_LANDED_ROUTE),
            fix_landed_reply_schema,
            posting((...args) => local_fetch(...args), request),
            LANDED_TIMEOUT_MS
        ),
    may_ask: () => !gone && !document.hidden,
    on_change: () => {
        if (!gone) landed.value = reader.view();
    },
});
const drawn = computed(() => [...new Set([...fixes_drawn(props.problems), ...props.also])]);
watch(
    () => drawn.value.join('\n'),
    () => reader.want(drawn.value),
    { immediate: true }
);
watch(
    () => landed.value.fixes,
    (fixes) => {
        const words = [...fixes.values()].flatMap((fix) => {
            const word = landed_word(fix);
            return word ? [[fix.ref, word] as const] : [];
        });
        emit('landed', new Map(words));
    }
);
onMounted(() => {
    stop_return = watch_page_return((how) => {
        if (how === 'visible') reader.refresh();
    });
});
onBeforeUnmount(() => {
    gone = true;
    stop_return();
});

// ── the list ─────────────────────────────────────────────────────────────────

const shown = ref(false);
const picks = shallowRef<FixedPicks>(new Map());
const rows = computed(() => fixed_rows(props.problems, landed.value.fixes, picks.value));
const ticked = computed(() => rows.value.filter((row) => row.ticked));
/** Some answer came, so the count is one. */
const answered = computed(() => rows.value.some(({ ref: fix }) => landed.value.fixes.has(fix)));
const count = computed(() => at_least(rows.value.filter((row) => row.landed).length, props.whole && !landed.value.asking));

/** The place of the one being resolved, from 1. */
const at = ref<number | null>(null);
const result = shallowRef<SentInTurn<FixedRow> | null>(null);

// What is drawn in the open list is what the operator reads, so a tick is about that.
watch([shown, () => rows.value.map(({ id }) => id).join()], () => {
    if (shown.value) picks.value = read_rows(rows.value, picks.value);
});

const opener = ref<HTMLButtonElement | null>(null);
const title = ref<HTMLElement | null>(null);
async function open(): Promise<void> {
    picks.value = new Map();
    result.value = null;
    shown.value = true;
    reader.refresh();
    // The button that was pressed is gone, and the next press is not to be the one that resolves.
    await nextTick();
    title.value?.focus();
}
async function close(): Promise<void> {
    shown.value = false;
    await nextTick();
    opener.value?.focus();
}
function pick(row: FixedRow, event: Event): void {
    picks.value = pick_row(row, (event.target as HTMLInputElement).checked, picks.value);
}

const total = ref(0);
async function resolve(): Promise<void> {
    if (at.value !== null || props.sending || !props.whole || !ticked.value.length) return;
    result.value = null;
    total.value = ticked.value.length;
    at.value = 0;
    const send: SendSettled = async (command) => (gone ? null : props.send(command));
    result.value = await resolve_ticked(ticked.value, send, () => (at.value = (at.value ?? 0) + 1));
    at.value = null;
    // The button was disabled meanwhile, or went away with the last row.
    await nextTick();
    if (document.activeElement === document.body) title.value?.focus();
}
</script>

<template>
    <div class="fixed">
        <div v-if="!shown" class="problems__acts">
            <button
                v-if="answered"
                ref="opener"
                type="button"
                class="rack-panel-action fixed__go"
                data-act="show-fixed"
                title="Shows every problem that waits with a fix. It resolves nothing yet."
                @click="open"
            >
                RESOLVE ALL FIXED · {{ count }}
            </button>
            <span v-if="landed.asking" class="fixed__note" role="status">asking GitHub which fixes have landed…</span>
        </div>
        <p v-if="landed.failed && !landed.failed.missing" class="fixed__note fixed__note--warn" role="status">
            Could not ask which fixes have landed: {{ landed.failed.error }}.
            <button type="button" class="rack-panel-action" data-act="ask-landed" @click="reader.refresh">ASK AGAIN</button>
        </p>

        <section v-if="shown" class="fixed__panel problems__box" aria-label="Resolve all fixed">
            <header class="fixed__head problems__acts">
                <h3 ref="title" class="fixed__title" tabindex="-1">RESOLVE ALL FIXED</h3>
                <button type="button" class="rack-panel-action" data-act="close-fixed" :disabled="at !== null" @click="close">CLOSE</button>
            </header>
            <div class="problems__acts">
                <button
                    v-if="rows.length || at !== null"
                    type="button"
                    class="rack-panel-action fixed__go"
                    data-act="resolve-fixed"
                    :disabled="sending || at !== null || !whole || !ticked.length"
                    @click="resolve"
                >
                    RESOLVE {{ at === null ? ticked.length : total }}
                </button>
                <span class="fixed__note fixed__sum" role="status">
                    <template v-if="at !== null">Resolving {{ at }} of {{ total }}…</template>
                    <template v-else-if="!whole">Every finding has to be read before these can be resolved…</template>
                    <template v-else-if="landed.asking">asking GitHub which fixes have landed…</template>
                    <template v-else-if="rows.length">
                        {{ ticked.length }} of {{ counted(rows.length, 'problem') }} ticked. The fix is the reason that is recorded.
                    </template>
                    <template v-else>No problem waits with a fix.</template>
                </span>
            </div>
            <p v-if="result" class="fixed__note fixed__said" :class="{ 'fixed__note--warn': result.done.length < result.of }" role="status">
                {{ resolved_line(result) }}
            </p>
            <ul class="fixed__rows">
                <li v-for="row in rows" :key="row.id" class="fixed__row" :data-fixed="row.id">
                    <label class="fixed__line">
                        <input type="checkbox" :checked="row.ticked" :disabled="at !== null" @change="pick(row, $event)" />
                        <span>{{ row.line }}</span>
                    </label>
                    <p class="fixed__meta">
                        {{ counted(row.problem.reports, 'report') }} · fix <SafeLink :text="row.ref" :label="fix_text(row.ref)" /> ·
                        <template v-if="row.landed">landed</template>
                        <template v-else>{{ row.waits }}</template>
                        <span v-if="row.changed" class="fixed__note--warn">
                            Changed since you opened this list: {{ row.changed }}. Tick it to resolve it as it is now.
                        </span>
                    </p>
                </li>
            </ul>
        </section>
    </div>
</template>

<style scoped>
.fixed__head {
    justify-content: space-between;
    margin-bottom: 8px;
}
.fixed__title {
    margin: 0;
    font-size: 1em;
    font-weight: 600;
}
.fixed__go {
    border-color: var(--fui-accent);
    color: var(--rack-text);
}
.fixed__note,
.fixed__meta {
    color: var(--rack-muted);
    overflow-wrap: anywhere;
}
.fixed__note--warn {
    color: var(--fui-warn);
}
.fixed__rows {
    margin: 6px 0 0;
    padding: 0;
    list-style: none;
}
.fixed__row {
    padding: 8px 0;
    border-top: 1px solid color-mix(in srgb, var(--rack-muted) 25%, transparent);
}
.fixed__line {
    display: flex;
    gap: 8px;
    line-height: 1.4;
    overflow-wrap: anywhere;
}
.fixed__line input {
    flex: none;
    width: 16px;
    margin: 3px 0 0;
    align-self: flex-start;
    accent-color: var(--fui-accent);
}
.fixed__meta {
    margin: 2px 0 0 24px;
    font-size: 0.85em;
}
</style>
